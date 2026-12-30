"""آقای میوژن agent tools — mutations and briefs, always org-scoped.

Hard multi-tenant rule: every public function requires org_id and only reads/writes
rows with that org_id. Lead/user lookups never cross organizations. No WhatsApp send.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import (
    ChannelAccount,
    Lead,
    Membership,
    Message,
    MessageDirection,
    Task,
    TaskStatus,
    User,
)
from app.services.crm_taxonomy import FUNNEL_STAGES, normalize_stage
from app.services.org_analytics import (
    rank_hot_leads_today,
    rank_open_leads,
    rank_risk_leads,
    rank_top_operators,
)

logger = logging.getLogger("pashmak_agent")

# Registry tool names (app/services/agent_tools.py) — kept as constants for callers.
ACTION_BRIEF = "brief"
ACTION_CREATE_TASK = "create_task"
ACTION_ASSIGN = "assign_lead"
ACTION_SET_STAGE = "set_stage"
ACTION_DRAFT = "draft_followup"
ACTION_PAUSE_BOT = "pause_bot"
ACTION_REMIND = "remind"

AGENT_ACTIONS = frozenset(
    {
        ACTION_BRIEF,
        ACTION_CREATE_TASK,
        ACTION_ASSIGN,
        ACTION_SET_STAGE,
        ACTION_DRAFT,
        ACTION_PAUSE_BOT,
        ACTION_REMIND,
    }
)


class TenantIsolationError(ValueError):
    """Raised when org scope is missing or a cross-tenant access is attempted."""


def _require_org_id(org_id: str | None) -> str:
    oid = (org_id or "").strip()
    if not oid:
        raise TenantIsolationError("org_id لازم است — بدون سازمان اقدامی مجاز نیست")
    return oid


def _normalize(text: str) -> str:
    return (text or "").strip().lower().replace("ي", "ی").replace("ك", "ک")


def get_org_lead(db: Session, org_id: str, lead_id: str) -> Lead | None:
    """Fetch lead only if it belongs to org_id."""
    oid = _require_org_id(org_id)
    lid = (lead_id or "").strip()
    if not lid:
        return None
    return db.query(Lead).filter(Lead.id == lid, Lead.org_id == oid).first()


def find_org_leads_by_name(db: Session, org_id: str, name: str, *, limit: int = 5) -> list[Lead]:
    """Name search strictly inside one org (never global)."""
    oid = _require_org_id(org_id)
    q = (name or "").strip()
    if len(q) < 2:
        return []
    rows = (
        db.query(Lead)
        .filter(Lead.org_id == oid, Lead.name.ilike(f"%{q}%"))
        .order_by(Lead.updated_at.desc())
        .limit(max(1, min(limit, 20)))
        .all()
    )
    return rows


def resolve_org_member(db: Session, org_id: str, name_or_id: str) -> User | None:
    """Resolve a teammate only if they have Membership in this org."""
    oid = _require_org_id(org_id)
    raw = (name_or_id or "").strip()
    if not raw:
        return None

    member_ids = [
        m.user_id
        for m in db.query(Membership).filter(Membership.org_id == oid).all()
    ]
    if not member_ids:
        return None

    if raw in member_ids:
        return db.get(User, raw)

    needle = _normalize(raw)
    users = db.query(User).filter(User.id.in_(member_ids)).all()
    for u in users:
        dn = _normalize(u.display_name or "")
        ph = _normalize(getattr(u, "phone", None) or "")
        if needle and (needle == dn or needle in dn or (ph and needle in ph)):
            return u
    return None


def build_morning_brief(db: Session, org_id: str) -> dict[str, Any]:
    """Org-only morning brief: hot, risk, open tasks, channel health."""
    oid = _require_org_id(org_id)
    hot = rank_hot_leads_today(db, oid, limit=5)
    risk = rank_risk_leads(db, oid, limit=5)
    open_leads = rank_open_leads(db, oid, limit=5)
    ops = rank_top_operators(db, oid, limit=3)

    open_tasks = (
        db.query(Task)
        .filter(
            Task.org_id == oid,
            Task.status.in_((TaskStatus.open, TaskStatus.in_progress)),
        )
        .all()
    )
    open_tasks.sort(
        key=lambda t: (
            0 if t.due_at else 1,
            t.due_at or datetime.max,
            -(t.updated_at.timestamp() if t.updated_at else 0),
        )
    )
    open_tasks = open_tasks[:8]
    overdue = 0
    now = datetime.utcnow()
    task_rows = []
    for t in open_tasks:
        is_over = bool(t.due_at and t.due_at < now)
        if is_over:
            overdue += 1
        lead_name = ""
        if t.lead_id:
            lead = get_org_lead(db, oid, t.lead_id)
            lead_name = (lead.name if lead else "") or ""
        task_rows.append(
            {
                "id": t.id,
                "title": t.title or "",
                "lead_name": lead_name,
                "due_at": t.due_at.isoformat() if t.due_at else None,
                "overdue": is_over,
            }
        )

    channels = db.query(ChannelAccount).filter(ChannelAccount.org_id == oid).all()
    channel_rows = [
        {
            "id": c.id,
            "label": (c.label or c.external_id or c.id)[:80],
            "provider": str(getattr(c.channel, "value", c.channel) or ""),
            "status": c.pairing_state or c.status or "",
        }
        for c in channels
    ]

    return {
        "org_id": oid,
        "generated_at": now.isoformat() + "Z",
        "hot_leads": hot,
        "risk_leads": risk,
        "open_leads": open_leads,
        "top_operators": ops,
        "open_tasks": task_rows,
        "tasks_overdue": overdue,
        "channels": channel_rows,
    }


def format_brief_report(brief: dict[str, Any]) -> str:
    lines = [
        "### گزارش عامل — بریفینگ امروز",
        f"(فقط سازمان `{brief.get('org_id', '')}` — بدون داده کسب‌وکار دیگر)",
    ]
    hot = brief.get("hot_leads") or []
    risk = brief.get("risk_leads") or []
    tasks = brief.get("open_tasks") or []
    lines.append("")
    lines.append("#### داغ‌ترین لیدها")
    if not hot:
        lines.append("- موردی نیست")
    else:
        for i, r in enumerate(hot, 1):
            lines.append(f"- {i}. {r.get('name')} · {r.get('stage')} · hot {r.get('hot_score')}")

    lines.append("")
    lines.append("#### ریسک / مداخله انسانی")
    if not risk:
        lines.append("- موردی ثبت نشده")
    else:
        for i, r in enumerate(risk, 1):
            reasons = "، ".join(r.get("reasons") or [])
            lines.append(f"- {i}. {r.get('name')} · {r.get('stage')} · {reasons}")

    lines.append("")
    lines.append(f"#### وظایف باز (عقب‌افتاده: {brief.get('tasks_overdue', 0)})")
    if not tasks:
        lines.append("- وظیفه بازی نیست")
    else:
        for t in tasks:
            flag = " ⚠ عقب‌افتاده" if t.get("overdue") else ""
            lead = f" · لید: {t['lead_name']}" if t.get("lead_name") else ""
            lines.append(f"- {t.get('title') or 'بدون عنوان'}{lead}{flag}")

    ch = brief.get("channels") or []
    lines.append("")
    lines.append("#### کانال‌ها")
    if not ch:
        lines.append("- کانالی ثبت نشده")
    else:
        for c in ch:
            lines.append(f"- {c.get('label')} ({c.get('provider')}): {c.get('status') or '—'}")

    lines.append("")
    lines.append("نام‌ها را از همین گزارش بگو؛ به کسب‌وکار دیگر اشاره نکن.")
    return "\n".join(lines)


def create_reminder_from_message(
    db: Session,
    *,
    org_id: str,
    message: str,
    user_id: str | None = None,
    now: datetime | None = None,
    due: datetime | None = None,
) -> str:
    from app.services.jalali import jalali_stamp, resolve_datetime_fa
    from app.services.reminders import create_reminder

    # `due` wins: agent_tools already resolved the phrase (including an explicit `when`
    # field the raw sentence does not contain), and re-parsing here would ignore it.
    if due is None:
        due = resolve_datetime_fa(message, now=now)
    if due is None:
        return (
            "- یادآوری: زمانی نفهمیدم. «فردا ساعت ۸ صبح» یا «۲ ساعت دیگه» بنویس تا ثبتش کنم."
        )
    lead = pick_lead(db, org_id, message)
    task = create_reminder(
        db,
        org_id=org_id,
        text=message,
        due_at=due,
        user_id=user_id,
        lead_id=lead.id if lead else None,
    )
    logger.info("pashmak remind org=%s task=%s due=%s", org_id, task.id, due)
    return f"- یادآوری: ثبت شد · {jalali_stamp(due)} · {task.title}"


def create_followup_task(
    db: Session,
    *,
    org_id: str,
    lead_id: str,
    title: str,
    message: str = "",
    created_by_id: str | None = None,
    due_at: datetime | None = None,
    assignee_id: str | None = None,
) -> dict[str, Any]:
    oid = _require_org_id(org_id)
    lead = get_org_lead(db, oid, lead_id)
    if not lead:
        return {"ok": False, "error": "لید در این سازمان پیدا نشد"}
    from app.services.contact_tasks import create_task_for_contact

    task = create_task_for_contact(
        db,
        org_id=oid,
        lead_id=lead.id,
        title=(title or f"پیگیری {lead.name}").strip()[:200],
        message=(message or "").strip(),
        created_by_id=created_by_id,
        due_at=due_at,
        assignee_id=assignee_id,
        source="ai",
        commit=False,
    )
    logger.info("pashmak create_task org=%s lead=%s task=%s", oid, lead.id, task.id)
    return {
        "ok": True,
        "task_id": task.id,
        "lead_id": lead.id,
        "lead_name": lead.name,
        "title": task.title,
        "due_at": task.due_at,
        "assignee_id": task.assignee_id,
    }


def assign_lead(
    db: Session,
    *,
    org_id: str,
    lead_id: str,
    assignee_user_id: str | None,
) -> dict[str, Any]:
    oid = _require_org_id(org_id)
    lead = get_org_lead(db, oid, lead_id)
    if not lead:
        return {"ok": False, "error": "لید در این سازمان پیدا نشد"}
    if assignee_user_id:
        member = (
            db.query(Membership)
            .filter(Membership.org_id == oid, Membership.user_id == assignee_user_id)
            .first()
        )
        if not member:
            return {"ok": False, "error": "کاربر عضو این سازمان نیست"}
    lead.assignee_id = assignee_user_id
    lead.updated_at = datetime.utcnow()
    db.add(lead)
    db.flush()
    logger.info("pashmak assign org=%s lead=%s user=%s", oid, lead.id, assignee_user_id)
    return {
        "ok": True,
        "lead_id": lead.id,
        "lead_name": lead.name,
        "assignee_id": assignee_user_id,
    }


def set_lead_stage(
    db: Session,
    *,
    org_id: str,
    lead_id: str,
    stage: str,
) -> dict[str, Any]:
    oid = _require_org_id(org_id)
    lead = get_org_lead(db, oid, lead_id)
    if not lead:
        return {"ok": False, "error": "لید در این سازمان پیدا نشد"}
    normalized = normalize_stage(stage) or (stage or "").strip()
    if normalized not in FUNNEL_STAGES and normalized not in ("از دست رفته",):
        return {
            "ok": False,
            "error": f"مرحله نامعتبر است. مجاز: {', '.join(FUNNEL_STAGES)}",
        }
    lead.stage = normalized
    lead.updated_at = datetime.utcnow()
    db.add(lead)
    db.flush()
    logger.info("pashmak set_stage org=%s lead=%s stage=%s", oid, lead.id, normalized)
    return {"ok": True, "lead_id": lead.id, "lead_name": lead.name, "stage": normalized}


def set_bot_paused(
    db: Session,
    *,
    org_id: str,
    lead_id: str,
    paused: bool,
) -> dict[str, Any]:
    oid = _require_org_id(org_id)
    lead = get_org_lead(db, oid, lead_id)
    if not lead:
        return {"ok": False, "error": "لید در این سازمان پیدا نشد"}
    lead.bot_paused = bool(paused)
    lead.updated_at = datetime.utcnow()
    db.add(lead)
    db.flush()
    return {
        "ok": True,
        "lead_id": lead.id,
        "lead_name": lead.name,
        "bot_paused": lead.bot_paused,
    }


def draft_followup_for_lead(
    db: Session,
    *,
    org_id: str,
    lead_id: str,
) -> dict[str, Any]:
    """Build context for an internal draft — never sends WhatsApp."""
    oid = _require_org_id(org_id)
    lead = get_org_lead(db, oid, lead_id)
    if not lead:
        return {"ok": False, "error": "لید در این سازمان پیدا نشد"}
    msgs = (
        db.query(Message)
        .filter(Message.org_id == oid, Message.lead_id == lead.id)
        .order_by(Message.created_at.desc())
        .limit(8)
        .all()
    )
    history = []
    for m in reversed(msgs):
        who = "مشتری" if m.direction == MessageDirection.inbound else "تیم"
        history.append(f"{who}: {(m.body or '')[:200]}")
    return {
        "ok": True,
        "lead_id": lead.id,
        "lead_name": lead.name,
        "stage": lead.stage,
        "phone": lead.phone or "",
        "history": history,
        "instruction": (
            "یک پیش‌نویس کوتاه فارسی برای پیگیری این لید بنویس. "
            "ارسال واتساپ نکن؛ فقط متن پیش‌نویس بده."
        ),
    }


def create_org_lead(
    db: Session,
    *,
    org_id: str,
    name: str = "",
    phone: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register a lead dictated in chat. The phone is the dedupe key."""
    oid = _require_org_id(org_id)
    from app.services.phone import normalize_phone_for_storage

    clean_name = (name or "").strip()[:200]
    digits = normalize_phone_for_storage(phone or "")
    if not clean_name and not digits:
        return {"ok": False, "error": "نام یا شماره لازم است"}
    if digits:
        from app.services.lead_identity import find_leads_by_mobile

        hits = find_leads_by_mobile(db, oid, digits)
        if hits:
            return {
                "ok": False,
                "exists": True,
                "lead_id": hits[0].id,
                "lead_name": hits[0].name,
            }
    lead = Lead(
        org_id=oid,
        name=clean_name or digits,
        phone=digits,
        notes=(notes or "").strip(),
        source_channel="chat",
        stage="جدید",
    )
    db.add(lead)
    db.flush()
    logger.info("pashmak create_lead org=%s lead=%s", oid, lead.id)
    return {"ok": True, "lead_id": lead.id, "lead_name": lead.name, "phone": lead.phone}


