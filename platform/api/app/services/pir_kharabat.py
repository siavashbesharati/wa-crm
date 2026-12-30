"""ایجنت هوش مصنوعی — per-org business coach (wizard prompts + internal chat)."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from uuid import uuid4

logger = logging.getLogger("pir_kharabat")

from sqlalchemy.orm import Session

from app.models import (
    AiPolicy,
    Campaign,
    CoachMessage,
    KnowledgeDoc,
    Lead,
    OrgCoachProfile,
    Organization,
    Task,
    TaskStatus,
)
from app.services.ai_reply import generate_llm_text, get_org_ai_settings, retrieve_knowledge

COACH_HISTORY_LIMIT = 50
COACH_CONTEXT_MSG_CHARS = 600
COACH_NAME = "ایجنت هوش مصنوعی"

# Floating mascot thresholds
EXHAUST_OPEN_TASKS = 8
IMPORTANT_LEAD_TAGS = frozenset({"churn_risk", "detractor", "complaint", "needs_human"})
HOT_SALES_TAGS = frozenset({"ready_to_buy", "high_intent", "qualified"})

GOAL_LABELS_FA = {
    "lead": "جذب لید",
    "booking": "رزرو / فروش",
    "support": "پشتیبانی",
    "recovery": "بازگردانی مشتری",
}

TONE_HINTS = {
    "رسمی": "مودب، مختصر و حرفه‌ای",
    "خودمانی": "صمیمی و روان، بدون لحن خشک اداری",
    "لوکس": "شیک، آرام و باکیفیت؛ بدون اغراق ارزان‌فروشی",
}


def coach_system_prompt() -> str:
    return (
        f"تو «{COACH_NAME}» هستی — ایجنت و عامل داخلی "
        "فقط برای تیم همین کسب‌وکار. "
        "هرگز داده سازمان دیگر را حدس نزن یا قاطی نکن. "
        "فقط به تیم داخلی مشاوره بده؛ پیام واتساپ/دیوار نفرست مگر سیستم صریحاً پیش‌نویس بخواهد. "
        "پاسخ‌ها را به فارسی، کوتاه، عملی و قابل‌اجرا بنویس. "
        "همیشه خروجی را با Markdown بنویس تا در چت رندر شود: "
        "عنوان با ## یا ###، لیست با - یا ۱.، تاکید با **ضخیم**، کد/شناسه با `بک‌تیک`. "
        "از جدول Markdown فقط وقتی داده جدولی لازم است استفاده کن. "
        "متن خام بدون ساختار نفرست؛ پاراگراف‌ها را با خط خالی جدا کن. "
        "اگر «### گزارش عامل» یا «### گزارش تحلیلی» یا «### لیدهای واقعی» هست، "
        "نام‌ها و نتایج را از همان‌جا بگو؛ جعل نکن. "
        "هرگز نگو کانبان — بگو بورد لیدها یا صفحه وظایف. "
        "اگر اقدامی انجام شده (وظیفه/اختصاص/مرحله)، فقط در یک خط تأییدش کن و قدم بعدی را بگو. "
        "اگر سیستم نوشته «هنوز انجام نشده»، هیچ چیز را انجام‌شده گزارش نکن و متن پیام واتساپ نساز. "
        "برای لید یا همکارِ پیدا‌نشده حدس نزن؛ همان سؤالی را بپرس که سیستم نوشته است."
        "اطلاعات تماس، آدرس، ساعت کاری یا لینک کسب‌وکار را جعل نکن — فقط از داده‌های واقعی همین پرامپت استفاده کن."
    )


def _normalize_goals(goals: list[str] | None) -> list[str]:
    allowed = set(GOAL_LABELS_FA.keys())
    out: list[str] = []
    seen: set[str] = set()
    for g in goals or []:
        key = str(g or "").strip().lower()
        if key in allowed and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def profile_to_dict(row: OrgCoachProfile | None) -> dict[str, Any]:
    if not row:
        return {
            "niche": "",
            "audience": "",
            "tone": "",
            "goals": [],
            "offers": "",
            "banned_phrases": "",
            "wizard_completed": False,
            "updated_at": None,
        }
    return {
        "niche": row.niche or "",
        "audience": row.audience or "",
        "tone": row.tone or "",
        "goals": list(row.goals or []),
        "offers": row.offers or "",
        "banned_phrases": row.banned_phrases or "",
        "wizard_completed": bool(row.wizard_completed),
        "onboarding_state": row.onboarding_state or {},
        "updated_at": row.updated_at,
    }


def build_prompts_from_profile(profile: OrgCoachProfile | dict[str, Any]) -> tuple[str, str]:
    """Return (agent_role, system_prompt) for the customer-facing bot."""
    if isinstance(profile, OrgCoachProfile):
        data = profile_to_dict(profile)
    else:
        data = dict(profile or {})

    niche = (data.get("niche") or "").strip() or "کسب‌وکار"
    audience = (data.get("audience") or "").strip() or "مشتریان"
    tone = (data.get("tone") or "").strip() or "رسمی"
    tone_hint = TONE_HINTS.get(tone, tone)
    offers = (data.get("offers") or "").strip()
    banned = (data.get("banned_phrases") or "").strip()
    goals = _normalize_goals(list(data.get("goals") or []))
    goal_fa = "، ".join(GOAL_LABELS_FA[g] for g in goals) if goals else "فروش و پشتیبانی"

    agent_role = f"دستیار فروش و پشتیبانی «{niche}» با لحن {tone}"[:200]

    lines = [
        f"تو نماینده فروش/پشتیبانی کسب‌وکار در حوزه «{niche}» هستی.",
        f"مخاطب هدف: {audience}.",
        f"لحن پاسخ: {tone_hint}.",
        f"هدف اصلی گفتگو: {goal_fa}.",
        "پاسخ را کوتاه، مودب و به فارسی بنویس. از تاریخچه گفتگو استفاده کن و سوال تکراری نپرس.",
    ]
    if offers:
        lines.append(f"محصولات/خدمات اصلی: {offers}")
    if banned:
        lines.append(f"از این عبارات یا وعده‌ها پرهیز کن: {banned}")
    lines.append(
        "اگر نمی‌دانی، صادقانه بگو و پیشنهاد بده با کارشناس صحبت کنند. قیمت یا تخفیف جعلی نساز. "
        "آدرس، شماره تلفن، ساعت کاری یا لینک را فقط اگر صریحاً در همین دستورات آمده بنویس؛ "
        "در غیر این صورت هرگز از خودت نساز — بگو هنوز ثبت نشده."
    )
    return agent_role, "\n".join(lines)


def apply_prompts_to_policy(db: Session, *, org_id: str, profile: OrgCoachProfile) -> None:
    agent_role, system_prompt = build_prompts_from_profile(profile)
    policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()
    if not policy:
        policy = AiPolicy(org_id=org_id)
        db.add(policy)
    policy.agent_role = agent_role
    policy.system_prompt = system_prompt
    db.add(policy)


def _onboarding_line(pdata: dict[str, Any]) -> str:
    """How far the conversational onboarding got — the coach must know what it was never told."""
    state = pdata.get("onboarding_state") or {}
    if not isinstance(state, dict) or not state.get("flow"):
        return f"آنبوردینگ: {'تکمیل‌شده' if pdata.get('wizard_completed') else 'انجام نشده'}"
    if state.get("step") == "complete":
        return "آنبوردینگ: تکمیل‌شده"
    try:
        from app.services.onboarding_flow import STEP_INDEX, STEPS

        step_id = state.get("step") or ""
        done = len(state.get("answers") or {})
        label = (STEPS[STEP_INDEX[step_id]]["label"] if step_id in STEP_INDEX else step_id)
        return f"آنبوردینگ: {done}/{len(STEPS)} پاسخ داده شده، مرحله جاری «{label}»"
    except Exception:  # noqa: BLE001
        return f"آنبوردینگ: {'تکمیل‌شده' if pdata.get('wizard_completed') else 'در جریان'}"


def build_org_context(db: Session, org: Organization, profile: OrgCoachProfile | None) -> str:
    org_id = org.id
    policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()
    kb_n = db.query(KnowledgeDoc).filter(KnowledgeDoc.org_id == org_id).count()
    open_tasks = (
        db.query(Task)
        .filter(
            Task.org_id == org_id,
            Task.status.in_((TaskStatus.open, TaskStatus.in_progress)),
        )
        .count()
    )
    leads = db.query(Lead).filter(Lead.org_id == org_id).limit(400).all()
    risk_n = 0
    paused_n = 0
    for lead in leads:
        if getattr(lead, "bot_paused", False):
            paused_n += 1
        tags = set(lead.tags or [])
        meta = getattr(lead, "ai_meta", None) or {}
        if "churn_risk" in tags or "complaint" in tags or meta.get("escalation"):
            risk_n += 1
        elif (meta.get("sentiment") or "") == "negative":
            risk_n += 1

    camps = (
        db.query(Campaign)
        .filter(Campaign.org_id == org_id)
        .order_by(Campaign.created_at.desc())
        .limit(3)
        .all()
    )
    camp_lines = []
    for c in camps:
        camp_lines.append(f"- {c.name}: وضعیت={c.status}")

    pdata = profile_to_dict(profile)
    goals_fa = "، ".join(GOAL_LABELS_FA.get(g, g) for g in (pdata.get("goals") or []))

    parts = [
        f"نام سازمان: {org.name}",
        f"پلن: {getattr(org, 'plan', '')}",
        "",
        "### پروفایل ایجنت هوش مصنوعی",
        f"حوزه: {pdata.get('niche') or '—'}",
        f"مخاطب: {pdata.get('audience') or '—'}",
        f"لحن: {pdata.get('tone') or '—'}",
        f"اهداف: {goals_fa or '—'}",
        f"پیشنهادها: {(pdata.get('offers') or '—')[:400]}",
        f"ممنوعیات: {(pdata.get('banned_phrases') or '—')[:200]}",
        _onboarding_line(pdata),
        "",
        "### تنظیمات AI",
    ]
    if policy:
        parts.extend(
            [
                f"ارسال خودکار: {'روشن' if policy.auto_send_enabled else 'خاموش'}",
                f"حداقل اطمینان: {policy.min_confidence}",
                f"ساعات کاری فقط: {'بله' if policy.business_hours_only else 'خیر'}",
                f"نقش عامل: {(policy.agent_role or '—')[:160]}",
            ]
        )
    else:
        parts.append("سیاست AI هنوز ساخته نشده.")

    parts.extend(
        [
            "",
            "### وضعیت CRM (خلاصه)",
            f"اسناد دانش: {kb_n}",
            f"وظایف باز: {open_tasks}",
            f"لیدهای پرریسک / منفی: {risk_n}",
            f"چت‌های ربات متوقف: {paused_n}",
            f"تعداد لید نمونه‌گیری‌شده: {len(leads)}",
        ]
    )
    if camp_lines:
        parts.append("کمپین‌های اخیر:")
        parts.extend(camp_lines)

    try:
        from app.services.org_analytics import lead_snapshot_for_context

        snap = lead_snapshot_for_context(db, org_id, limit=8)
        if snap:
            parts.extend(["", snap])
    except Exception:  # noqa: BLE001
        pass

    return "\n".join(parts)


def _normalize_thread_id(org_id: str, thread_id: str | None) -> str:
    tid = (thread_id or "").strip()
    return tid or org_id


def _title_from_message(text: str) -> str:
    clean = " ".join((text or "").strip().split())
    if not clean:
        return "گفتگوی جدید"
    if len(clean) <= 48:
        return clean
    return clean[:47].rstrip() + "…"


def _trim_history(db: Session, org_id: str, thread_id: str) -> None:
    rows = (
        db.query(CoachMessage)
        .filter(CoachMessage.org_id == org_id, CoachMessage.thread_id == thread_id)
        .order_by(CoachMessage.created_at.desc())
        .offset(COACH_HISTORY_LIMIT)
        .all()
    )
    for row in rows:
        db.delete(row)


def list_messages(
    db: Session,
    org_id: str,
    *,
    thread_id: str | None = None,
    limit: int = COACH_HISTORY_LIMIT,
) -> list[CoachMessage]:
    tid = _normalize_thread_id(org_id, thread_id)
    rows = (
        db.query(CoachMessage)
        .filter(CoachMessage.org_id == org_id, CoachMessage.thread_id == tid)
        .order_by(CoachMessage.created_at.desc())
        .limit(limit)
        .all()
    )
    return list(reversed(rows))


def list_threads(db: Session, org_id: str, *, limit: int = 80) -> list[dict[str, Any]]:
    rows = (
        db.query(CoachMessage)
        .filter(CoachMessage.org_id == org_id)
        .order_by(CoachMessage.created_at.desc())
        .limit(800)
        .all()
    )
    by_thread: dict[str, dict[str, Any]] = {}
    for m in rows:
        tid = (m.thread_id or "").strip() or org_id
        bucket = by_thread.get(tid)
        if not bucket:
            title = (m.title or "").strip()
            if not title and m.role == "user":
                title = _title_from_message(m.body)
            by_thread[tid] = {
                "id": tid,
                "title": title or "گفتگو",
                "preview": (m.body or "")[:120],
                "updated_at": m.created_at,
                "message_count": 1,
            }
            continue
        bucket["message_count"] += 1
        stored = (m.title or "").strip()
        if stored:
            bucket["title"] = stored
        elif m.role == "user" and (not bucket["title"] or bucket["title"] == "گفتگو"):
            bucket["title"] = _title_from_message(m.body)
    out = list(by_thread.values())
    out.sort(key=lambda t: t.get("updated_at") or 0, reverse=True)
    return out[:limit]


def clear_messages(db: Session, org_id: str, *, thread_id: str | None = None) -> int:
    q = db.query(CoachMessage).filter(CoachMessage.org_id == org_id)
    if thread_id:
        q = q.filter(CoachMessage.thread_id == _normalize_thread_id(org_id, thread_id))
    rows = q.all()
    n = len(rows)
    for row in rows:
        db.delete(row)
    return n


def run_coach_turn(
    db: Session,
    *,
    org: Organization,
    profile: OrgCoachProfile | None,
    user_id: str | None,
    message: str,
    thread_id: str | None = None,
) -> dict[str, Any]:
    text = (message or "").strip()
    if not text:
        raise ValueError("پیام خالی است")

    tid = _normalize_thread_id(org.id, thread_id or str(uuid4()))
    existing = (
        db.query(CoachMessage)
        .filter(CoachMessage.org_id == org.id, CoachMessage.thread_id == tid)
        .order_by(CoachMessage.created_at.asc())
        .first()
    )
    title = (existing.title if existing and existing.title else "") or _title_from_message(text)

    user_msg = CoachMessage(
        org_id=org.id,
        thread_id=tid,
        title=title,
        user_id=user_id,
        role="user",
        body=text,
    )
    db.add(user_msg)
    db.flush()

    history = list_messages(db, org.id, thread_id=tid, limit=20)
    hist_lines = []
    for m in history:
        if m.id == user_msg.id:
            continue
        role = "کاربر" if m.role == "user" else COACH_NAME
        body = (m.body or "")[:COACH_CONTEXT_MSG_CHARS]
        hist_lines.append(f"{role}: {body}")

    ctx = build_org_context(db, org, profile)
    kb_bits = ""
    try:
        hits = retrieve_knowledge(db, org.id, text, k=3)
        if hits:
            lines = []
            for chunk, score in hits:
                content = (getattr(chunk, "content", None) or "")[:300]
                if content:
                    lines.append(f"- ({score:.2f}) {content}")
            if lines:
                kb_bits = "\n\n### دانش سازمانی\n" + "\n".join(lines)
    except Exception:  # noqa: BLE001
        kb_bits = ""

    crm_bits = ""
    try:
        from app.services.crm_index import format_crm_hits, retrieve_crm_context

        crm_hits = retrieve_crm_context(db, org.id, text, k=6)
        formatted = format_crm_hits(crm_hits)
        if crm_hits and formatted:
            crm_bits = "\n\n" + formatted
    except Exception:  # noqa: BLE001
        crm_bits = ""

    analytics_bits = ""
    try:
        from app.services.org_analytics import analytics_for_message

        report = analytics_for_message(db, org.id, text, use_llm_fallback=True)
        if report:
            analytics_bits = "\n\n" + report
    except Exception:  # noqa: BLE001
        analytics_bits = ""

    # Structured tool router (phase 4) — supplements phrase/LLM analytics when needed
    try:
        from app.services.coach_tools import maybe_run_coach_tools

        tool_report = maybe_run_coach_tools(db, org.id, text, already_has_analytics=bool(analytics_bits))
        if tool_report:
            analytics_bits = (analytics_bits or "") + "\n\n" + tool_report
    except Exception:  # noqa: BLE001
        pass

    # ── the agent: a confirmation tap first, otherwise plan the turn ──────────
    from app.services import agent_tools as at

    adjacent, recent = _thread_pending(db, org.id, tid, after_id=user_msg.id)
    pending_row, pending = (adjacent, None)
    for row, block in recent:
        if row is adjacent:
            pending = block
            break
    squashed = text.replace(" ", "")
    for _row, block in recent:
        # The chips on an older bubble stay clickable until the page reloads. Answer the tap
        # from the state we already wrote rather than spending a model call on it.
        token = str(block.get("token") or "")
        if token and token in squashed and block.get("status") in ("done", "cancelled"):
            said = "انجام شد" if block.get("status") == "done" else "لغو شد"
            return _answer(
                db, org_id=org.id, tid=tid, title=title,
                body=f"این اقدام **{said}** و دوباره تکرار نمی‌شود: {block.get('summary') or ''}",
            )
    live = bool(pending) and pending.get("status") == "pending" and not at.pending_age(pending, datetime.utcnow())
    if live and at.is_confirmation(text, pending):
        line = ""
        try:
            # Flipped before the write: a second tap, or a second tab, then finds nothing
            # pending and cannot create the same follow-up twice.
            _set_pending_status(db, pending_row, pending, "done")
            line = at.execute_pending(db, org.id, pending, user_id, text=text)
        except Exception:  # noqa: BLE001
            logger.exception("agent confirmation failed org=%s", org.id)
            line = "- اقدام انجام نشد. دوباره بگو یا از صفحه مربوط انجامش بده."
        return _answer(
            db, org_id=org.id, tid=tid, title=title,
            body=_agent_reply_row(pending, line, done=True),
        )
    if live and at.is_decline(text):
        _set_pending_status(db, pending_row, pending, "cancelled")
        return _answer(
            db, org_id=org.id, tid=tid, title=title,
            body=_agent_reply_row(pending, "انجام نشد.", done=False),
        )

    agent_bits = ""
    agent_meta: dict[str, Any] = {}
    agent_ask = ""
    try:
        # org.id from the auth session only — never from the client body
        turn = at.plan_turn(db, org_id=org.id, message=text, user_id=user_id)
        agent_bits = ("\n\n" + turn["report"]) if turn.get("report") else ""
        if turn.get("pending"):
            agent_meta["pending"] = turn["pending"]
        if turn.get("widget"):
            agent_meta["widget"] = turn["widget"]
        agent_ask = str(turn.get("ask") or "")
    except Exception:  # noqa: BLE001
        logger.debug("agent turn failed", exc_info=True)
        agent_bits = ""

    if agent_meta.get("pending"):
        agent_bits += (
            "\n\n### وضعیت: این اقدام هنوز انجام نشده\n"
            + str(agent_meta["pending"].get("summary") or "")
            + "\nبرای کاربر کارت تأیید فرستاده شد. انجام‌شده گزارش نکن، پیام واتساپ پیش‌نویس نکن، "
            "و در یک خط بپرس تأیید می‌کند یا نه."
        )
    elif agent_ask:
        agent_bits += (
            "\n\n### سؤالی که باید بپرسی\n" + agent_ask
            + "\nاین سؤال را در یک جمله بپرس و صبر کن. تا جواب کاربر چیزی ثبت نکن."
        )

    system = coach_system_prompt()
    user_prompt = (
        f"{ctx}{analytics_bits}{crm_bits}{kb_bits}{agent_bits}\n\n"
        f"### تاریخچه گفتگوی ایجنت\n"
        f"{chr(10).join(hist_lines) if hist_lines else '(خالی)'}\n\n"
        f"### سوال کاربر تیم\n{text}\n\n"
        f"پاسخ {COACH_NAME} را فقط با Markdown معتبر بنویس "
        f"(عنوان، لیست، **ضخیم**؛ بدون HTML خام):"
    )

    platform = get_org_ai_settings(db, org.id)
    try:
        result = generate_llm_text(
            platform,
            system_prompt=system,
            user_prompt=user_prompt,
            temperature=0.5,
            db=db,
            org_id=org.id,
            source="coach",
        )
        reply = (result.get("reply") or "").strip()
        provider = str(result.get("provider") or "")
        model = str(result.get("model") or "")
    except Exception as exc:  # noqa: BLE001
        reply = (
            "الان نتوانستم به مدل زبان وصل شوم. "
            f"({exc}) "
            "تنظیمات AI پلتفرم را بررسی کنید؛ در عین حال می‌توانید پروفایل ویزارد را تکمیل کنید."
        )
        provider = ""
        model = ""

    if not reply:
        reply = "پاسخی تولید نشد. لطفاً دوباره بپرسید یا پروفایل کسب‌وکار را کامل‌تر کنید."

    return _answer(
        db, org_id=org.id, tid=tid, title=title,
        body=reply, meta=agent_meta, provider=provider, model=model,
    )


# ── agent confirmation ───────────────────────────────────────────────────────


def _thread_pending(db: Session, org_id: str, tid: str, *, after_id: str = ""):
    """(adjacent, recent) for this thread: the assistant row right before this turn, and the
    proposed actions on the last few assistant rows, newest first.

    Only the adjacent one may execute — if the user moved on and got another answer, the old
    chips are history, not a queue. The older ones are still read so a re-tapped chip gets a
    direct answer instead of a model call.
    """
    rows = (
        db.query(CoachMessage)
        .filter(CoachMessage.org_id == org_id, CoachMessage.thread_id == tid)
        .order_by(CoachMessage.created_at.desc(), CoachMessage.id.desc())
        .limit(8)
        .all()
    )
    adjacent: CoachMessage | None = None
    recent: list[tuple[CoachMessage, dict]] = []
    for row in rows:
        if row.id == after_id or row.role != "assistant":
            continue
        if adjacent is None:
            adjacent = row
        meta = row.meta if isinstance(row.meta, dict) else {}
        pend = meta.get("pending")
        if isinstance(pend, dict):
            recent.append((row, pend))
    return adjacent, recent


def _set_pending_status(db: Session, row: CoachMessage, pending: dict, status: str) -> None:
    from sqlalchemy.orm.attributes import flag_modified

    meta = dict(row.meta or {})
    meta["pending"] = {**pending, "status": status}
    meta.pop("widget", None)
    row.meta = meta
    flag_modified(row, "meta")
    db.flush()


def _agent_reply_row(pending: dict, line: str, *, done: bool) -> str:
    """The answer for a confirmed/declined chip, written without a model call.

    A confirmation turn has one job: say what happened. Round-tripping the LLM here adds
    seconds and gives it a chance to invent the very message we just stopped it from sending.
    """
    summary = str(pending.get("summary") or "اقدام").strip()
    if done:
        return f"### انجام شد\n\n{line.strip()}\n\n**{summary}** در همین سازمان ثبت شد."
    return f"باشه، **{summary}** را انجام ندادم. هر وقت خواستی دوباره بگو."


def _answer(
    db: Session,
    *,
    org_id: str,
    tid: str,
    title: str,
    body: str,
    meta: dict | None = None,
    provider: str = "agent",
    model: str = "",
) -> dict[str, Any]:
    assistant = CoachMessage(
        org_id=org_id,
        thread_id=tid,
        title=title,
        user_id=None,
        role="assistant",
        body=body,
        meta=meta or None,
    )
    db.add(assistant)
    _trim_history(db, org_id, tid)
    db.flush()
    return {
        "reply": body,
        "message": assistant,
        "thread_id": tid,
        "provider": provider,
        "model": model,
        "widget": (meta or {}).get("widget"),
    }


def _lead_is_important(lead: Lead) -> bool:
    tags = set(lead.tags or [])
    if tags.intersection(IMPORTANT_LEAD_TAGS - {"needs_human"}):
        return True
    meta = getattr(lead, "ai_meta", None) or {}
    if meta.get("escalation"):
        return True
    sentiment = str(meta.get("sentiment") or "").lower()
    if "needs_human" in tags and sentiment == "negative":
        return True
    if sentiment == "negative" and tags.intersection({"churn_risk", "detractor", "complaint"}):
        return True
    return False


def _buying_intent_of(lead: Lead) -> float:
    meta = getattr(lead, "ai_meta", None) or {}
    if not isinstance(meta, dict):
        return 0.0
    try:
        return float(meta.get("buying_intent") or 0)
    except (TypeError, ValueError):
        return 0.0


def _lead_is_hot_sales(lead: Lead) -> bool:
    if lead.bot_paused:
        return False
    tags = {str(t).lower() for t in (lead.tags or [])}
    if tags.intersection(HOT_SALES_TAGS):
        return True
    return _buying_intent_of(lead) >= 75.0


def compute_mascot_mood(db: Session, org_id: str) -> dict[str, Any]:
    """Pick floating-cat pose from open tasks + important/hot leads.

    Priority: alert > exhaust > happy > normal
    """
    open_tasks = (
        db.query(Task)
        .filter(
            Task.org_id == org_id,
            Task.status.in_((TaskStatus.open, TaskStatus.in_progress)),
        )
        .count()
    )
    leads = db.query(Lead).filter(Lead.org_id == org_id).limit(400).all()
    important = sum(1 for lead in leads if _lead_is_important(lead))
    hot_leads = [lead for lead in leads if _lead_is_hot_sales(lead)]
    hot_leads.sort(key=lambda L: (-_buying_intent_of(L), -(float(L.lead_score or 0))))
    top_hot = hot_leads[0] if hot_leads else None

    if important > 0 or top_hot is not None:
        mood = "alert"
    elif open_tasks >= EXHAUST_OPEN_TASKS:
        mood = "exhaust"
    elif open_tasks == 0:
        mood = "happy"
    else:
        mood = "normal"

    hot_payload = None
    if top_hot is not None:
        hot_payload = {
            "lead_id": top_hot.id,
            "name": (top_hot.name or "").strip() or "لید داغ",
            "buying_intent": _buying_intent_of(top_hot),
            "lead_score": float(top_hot.lead_score or 0),
            "stage": top_hot.stage or "",
        }

    tip = None
    if mood == "alert" and important > 0:
        tip = "لید پرریسک نیاز به کارشناس"
    elif mood == "alert" and hot_payload:
        name = str(hot_payload.get("name") or "")
        if "@" in name or "g.us" in name or name.replace("+", "").isdigit():
            tip = "لید داغ!"
        else:
            tip = f"لید داغ: {name}"

    return {
        "mood": mood,
        "open_tasks": open_tasks,
        "important_leads": important,
        "hot_leads": len(hot_leads),
        "hot_lead": hot_payload,
        "tip": tip,
        "exhaust_threshold": EXHAUST_OPEN_TASKS,
    }
