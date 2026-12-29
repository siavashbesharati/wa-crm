"""Structured LLM lead enrichment from conversation history."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from app.services.persona import WorkspaceGate

from app.models import AiPolicy, Lead, Sprint, Task, TaskStatus
from app.services.ai_reply import (
    format_chat_history,
    generate_llm_text,
    get_org_ai_settings,
    llm_is_configured,
    load_chat_history,
)
from app.services.channel_labels import resolve_lead_channel_slug
from app.services.jalali import now_label
from app.services.lead_contact_capture import (
    apply_contact_fields_to_lead,
    looks_like_person_name,
)
from app.services import lead_notes
from app.services.crm_taxonomy import (
    ALLOWED_TAGS,
    FUNNEL_STAGES,
    TAG_LABELS_FA,
    filter_tags,
    is_terminal_stage,
    normalize_sentiment,
    normalize_stage,
)

ENRICH_SYSTEM = (
    "تو تحلیل‌گر CRM محافظه‌کار برای کسب‌وکار ایرانی هستی. "
    "هدف: برچسب‌گذاری دقیق فروش/پشتیبانی — نه متوقف‌کردن بی‌دلیل ربات. "
    "فقط یک آبجکت JSON معتبر برگردان؛ بدون مارک‌داون و بدون توضیح اضافه."
)

# Soft purchase / sales signals (do not treat as escalation)
_BUY_INTENT_RE = re.compile(
    r"(خرید|می\s*خوام\s*بخر|می‌خوام\s*بخر|سفارش|قیمت|رزرو|پرداخت|بخرم|خریدن)",
    re.IGNORECASE,
)
_HARD_ESCALATION_RE = re.compile(
    r"(شکایت|کلاهبردار|پول\s*من|وکیل|نارضای|مسخره|آشغال|دروغ|"
    r"با\s*انسان|با\s*کارشناس|اپراتور|مدیر|پشتیبان\s*انسان|"
    r"speak\s*to\s*(a\s*)?human|talk\s*to\s*(a\s*)?human|complaint|refund|scam)",
    re.IGNORECASE,
)

RISK_TAGS = frozenset({"churn_risk", "detractor", "needs_human", "complaint"})
ESCALATION_CONFIDENCE_MIN = 0.72

_JSON_FENCE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def _extract_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        return {}
    m = _JSON_FENCE.search(raw)
    if m:
        raw = m.group(1).strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(raw[start : end + 1])
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                return {}
        return {}


def _clamp_score(value: Any) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return 0.0
    return round(max(0.0, min(100.0, n)), 1)


def _clamp_confidence(value: Any) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return 0.5
    if n > 1.0 and n <= 100.0:
        n = n / 100.0
    return round(max(0.0, min(1.0, n)), 3)


def _clamp_intent(value: Any) -> float:
    """Buying-intent percent 0–100 (distinct from general lead_score)."""
    return _clamp_score(value)


def _looks_like_buy_intent(text: str) -> bool:
    return bool(_BUY_INTENT_RE.search(text or ""))


def estimate_buying_intent(
    *,
    message: str = "",
    tags: list[str] | None = None,
    lead_score: float = 0.0,
    llm_intent: Any = None,
) -> float:
    """Prefer LLM value when present; otherwise derive from tags/score/text cues."""
    if llm_intent is not None and str(llm_intent).strip() != "":
        try:
            return _clamp_intent(llm_intent)
        except (TypeError, ValueError):
            pass
    score = 25.0
    tagset = {str(t).lower() for t in (tags or [])}
    if "ready_to_buy" in tagset:
        score = max(score, 88.0)
    elif "high_intent" in tagset:
        score = max(score, 75.0)
    elif "price_sensitive" in tagset or "info_seeking" in tagset:
        score = max(score, 55.0)
    elif "qualified" in tagset:
        score = max(score, 60.0)
    if "low_intent" in tagset or "unqualified" in tagset:
        score = min(score, 30.0)
    if _looks_like_buy_intent(message):
        score = max(score, 70.0)
        if re.search(r"خرید|بخرم|سفارش|رزرو", message or ""):
            score = max(score, 82.0)
    # Blend lightly with lead_score so they stay related but not identical
    ls = _clamp_score(lead_score)
    blended = score * 0.7 + ls * 0.3
    return _clamp_intent(blended)


def _looks_like_hard_escalation(text: str) -> bool:
    return bool(_HARD_ESCALATION_RE.search(text or ""))


def sanitize_enrichment(
    parsed: dict[str, Any],
    *,
    message: str = "",
) -> dict[str, Any]:
    """Drop false-positive risk/escalation for normal sales chats."""
    tags_add = list(parsed.get("tags_add") or [])
    tags_remove = list(parsed.get("tags_remove") or [])
    sentiment = normalize_sentiment(str(parsed.get("sentiment") or ""))
    confidence = _clamp_confidence(parsed.get("confidence"))
    escalation = bool(parsed.get("escalation"))
    score = _clamp_score(parsed.get("lead_score"))
    msg = (message or "").strip()
    buying_intent = estimate_buying_intent(
        message=msg,
        tags=tags_add,
        lead_score=score,
        llm_intent=parsed.get("buying_intent"),
    )

    buyish = _looks_like_buy_intent(msg)
    hard = _looks_like_hard_escalation(msg)

    # Purchase interest is sales signal, not human escalation
    if buyish and not hard and sentiment != "negative":
        tags_add = [t for t in tags_add if t not in RISK_TAGS]
        escalation = False
        if "high_intent" not in tags_add:
            tags_add.append("high_intent")
        if "ready_to_buy" not in tags_add and re.search(r"خرید|بخرم|سفارش", msg):
            tags_add.append("ready_to_buy")
        # Clear stale risk tags on this lead when chat is clearly buying
        for t in RISK_TAGS:
            if t not in tags_remove:
                tags_remove.append(t)
        score = max(score, 70.0)
        buying_intent = max(buying_intent, 75.0)
        if not parsed.get("suggested_stage"):
            parsed["suggested_stage"] = "پیگیری"

    # needs_human / complaint / churn without negative tone or hard cue → drop
    if sentiment != "negative" and not hard:
        tags_add = [t for t in tags_add if t not in RISK_TAGS]
        if not hard:
            escalation = False

    # Low-confidence risk claims are ignored
    if confidence < ESCALATION_CONFIDENCE_MIN and not hard:
        tags_add = [t for t in tags_add if t not in RISK_TAGS]
        escalation = False

    # Only force escalation when negative + risk tag, or hard customer cue
    if hard and sentiment != "positive":
        escalation = True
        if "needs_human" not in tags_add:
            tags_add.append("needs_human")
    elif RISK_TAGS.intersection(tags_add) and sentiment == "negative" and confidence >= ESCALATION_CONFIDENCE_MIN:
        escalation = True
    else:
        # Do not keep LLM escalation=true alone without evidence
        if escalation and sentiment != "negative" and not hard:
            escalation = False

    parsed["tags_add"] = filter_tags(tags_add)
    parsed["tags_remove"] = filter_tags(tags_remove)
    parsed["sentiment"] = sentiment
    parsed["confidence"] = confidence
    parsed["escalation"] = escalation
    parsed["lead_score"] = score
    parsed["buying_intent"] = estimate_buying_intent(
        message=msg,
        tags=parsed["tags_add"],
        lead_score=score,
        llm_intent=buying_intent,
    )
    return parsed


def parse_enrichment(raw: dict[str, Any] | None, *, message: str = "") -> dict[str, Any]:
    data = raw or {}
    tags_add = filter_tags(data.get("tags_add") if isinstance(data.get("tags_add"), list) else [])
    tags_remove = filter_tags(
        data.get("tags_remove") if isinstance(data.get("tags_remove"), list) else []
    )
    note = str(data.get("note") or "").strip()[:800]
    sentiment = normalize_sentiment(str(data.get("sentiment") or ""))
    lead_score = _clamp_score(data.get("lead_score"))
    suggested = normalize_stage(str(data.get("suggested_stage") or ""))
    confidence = _clamp_confidence(data.get("confidence"))
    escalation = bool(data.get("escalation"))
    buying_intent = data.get("buying_intent")

    task_out = None
    task = data.get("task")
    if isinstance(task, dict):
        title = str(task.get("title") or "").strip()[:200]
        message_body = str(task.get("message") or "").strip()[:1000]
        try:
            due_hours = float(task.get("due_hours") if task.get("due_hours") is not None else 24)
        except (TypeError, ValueError):
            due_hours = 24.0
        due_hours = max(1.0, min(168.0, due_hours))
        try:
            priority = int(task["priority"]) if task.get("priority") is not None else None
        except (TypeError, ValueError):
            priority = None
        if priority is not None:
            priority = max(1, min(4, priority))
        reuse = str(task.get("reuse") or "").strip()[:200] or None
        if title or message_body:
            task_out = {
                "title": title or (message_body[:80] if message_body else "پیگیری AI"),
                "message": message_body or title,
                "due_hours": due_hours,
                "priority": priority,
                "reuse": reuse,
            }

    contact_name = str(data.get("contact_name") or "").strip()[:200]
    if contact_name and not looks_like_person_name(contact_name):
        contact_name = ""
    contact_phone = str(data.get("contact_phone") or "").strip()

    resolved_directives: list[dict[str, str]] = []
    items = data.get("resolved_directives")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            directive = str(item.get("line") or "").strip()[:200]
            if not directive:
                continue
            resolved_directives.append(
                {"line": directive, "resolution": str(item.get("resolution") or "").strip()[:160]}
            )
            if len(resolved_directives) >= 5:
                break

    parsed = {
        "tags_add": tags_add,
        "tags_remove": tags_remove,
        "note": note,
        "sentiment": sentiment,
        "lead_score": lead_score,
        "suggested_stage": suggested,
        "task": task_out,
        "escalation": escalation,
        "confidence": confidence,
        "buying_intent": buying_intent,
        "contact_name": contact_name,
        "contact_phone": contact_phone,
        "resolved_directives": resolved_directives,
    }
    return sanitize_enrichment(parsed, message=message)


def list_open_task_labels(db: Session, *, org_id: str, lead_id: str) -> list[str]:
    """Titles handed to the LLM so it reuses a task instead of piling up near-duplicates."""
    rows = (
        db.query(Task)
        .filter(
            Task.org_id == org_id,
            Task.lead_id == lead_id,
            Task.status.in_([TaskStatus.open, TaskStatus.in_progress]),
        )
        .order_by(Task.created_at.desc())
        .limit(5)
        .all()
    )
    out: list[str] = []
    for t in rows:
        title = (t.title or "").strip()
        if not title:
            continue
        stage = str(getattr(t, "stage", "") or "").strip()
        out.append(f"{title} ({stage})" if stage else title)
    return out


def build_enrich_prompts(
    *,
    lead: Lead,
    history_text: str,
    message: str,
    open_directives: list[str] | None = None,
    open_tasks: list[str] | None = None,
) -> tuple[str, str]:
    allowed = ", ".join(sorted(ALLOWED_TAGS))
    stages = ", ".join(FUNNEL_STAGES)
    current_tags = ", ".join(lead.tags or []) or "(none)"
    user = (
        f"امروز: {now_label()}\n"
        f"نام لید: {lead.name or 'مشتری'}\n"
        f"مرحله فعلی: {lead.stage or 'جدید'}\n"
        f"برچسب‌های فعلی: {current_tags}\n"
        f"امتیاز فعلی: {getattr(lead, 'lead_score', 0) or 0}\n\n"
        f"تاریخچه گفتگو:\n{history_text}\n\n"
        f"آخرین پیام مشتری:\n{(message or '').strip()}\n\n"
        "قواعد مهم (حتماً رعایت کن):\n"
        "- پیام‌هایی مثل «می‌خوام خرید کنم»، سوال قیمت، یا درخواست اطلاعات = فروش عادی.\n"
        "  برچسب‌های مناسب: high_intent / ready_to_buy / info_seeking / price_sensitive.\n"
        "  escalation=false و هرگز needs_human / churn_risk / complaint نگذار.\n"
        "- needs_human یا escalation=true فقط وقتی مشتری عصبانی است، شکایت دارد، "
        "تهدید حقوقی می‌کند، یا صریحاً می‌خواهد با انسان حرف بزند.\n"
        "- احساس negative را برای خرید عادی استفاده نکن؛ معمولاً neutral یا positive است.\n"
        "- اگر مطمئن نیستی، محافظه‌کار باش: escalation=false و بدون برچسب ریسک.\n\n"
        "خروجی JSON با این کلیدها:\n"
        "{\n"
        '  "tags_add": [],\n'
        '  "tags_remove": [],\n'
        '  "note": "خلاصه کوتاه فارسی برای یادداشت CRM",\n'
        '  "sentiment": "positive|neutral|negative",\n'
        '  "lead_score": 0-100,\n'
        '  "buying_intent": 0-100,\n'
        f'  "suggested_stage": یکی از [{stages}],\n'
        '  "task": null یا {"title":"...","message":"...","due_hours":24,"priority":1-4,'
        '"reuse":"عنوان یکی از وظایف باز یا null"},\n'
        '  "resolved_directives": [],\n'
        '  "escalation": false,\n'
        '  "confidence": 0-1\n'
        "}\n"
        "برای وظیفه اولویت را بر اساس فوریت گفتگو تعیین کن: ۱ بحرانی، ۲ بالا، ۳ متوسط، ۴ پایین.\n"
        "اگر task ساخته می‌شود، note را به‌عنوان خلاصه کوتاه و دقیق همین گفتگو تکمیل کن.\n"
        "buying_intent = احتمال خرید همین گفتگو (جدا از lead_score کلی).\n"
        "ready_to_buy≈۸۵–۹۵، high_intent≈۷۰–۸۵، سوال قیمت≈۵۵–۷۰، کنجکاوی≈۳۰–۵۰.\n"
        f"فقط از این برچسب‌ها استفاده کن: {allowed}\n"
        "اگر پیگیری فوری لازم نیست task را null بگذار."
    )
    directives = [str(d).strip() for d in (open_directives or []) if str(d).strip()]
    if directives:
        user += (
            "\n\nدستورهای باز تیم روی این مخاطب (یادداشت اپراتور، نه دانش سازمانی):\n"
            + "\n".join(f"- {d}" for d in directives[:8])
            + '\nاگر پیام‌های اخیر مشتری یکی از این موارد را واقعاً قطعی کرد، در "resolved_directives" بیاور:\n'
            '{"line":"چند کلمه از همان دستور","resolution":"چه شد، کوتاه"}\n'
            "فقط دربارهٔ دستورهای انسانی؛ خطوط [AI …] را هرگز فهرست نکن و اگر چیزی حل نشده فهرست را خالی بگذار."
        )
    tasks = [str(t).strip() for t in (open_tasks or []) if str(t).strip()]
    if tasks:
        user += (
            "\n\nوظایف باز این مخاطب:\n"
            + "\n".join(f"- {t}" for t in tasks[:5])
            + "\nاگر پیگیری جدید همان یکی از این وظایف است، در task مقدار reuse را عیناً روی همان عنوان بگذار و "
            "توضیح اضافه را در message بنویس؛ وظیفهٔ تازه فقط برای موضوع واقعاً جدید."
        )
    if resolve_lead_channel_slug(lead) == "divar":
        user += (
            "\n\nدیوار — اگر در آخرین پیام یا تاریخچه مشتری نام حقیقی یا موبایل ۰۹… داد، "
            "حتماً در JSON این کلیدها را پر کن (در غیر این صورت null):\n"
            '  "contact_name": "نام کوتاه فارسی یا null",\n'
            '  "contact_phone": "09XXXXXXXXX یا null"\n'
            "نام آگهی را contact_name نگذار؛ فقط نامی که خود مشتری گفت."
        )
    return ENRICH_SYSTEM, user


def generate_enrichment(
    db: Session,
    *,
    org_id: str,
    lead: Lead,
    message: str,
) -> dict[str, Any]:
    platform = get_org_ai_settings(db, org_id)
    if not llm_is_configured(platform):
        return parse_enrichment(
            {
                "tags_add": [],
                "note": "",
                "sentiment": "neutral",
                "lead_score": float(getattr(lead, "lead_score", 0) or 0),
                "suggested_stage": lead.stage,
                "confidence": 0.0,
            },
            message=message,
        )

    history = load_chat_history(db, org_id=org_id, lead_id=lead.id, limit=12)
    history_text = format_chat_history(history, current_message=message)
    system_prompt, user_prompt = build_enrich_prompts(
        lead=lead,
        history_text=history_text,
        message=message,
        open_directives=[
            ln.text for ln in lead_notes.parse_notes(lead.notes or "") if ln.kind == "directive"
        ],
        open_tasks=list_open_task_labels(db, org_id=org_id, lead_id=lead.id),
    )
    try:
        result = generate_llm_text(
            platform,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=0.2,
            db=db,
            org_id=org_id,
            source="lead_enrichment",
        )
        parsed = parse_enrichment(_extract_json(str(result.get("reply") or "")), message=message)
        parsed["provider"] = result.get("provider")
        parsed["model"] = result.get("model")
        return parsed
    except Exception as exc:  # noqa: BLE001
        return parse_enrichment(
            {
                "tags_add": [],
                "note": "",
                "sentiment": "neutral",
                "lead_score": float(getattr(lead, "lead_score", 0) or 0),
                "suggested_stage": lead.stage,
                "confidence": 0.0,
                "error": str(exc)[:200],
            },
            message=message,
        )


def merge_tags(current: list[str] | None, add: list[str], remove: list[str]) -> list[str]:
    cur = filter_tags(list(current or []))
    rem = set(filter_tags(remove))
    out = [t for t in cur if t not in rem]
    seen = set(out)
    for t in add:
        if t not in seen:
            out.append(t)
            seen.add(t)
    return out


def append_ai_note(notes: str, note: str, *, when: datetime | None = None) -> str:
    text = (note or "").strip()
    if not text:
        return notes or ""
    ts = (when or datetime.utcnow()).strftime("%Y-%m-%d %H:%M")
    line = f"[AI {ts}] {text}"
    existing = (notes or "").rstrip()
    if line in existing:
        return existing
    return f"{existing}\n{line}".strip() if existing else line


def should_auto_apply_stage(
    policy: AiPolicy | WorkspaceGate | None,
    *,
    current_stage: str,
    suggested: str | None,
    confidence: float,
) -> bool:
    if not policy or not getattr(policy, "auto_apply_stage", False):
        return False
    if not suggested or suggested == current_stage:
        return False
    if is_terminal_stage(suggested):
        return False
    if is_terminal_stage(current_stage):
        return False
    # Never leave the auto-reply stage allow-list — otherwise AI stops answering. An empty list is
    # empty on purpose (the organization, or its workspace, closed every stage) and grants nothing.
    allowed = list(policy.allowed_stages or [])
    if suggested not in allowed:
        return False
    min_c = float(getattr(policy, "min_confidence", 0.45) or 0.45)
    return confidence >= min_c


def maybe_create_ai_task(
    db: Session,
    *,
    org_id: str,
    lead: Lead,
    task_spec: dict[str, Any] | None,
    source_message_id: str = "",
    summary: str = "",
    tags: list[str] | None = None,
    suggested_stage: str = "",
) -> Any | None:
    if not task_spec:
        return None
    from app.services.contact_tasks import create_task_for_contact
    from fastapi import HTTPException

    title = str(task_spec.get("title") or "").strip()
    if not title:
        return None

    due_hours = float(task_spec.get("due_hours") or 24)
    due_at = datetime.utcnow() + timedelta(hours=due_hours)
    priority = task_spec.get("priority")
    if priority is None:
        task_tags = set(tags or [])
        if task_tags.intersection(RISK_TAGS) or task_spec.get("escalation"):
            priority = 1
        elif {"ready_to_buy", "high_intent"}.intersection(task_tags):
            priority = 2
        elif {"price_sensitive", "info_seeking"}.intersection(task_tags):
            priority = 3
        else:
            priority = 4
    description = []
    summary_text = (summary or "").strip()
    task_message = str(task_spec.get("message") or "").strip()
    if summary_text:
        description.append(f"خلاصه مکالمه توسط هوش مصنوعی :\n{summary_text}")
    if task_message and task_message != summary_text:
        description.append(f"اقدام پیشنهادی:\n{task_message}")
    body = "\n\n".join(description) or task_message

    stage = normalize_stage(str(suggested_stage or "")) or normalize_stage(getattr(lead, "stage", ""))
    # task_merge owns the board columns, so this stays a function-local import.
    from app.services import task_merge

    candidate = task_merge.find_merge_candidate(
        db,
        org_id=org_id,
        lead_id=lead.id,
        stage=stage or "",
        title=title,
        reuse=str(task_spec.get("reuse") or "").strip()[:200] or None,
    )
    if candidate is not None:
        return task_merge.apply_merge(
            db,
            candidate,
            message=body,
            due_hours=int(round(due_hours)),
            priority=int(priority or 2),
        )
    today = date.today()
    active_sprint = (
        db.query(Sprint)
        .filter(
            Sprint.org_id == org_id,
            Sprint.starts_on <= today,
            Sprint.ends_on >= today,
        )
        .order_by(Sprint.starts_on.desc(), Sprint.created_at.desc())
        .first()
    )
    try:
        task = create_task_for_contact(
            db,
            org_id=org_id,
            lead_id=lead.id,
            sprint_id=active_sprint.id if active_sprint else None,
            title=title,
            stage=stage or "",
            message=body,
            due_at=due_at,
            source="ai",
            source_message_id=source_message_id or "",
            priority=priority,
            # task chips are free text on the board, so they ship in the shop's own language
            tags=[TAG_LABELS_FA.get(t, t) for t in (tags or [])],
        )
    except HTTPException:
        return None
    return task


def apply_enrichment_to_lead(
    db: Session,
    *,
    org_id: str,
    lead: Lead,
    enrichment: dict[str, Any],
    message_id: str = "",
    policy: AiPolicy | WorkspaceGate | None = None,
) -> dict[str, Any]:
    """Mutate lead from enrichment; caller commits. Returns applied summary.

    `policy` may be a workspace gate — it must carry every field read below
    (auto_apply_stage, allowed_stages, min_confidence, pause_bot_on_escalate).
    """
    contact_applied = apply_contact_fields_to_lead(
        lead,
        contact_name=str(enrichment.get("contact_name") or "").strip() or None,
        contact_phone=str(enrichment.get("contact_phone") or "").strip() or None,
        force_name_on_divar=True,
        # The model has read the conversation, so a name it returns is a name the customer stated —
        # unlike a lone line of chat, which the regex path cannot tell from «گرونه».
        stated_explicitly=True,
    )
    if contact_applied.get("phone"):
        from app.services.lead_identity import merge_if_phone_collision

        lead = merge_if_phone_collision(db, org_id, lead)

    tags_before = list(lead.tags or [])
    new_tags = merge_tags(
        tags_before,
        list(enrichment.get("tags_add") or []),
        list(enrichment.get("tags_remove") or []),
    )
    lead.tags = new_tags
    note = str(enrichment.get("note") or "").strip()
    if note:
        lead.notes = append_ai_note(lead.notes or "", note)

    for item in list(enrichment.get("resolved_directives") or []):
        if not isinstance(item, dict):
            continue
        directive = str(item.get("line") or "").strip()
        if not directive:
            continue
        before = lead.notes or ""
        after = lead_notes.resolve_line(
            before, directive, str(item.get("resolution") or "").strip()[:160]
        )
        if after != before:
            lead.notes = after

    score = _clamp_score(enrichment.get("lead_score"))
    lead.lead_score = score

    suggested = enrichment.get("suggested_stage")
    confidence = _clamp_confidence(enrichment.get("confidence"))
    stage_applied = False
    if should_auto_apply_stage(
        policy,
        current_stage=lead.stage or "",
        suggested=suggested,
        confidence=confidence,
    ):
        lead.stage = suggested
        stage_applied = True

    buying_intent = estimate_buying_intent(
        message="",
        tags=new_tags,
        lead_score=score,
        llm_intent=enrichment.get("buying_intent"),
    )

    meta = dict(lead.ai_meta or {}) if isinstance(lead.ai_meta, dict) else {}
    prev_mem = meta.get("memory") if isinstance(meta.get("memory"), dict) else {}
    prev_summary = str(prev_mem.get("summary") or "").strip()
    mem_summary = (note or prev_summary)[:400]
    meta.update(
        {
            "sentiment": enrichment.get("sentiment") or "neutral",
            "suggested_stage": suggested or "",
            "last_enriched_at": datetime.utcnow().isoformat() + "Z",
            "last_message_id": message_id or "",
            "confidence": confidence,
            "escalation": bool(enrichment.get("escalation")),
            "buying_intent": buying_intent,
            "memory": {
                "summary": mem_summary,
                "updated_at": datetime.utcnow().isoformat() + "Z",
            },
        }
    )
    lead.ai_meta = meta
    lead.updated_at = datetime.utcnow()

    task = maybe_create_ai_task(
        db,
        org_id=org_id,
        lead=lead,
        task_spec=enrichment.get("task"),
        source_message_id=message_id,
        summary=note,
        tags=new_tags,
        suggested_stage=suggested or "",
    )

    escalated = False
    pause_bot = False
    sentiment = enrichment.get("sentiment") or "neutral"
    risk_on_lead = bool(RISK_TAGS.intersection(new_tags)) and sentiment == "negative"
    true_escalation = bool(enrichment.get("escalation")) and sentiment == "negative"
    true_escalation = true_escalation or risk_on_lead

    if true_escalation:
        escalated = True
        pause_on = True if policy is None else bool(getattr(policy, "pause_bot_on_escalate", True))
        # Pause only when tone is negative AND risk evidence exists.
        should_pause = pause_on and sentiment == "negative" and (
            bool(RISK_TAGS.intersection(new_tags)) or bool(enrichment.get("escalation"))
        )
        if should_pause and not lead.bot_paused:
            lead.bot_paused = True
            pause_bot = True
        if not task:
            task = maybe_create_ai_task(
                db,
                org_id=org_id,
                lead=lead,
                task_spec={
                    "title": "پیگیری اضطراری / ریسک از دست رفتن",
                    "message": note or "گفتگو نیاز به مداخله انسانی دارد.",
                    "due_hours": 4,
                    "priority": 1,
                },
                source_message_id=message_id,
                summary=note,
                tags=new_tags,
            )
    elif not task and {"high_intent", "ready_to_buy"}.intersection(new_tags):
        # Soft sales follow-up — never pauses the bot
        task = maybe_create_ai_task(
            db,
            org_id=org_id,
            lead=lead,
            task_spec={
                "title": "پیگیری فرصت خرید",
                "message": note or "مشتری قصد خرید دارد؛ پیگیری فروش.",
                "due_hours": 24,
                "priority": 2,
            },
            source_message_id=message_id,
            summary=note,
            tags=new_tags,
        )

    return {
        "tags": new_tags,
        "tags_added": [t for t in new_tags if t not in tags_before],
        "contact_captured": contact_applied,
        "lead_score": score,
        "buying_intent": buying_intent,
        "suggested_stage": suggested or "",
        "stage_applied": stage_applied,
        "stage": lead.stage,
        "task_id": getattr(task, "id", None),
        "escalated": escalated,
        "bot_paused": pause_bot,
        "sentiment": enrichment.get("sentiment") or "neutral",
        "confidence": confidence,
    }