def append_lead_note(db: Session, *, org_id: str, lead_id: str, note: str) -> dict[str, Any]:
    oid = _require_org_id(org_id)
    lead = get_org_lead(db, oid, lead_id)
    if not lead:
        return {"ok": False, "error": "لید در این سازمان پیدا نشد"}
    text = (note or "").strip()
    if not text:
        return {"ok": False, "error": "متن یادداشت خالی است"}
    from app.services.jalali import jalali_date_label

    stamp = jalali_date_label(datetime.utcnow())
    lead.notes = f"{(lead.notes or '').strip()}\n[{stamp}] {text}".strip()
    lead.updated_at = datetime.utcnow()
    db.add(lead)
    db.flush()
    return {"ok": True, "lead_id": lead.id, "lead_name": lead.name, "notes": lead.notes}


def add_lead_tag(db: Session, *, org_id: str, lead_id: str, tag: str) -> dict[str, Any]:
    oid = _require_org_id(org_id)
    lead = get_org_lead(db, oid, lead_id)
    if not lead:
        return {"ok": False, "error": "لید در این سازمان پیدا نشد"}
    clean = (tag or "").strip().strip("«»").lstrip("#")[:40]
    if not clean:
        return {"ok": False, "error": "برچسب خالی است"}
    tags = list(lead.tags or [])
    if clean not in tags:
        tags.append(clean)
        lead.tags = tags
        lead.updated_at = datetime.utcnow()
        db.add(lead)
        db.flush()
    return {"ok": True, "lead_id": lead.id, "lead_name": lead.name, "tags": tags}


def complete_org_task(db: Session, *, org_id: str, text: str = "", task_id: str = "") -> dict[str, Any]:
    """Close an open task the operator named. Ambiguity is refused, never guessed —
    marking the wrong work item done loses the follow-up silently."""
    oid = _require_org_id(org_id)
    from app.services.jalali import normalize

    open_rows = (
        db.query(Task)
        .filter(
            Task.org_id == oid,
            Task.status.in_((TaskStatus.open, TaskStatus.in_progress)),
        )
        .order_by(Task.created_at.desc())
        .limit(50)
        .all()
    )
    if task_id:
        exact = next((t for t in open_rows if t.id == task_id), None)
        if not exact:
            return {"ok": False, "error": "وظیفه‌ای با آن شناسه باز نیست"}
        exact.status = TaskStatus.done
        db.add(exact)
        db.flush()
        return {"ok": True, "task_id": exact.id, "title": exact.title}

    words = [w for w in re.split(r"\s+", normalize(text)) if len(w) > 2]
    scored = [
        (sum(1 for w in words if w in normalize(t.title or "")), t)
        for t in open_rows
    ]
    scored = [(s, t) for s, t in scored if s]
    if not scored:
        names = "، ".join((t.title or "بی‌نام") for t in open_rows[:3]) or "—"
        return {"ok": False, "error": f"وظیفه مشخصی پیدا نشد. بازها: {names}"}
    top = max(s for s, _ in scored)
    tied = [t for s, t in scored if s == top]
    if len(tied) > 1:
        names = "، ".join((t.title or "بی‌نام") for t in tied[:3])
        return {"ok": False, "error": f"چند وظیفه یکسان نامزدند؛ دقیق‌تر بگو ({names})"}
    task = tied[0]
    task.status = TaskStatus.done
    db.add(task)
    db.flush()
    logger.info("pashmak complete_task org=%s task=%s", oid, task.id)
    return {"ok": True, "task_id": task.id, "title": task.title}


def detect_agent_actions(message: str) -> list[str]:
    """Names of the agent actions this message asks for.

    The keyword table lives in app.services.agent_tools (one registry, so the chat path
    and this helper cannot drift apart); these names stay for existing callers.
    """
    from app.services.agent_tools import detected_action_names

    return detected_action_names(message)


# Persian commands put the verb anywhere («روی پیشنهاد ببر», «قطع کن»), so the commit
# signal is a whole imperative token; a substring test would let «ممکن» authorize a write.
_MUTATE_TOKENS = frozenset(
    {
        "کن", "کنید", "بزن", "بزنید", "بذار", "ببر", "بردار", "حذف", "اضافه",
        "بساز", "ساز", "انجام", "واگذار", "اختصاص", "تغییر", "ثبت", "ایجاد", "به‌روز",
    }
)


def wants_mutation(message: str) -> bool:
    text = _normalize(message)
    return bool(_MUTATE_TOKENS.intersection(re.split(r"[^\w؀-ۿ]+", text)))


def extract_target_name(text: str) -> str:
    raw = text or ""
    # Try «name» or "name"
    m = re.search(r"[«\"]([^»\"]{2,80})[»\"]", raw)
    if m:
        return m.group(1).strip()
    # برای X / به X
    m2 = re.search(r"(?:برای|به)\s+([^\s،.؟?]{2,40})", raw)
    if m2:
        return m2.group(1).strip()
    return ""


def pick_lead(db: Session, org_id: str, message: str) -> Lead | None:
    name = extract_target_name(message)
    if name:
        hits = find_org_leads_by_name(db, org_id, name, limit=3)
        if len(hits) == 1:
            return hits[0]
        if hits:
            return hits[0]
    # fallback: hottest lead in org if user said "داغ‌ترین"
    if "داغ" in _normalize(message) or "برتر" in _normalize(message):
        hot = rank_hot_leads_today(db, org_id, limit=1)
        if hot:
            return get_org_lead(db, org_id, hot[0]["lead_id"])
    return None


def extract_stage(message: str) -> str | None:
    text = _normalize(message)
    for st in FUNNEL_STAGES:
        if st in text:
            return st
    if "از دست" in text:
        return "از دست رفته"
    aliases = {
        "جدید": "جدید",
        "پیگیری": "پیگیری",
        "پیشنهاد": "پیشنهاد",
        "خرید": "خرید",
        "بسته": "بسته",
        "مذاکره": "پیگیری",
    }
    for k, v in aliases.items():
        if k in text:
            return v
    return None


def run_agent_for_message(
    db: Session,
    *,
    org_id: str,
    message: str,
    user_id: str | None = None,
) -> str:
    """Plan and execute org-scoped tools for one chat turn. Returns a report or ''."""
    from app.services.agent_tools import run

    return run(db, org_id=org_id, message=message, user_id=user_id)
