"""Tool registry for the chat agent — the single answer to «what can the agent do?».

The chat page is the UI, so anything a screen can do must be reachable from a message.
Tools here are dispatch: argument extraction plus rendering. Actual writes stay in
app.services.pashmak_agent (org-scoped primitives) so tenant rules live in one file.

Two rules the design depends on:
  * Planning is keyword-first. It is free, deterministic and works with no model
    configured — the desktop edition is offline more often than the hosted one.
  * The planner model only ever *names* things («علی رضایی», «سارا»). Lead, member and
    time resolution happen in Python against this org. A hallucinated id can therefore
    not address another tenant's row, and «فردا ساعت ۸» is parsed by jalali.py, not
    guessed by the model.

Nothing in this file sends WhatsApp / Bale / Divar messages.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.models import Lead, Membership, Message, MessageDirection, Task, TaskStatus, User
from app.services import org_analytics as oa
from app.services.jalali import jalali_stamp, normalize, resolve_datetime_fa
from app.services.pashmak_agent import (
    AGENT_ACTIONS,
    add_lead_tag,
    append_lead_note,
    assign_lead,
    build_morning_brief,
    complete_org_task,
    create_followup_task,
    create_org_lead,
    create_reminder_from_message,
    draft_followup_for_lead,
    extract_stage,
    extract_target_name,
    find_org_leads_by_name,
    format_brief_report,
    pick_lead,
    resolve_org_member,
    set_bot_paused,
    set_lead_stage,
    wants_mutation,
)

logger = logging.getLogger("agent_tools")

MAX_TOOLS = 3


@dataclass(frozen=True)
class Tool:
    name: str
    desc: str
    keywords: tuple[str, ...] = ()
    write: bool = False
    needs_lead: bool = False
    intent: str = ""


@dataclass
class Args:
    """Everything a handler may need, resolved inside one org before it runs."""

    text: str
    user_id: str | None = None
    lead: Lead | None = None
    member: User | None = None
    name: str = ""
    phone: str = ""
    stage: str = ""
    note: str = ""
    tag: str = ""
    due: datetime | None = None
    limit: int = 5


TOOLS: tuple[Tool, ...] = (
    # ── reads ────────────────────────────────────────────────────────────────
    Tool(
        "brief",
        "گزارش کامل امروز: لیدهای داغ، ریسک‌ها، وظایف باز، سلامت کانال‌ها",
        ("بریفینگ", "خلاصه امروز", "گزارش امروز", "وضعیت امروز", "صبح بخیر", "morning brief"),
    ),
    Tool(
        "find_lead",
        "جستجوی لید با نام یا شماره موبایل",
        ("پیدا کن", "جستجو", "شماره", "کیه", "کی هست", "این شماره"),
    ),
    Tool(
        "lead_detail",
        "پرونده یک لید: مرحله، امتیاز، برچسب، یادداشت، آخرین پیام‌ها",
        ("جزئیات", "پرونده", "سوابق", "درباره", "تاریخچه"),
        needs_lead=True,
    ),
    Tool(
        "open_tasks",
        "لیست وظایف و یادآوری‌های باز و مواعد گذشته",
        ("وظایف باز", "کارهای باز", "چه کاری", "مواعد", "عقب افتاده", "یادآوری‌های"),
    ),
    Tool(
        "team_members",
        "اعضای تیم و نقششان",
        ("اعضای تیم", "تیم ما", "کیا توی تیم", "لیست کاربران", "همکاران"),
    ),
    Tool(
        "search_kb",
        "جستجو در دانش سازمان (مستندات، فایل‌ها، گفتگوها)",
        ("توی مستندات", "دانش سازمان", "مقالات", "فایل‌ها رو بگرد", "knowledge"),
    ),
    Tool("hot_leads", "داغ‌ترین لیدهای آماده خرید", ("داغ‌ترین", "داغ ترین", "آماده خرید", "hot"), intent=oa.INTENT_HOT_TODAY),
    Tool("risk_leads", "لیدهای در معرض ریسک / نیازمند مداخله انسانی", ("ریسک", "در معرض", "ناراضی", "escalation"), intent=oa.INTENT_RISK),
    Tool("open_leads", "لیدهای باز در قیف", ("لیدهای باز", "قیف باز", "همه لیدها"), intent=oa.INTENT_OPEN_LEADS),
    Tool("top_sellers", "فروشندگان برتر بر اساس معاملات بسته‌شده", ("پرفروش", "فروشنده برتر", "بهترین فروشنده"), intent=oa.INTENT_TOP_SELLER),
    Tool("top_operators", "اپراتورهای کارآمد", ("اپراتور", "کارآمد", "بهترین اپراتور"), intent=oa.INTENT_TOP_OPERATOR),
    Tool("top_buyers", "خریداران برتر", ("خریدار برتر", "پرخریدار"), intent=oa.INTENT_TOP_BUYER),
    Tool("task_stats", "رتبه‌بندی انجام وظایف هر کارمند", ("وظایف انجام", "تکمیل وظیفه", "کارنامه"), intent=oa.INTENT_TASKS_COMPLETED),
    Tool("playbook", "قدم بعدی برای هر لید داغ", ("قدم بعدی", "پلی‌بوک", "چیک کنم", "چیکار کنم"), intent=oa.INTENT_LEAD_PLAYBOOK),
    # ── writes ───────────────────────────────────────────────────────────────
    Tool(
        "remind",
        "یادآوری زمانی برای خود کاربر (مثلاً فردا ساعت ۸ به علی زنگ بزنم)",
        ("یادم بیار", "یادم بیانداز", "یادم بنداز", "یاد اوری", "یادآوری", "فراموش نکن", "نباید فراموش", "remind me"),
        write=True,
    ),
    Tool(
        "create_task",
        "ساخت وظیفه پیگیری برای یک لید",
        ("وظیفه بساز", "تسک بساز", "ایجاد وظیفه", "ثبت وظیفه", "پیگیری بذار", "task بساز"),
        write=True,
        needs_lead=True,
    ),
    Tool(
        "create_lead",
        "ثبت لید جدید با نام و شماره",
        ("لید جدید", "مشتری جدید", "ثبت شماره", "شماره رو ذخیره", "لید بساز"),
        write=True,
    ),
    Tool(
        "assign_lead",
        "واگذار کردن لید به یکی از اعضای تیم",
        ("اختصاص بده", "واگذار کن", "مسئول کن", "assign"),
        write=True,
        needs_lead=True,
    ),
    Tool(
        "set_stage",
        "تغییر مرحله لید در قیف فروش",
        ("مرحله+کن", "مرحله+بزن", "مرحله+ببر", "مرحله+بذار", "مرحله+تغییر", "stage"),
        write=True,
        needs_lead=True,
    ),
    Tool(
        "pause_bot",
        "خاموت کردن ربات برای یک لید",
        ("ربات+متوقف", "ربات+قطع", "ربات+خاموش", "توقف+ربات", "pause bot"),
        write=True,
        needs_lead=True,
    ),
    Tool(
        "resume_bot",
        "دوباره فعال کردن ربات برای یک لید",
        ("ربات+وصل", "ربات+روشن", "ربات+فعال", "ادامه ربات"),
        write=True,
        needs_lead=True,
    ),
    Tool(
        "add_note",
        "افزودن یادداشت به پرونده لید",
        ("یادداشت بذار", "یادداشت کن", "ذکر کن برای", "note بزن"),
        write=True,
        needs_lead=True,
    ),
    Tool(
        "add_tag",
        "افزودن برچسب به لید",
        ("برچسب بزن", "تگ بزن", "برچسب بذار"),
        write=True,
        needs_lead=True,
    ),
    Tool(
        "complete_task",
        "انجام‌شده علامت زدن یک وظیفه",
        ("انجام شد", "تمام شد", "بستن وظیفه", "تسک رو بزن"),
        write=True,
    ),
    Tool(
        "draft_followup",
        "پیش‌نویس متن پیگیری برای لید (بدون ارسال)",
        ("پیش‌نویس", "پیش نویس", "draft", "متن پیام برای", "پیام بنویس برای"),
        needs_lead=True,
    ),
)

BY_NAME: dict[str, Tool] = {t.name: t for t in TOOLS}
CATALOG = "\n".join(f"- {t.name}: {t.desc}" for t in TOOLS)

_PHONE_RE = re.compile(r"(?:\+?989|09)\d{9}")


# ── argument extraction ──────────────────────────────────────────────────────


def extract_phone(text: str) -> str:
    """First Iranian mobile in the message, as ASCII digits (۰۹۱۲… included)."""
    compact = re.sub(r"[\s\-()]", "", normalize(text))
    hit = _PHONE_RE.search(compact)
    return hit.group(0) if hit else ""


def resolve_lead(db: Session, org_id: str, message: str, raw: dict[str, Any] | None = None) -> Lead | None:
    raw = raw or {}
    named = str(raw.get("lead") or raw.get("name") or "").strip()
    if named:
        hits = find_org_leads_by_name(db, org_id, named, limit=3)
        if len(hits) == 1:
            return hits[0]
        if hits:
            return hits[0]
    phone = str(raw.get("phone") or "") or extract_phone(message)
    if phone:
        from app.services.lead_identity import find_leads_by_mobile

        found = find_leads_by_mobile(db, org_id, phone)
        if found:
            return found[0]
    return pick_lead(db, org_id, message)


def build_args(
    db: Session,
    org_id: str,
    tool: Tool,
    message: str,
    user_id: str | None,
    raw: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> Args:
    raw = raw or {}
    text = str(raw.get("text") or "").strip() or message
    args = Args(text=text, user_id=user_id)
    args.name = str(raw.get("name") or "").strip() or extract_target_name(text)
    args.phone = str(raw.get("phone") or "").strip() or extract_phone(text)
    args.stage = str(raw.get("stage") or "").strip() or extract_stage(text)
    args.note = str(raw.get("note") or "").strip()
    args.tag = str(raw.get("tag") or "").strip()
    try:
        args.limit = max(1, min(int(raw.get("limit") or 5), 20))
    except (TypeError, ValueError):
        args.limit = 5
    if tool.needs_lead or tool.name in ("find_lead", "lead_detail", "remind", "create_lead"):
        args.lead = resolve_lead(db, org_id, text, raw)
    when = str(raw.get("when") or "").strip()
    if tool.name in ("remind", "create_task") or when:
        args.due = resolve_datetime_fa(when or text, now=now)
    if tool.name == "assign_lead":
        member_raw = str(raw.get("member") or "").strip() or _after_to(text)
        args.member = resolve_org_member(db, org_id, member_raw) if member_raw else None
    return args


_ASSIGN_SPLIT = re.compile(r"\s+(?:به|بیاد|واسه)\s+")


def _after_to(text: str) -> str:
    """«علی را واگذار کن به سارا» → «سارا»."""
    parts = _ASSIGN_SPLIT.split((text or "").strip(), maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


# ── planning ─────────────────────────────────────────────────────────────────


def match_tools(message: str) -> list[Tool]:
    """Keyword pass: deterministic, offline, no tokens."""
    text = _text(message)
    if not text:
        return []
    hits = [t for t in TOOLS if any(_key_hit(k, text) for k in t.keywords)]
    # A write beats a read when the user gave an instruction, and a longer phrase is a
    # stronger signal than a short one («داغ‌ترین» outranks a bare «لید»).
    hits.sort(key=lambda t: (not t.write, -max((len(k) for k in t.keywords), default=0)))
    return hits[:MAX_TOOLS]


def _text(message: str) -> str:
    return normalize(message).replace("ي", "ی").replace("ك", "ک")


def _normalize_key(key: str) -> str:
    return key.lower().replace("ي", "ی").replace("ك", "ک")


def _key_hit(key: str, text: str) -> bool:
    """A key may be an AND-phrase: «مرحله+کن» needs both words. One keyword table instead
    of the two-list test the old dispatcher needed, and no substring accidents («لید » would
    match every row that merely contains «لیدها» once stripped)."""
    return all(part in text for part in _normalize_key(key).split("+") if part)


# «کن» lives inside ممکن/آشکار, so this over-triggers; the cost of a false positive is one
# short completion that returns {"calls":[]}, versus never reaching an unmapped capability.
_PLANNER_HINTS = (
    "کن", "بزن", "بساز", "بده", "ثبت", "اضافه", "حذف", "بردار", "لیست", "نشان",
    "بگو", "چند", "کی", "کدام", "آمار", "گزارش", "وضعیت", "یادآوری", "پیدا", "جستجو", "؟", "?",
)


def _looks_actionable(message: str) -> bool:
    text = normalize(message)
    return 4 <= len(text) <= 300 and any(h in text for h in _PLANNER_HINTS)


def plan(db: Session, org_id: str, message: str, *, user_id: str | None = None, allow_llm: bool = True) -> list[tuple[Tool, dict[str, Any]]]:
    """Which tools, with which raw args. Keyword first, model only as a fallback."""
    text = (message or "").strip()
    if not text:
        return []
    matched = match_tools(text)
    if matched:
        return [(t, {}) for t in matched]
    if not allow_llm:
        return []
    from app.config import get_settings

    if not get_settings().agent_llm_planner or not _looks_actionable(text):
        return []
    return _plan_with_llm(db, org_id, text)


def _plan_with_llm(db: Session, org_id: str, message: str) -> list[tuple[Tool, dict[str, Any]]]:
    try:
        from app.services.ai_reply import generate_llm_text, get_org_ai_settings

        system = (
            "تو برنامه‌ریز ابزار یک CRM فارسی‌زبانی. با توجه به پیام کاربر، حداکثر ۳ ابزار از لیست زیر انتخاب کن.\n"
            f"ابزارها:\n{CATALOG}\n"
            "فقط JSON خالی بفرست، بدون توضیح: "
            '{"calls":[{"tool":"create_lead","name":"علی","phone":"0912…","lead":"نام لید",'
            '"member":"نام همکار","stage":"پیگیری","when":"فردا ساعت ۸","note":"متن","tag":"برچسب"}]}\n'
            "اگر هیچ ابزاری لازم نیست: {\"calls\":[]}\n"
            "هرگز چیزی را برای ارسال پیام به واتساپ انتخاب نکن؛ چنین ابزاری وجود ندارد."
        )
        result = generate_llm_text(
            get_org_ai_settings(db, org_id),
            system_prompt=system,
            user_prompt=message[:600],
            temperature=0.0,
            db=db,
            org_id=org_id,
            source="agent_planner",
        )
        raw = (result.get("reply") or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
        data = json.loads(raw)
    except Exception:  # noqa: BLE001 - a planner that cannot parse must not break the chat
        logger.debug("agent planner failed", exc_info=True)
        return []
    calls: list[tuple[Tool, dict[str, Any]]] = []
    for item in (data.get("calls") or [])[:MAX_TOOLS]:
        name = str((item or {}).get("tool") or "").strip()
        tool = BY_NAME.get(name)
        if tool:
            args = item if isinstance(item, dict) else {}
            calls.append((tool, args))
    return calls


# ── handlers ─────────────────────────────────────────────────────────────────


def _lead_line(lead: Lead) -> str:
    bits = [lead.name or "(بی‌نام)", lead.phone or "—", lead.stage or "—"]
    if lead.assignee_id:
        bits.append(f"مسئول: {lead.assignee_id}")
    return " · ".join(bits)


def _find_lead(db: Session, org_id: str, args: Args) -> str:
    hits: list[Lead] = []
    if args.phone:
        from app.services.lead_identity import find_leads_by_mobile

        hits = find_leads_by_mobile(db, org_id, args.phone)
    if not hits and args.name:
        hits = find_org_leads_by_name(db, org_id, args.name, limit=args.limit)
    if not hits and args.lead:
        hits = [args.lead]
    if not hits:
        return "- جستجو: لیدی با این نام یا شماره در این سازمان نیست."
    return "- جستجو: " + " | ".join(_lead_line(l) for l in hits[: args.limit])


def _lead_detail(db: Session, org_id: str, args: Args) -> str:
    lead = args.lead
    if not lead:
        return _no_lead("پرونده")
    msgs = (
        db.query(Message)
        .filter(Message.org_id == org_id, Message.lead_id == lead.id)
        .order_by(Message.created_at.desc())
        .limit(5)
        .all()
    )
    lines = [
        f"- پرونده «{lead.name or '(بی‌نام)'}»",
        f"  شماره: {lead.phone or '—'} · مرحله: {lead.stage or '—'} · امتیاز: {lead.lead_score:.0f}",
        f"  برچسب‌ها: {'، '.join(lead.tags or []) or '—'} · ربات: {'خاموش' if lead.bot_paused else 'روشن'}",
        f"  یادداشت: {(lead.notes or '—').strip()[:300]}",
    ]
    if msgs:
        lines.append("  آخرین پیام‌ها:")
        for m in reversed(msgs):
            who = "مشتری" if m.direction == MessageDirection.inbound else "تیم"
            lines.append(f"   - {who}: {(m.body or '').strip()[:160]}")
    else:
        lines.append("  بدون پیام.")
    return "\n".join(lines)


def _open_tasks(db: Session, org_id: str, args: Args) -> str:
    from app.services.reminders import summary

    out = summary(db, org_id=org_id)
    rows = (
        db.query(Task)
        .filter(Task.org_id == org_id, Task.status.in_((TaskStatus.open, TaskStatus.in_progress)))
        .order_by(Task.due_at.is_(None), Task.due_at)
        .limit(args.limit)
        .all()
    )
    lines = [f"- وظایف باز: {len(rows)} · مواعد گذشته/امروز: {out['count']}"]
    for t in rows:
        due = jalali_stamp(t.due_at) if t.due_at else "بدون موعد"
        lines.append(f"  · {t.title or '(بی‌نام)'} — {due}")
    if len(lines) == 1:
        lines.append("  موردی نیست.")
    return "\n".join(lines)


def _team_members(db: Session, org_id: str, args: Args) -> str:
    rows = db.query(Membership).filter(Membership.org_id == org_id).all()
    if not rows:
        return "- تیم: عضو ثبت‌شده‌ای نیست."
    lines = ["- اعضای تیم:"]
    for m in rows:
        user = db.get(User, m.user_id)
        if not user:
            continue
        role = str(getattr(m.role, "value", m.role) or "")
        lines.append(f"  · {user.display_name or user.phone or user.id} — {role}")
    return "\n".join(lines)


def _search_kb(db: Session, org_id: str, args: Args) -> str:
    try:
        from app.services.kb_retrieval import retrieve, titles_for

        chunks = retrieve(db, org_id, args.text, k=3)
    except Exception:  # noqa: BLE001 - embeddings may be unconfigured on a fresh install
        return "- دانش: جستجوی معنایی روی این سازمان آماده نیست."
    if not chunks:
        return "- دانش: نتیجه‌ای برای این پرسش پیدا نشد."
    titles = titles_for(db, chunks)
    lines = ["- از دانش سازمان:"]
    for chunk, score in chunks:
        title = titles.get(getattr(chunk, "doc_id", ""), "") or "برگه"
        body = " ".join((chunk.content or "").split())[:220]
        lines.append(f"  · {title} ({float(score):.2f}): {body}")
    return "\n".join(lines)


def _analytics(db: Session, org_id: str, args: Args, intent: str) -> str:
    report = oa.format_analytics_report(oa.run_analytics(db, org_id, [intent], limit=args.limit))
    if not report:
        return "- آمار: داده کافی ثبت نشده."
    body = "\n".join(line for line in report.splitlines() if line.strip() and not line.startswith("###"))
    return "- آمار (فقط این سازمان):\n" + body


def _no_lead(label: str) -> str:
    return f"- {label}: لید مشخص نشد. نام را داخل «» بنویس یا بگو برای [نام]."


def _pending(label: str, line: str) -> str:
    return f"- {label}: پیشنهاد — {line}\n  برای اجرا بنویس «انجام بده»."


def _remind(db: Session, org_id: str, args: Args) -> str:
    return create_reminder_from_message(
        db, org_id=org_id, message=args.text, user_id=args.user_id, due=args.due
    )


def _create_task(db: Session, org_id: str, args: Args) -> str:
    lead = args.lead
    if not lead:
        return _no_lead("وظیفه")
    title = (args.name or f"پیگیری {lead.name}").strip()[:200]
    if not wants_mutation(args.text):
        return _pending("وظیفه", f"برای «{lead.name}» وظیفه «{title}» بسازم؟")
    res = create_followup_task(
        db,
        org_id=org_id,
        lead_id=lead.id,
        title=title,
        message=args.note or "ساخته‌شده توسط ایجنت",
        created_by_id=args.user_id,
        due_at=args.due,
    )
    if not res.get("ok"):
        return f"- وظیفه: {res.get('error')}"
    when = f" · {jalali_stamp(args.due)}" if args.due else ""
    return f"- وظیفه: ثبت شد · {res.get('lead_name')} · {res.get('title')}{when}"


def _create_lead(db: Session, org_id: str, args: Args) -> str:
    if not args.name and not args.phone:
        return "- لید جدید: نام یا شماره لازم است."
    if not wants_mutation(args.text):
        return _pending("لید جدید", f"«{args.name or args.phone}» ثبت شود؟")
    res = create_org_lead(db, org_id=org_id, name=args.name, phone=args.phone, notes=args.note)
    if res.get("exists"):
        return f"- لید جدید: «{res.get('lead_name')}» با همین شماره از قبل در سیستم است."
    if not res.get("ok"):
        return f"- لید جدید: {res.get('error')}"
    return f"- لید جدید: ثبت شد · {res.get('lead_name')} · {res.get('phone', '')}"


def _assign(db: Session, org_id: str, args: Args) -> str:
    lead, member = args.lead, args.member
    if not lead:
        return _no_lead("اختصاص")
    if not member:
        return "- اختصاص: عضو تیم با آن نام در این سازمان پیدا نشد. اول «اعضای تیم» را بپرس."
    if not wants_mutation(args.text):
        return _pending("اختصاص", f"«{lead.name}» به {member.display_name or member.phone} داده شود؟")
    res = assign_lead(db, org_id=org_id, lead_id=lead.id, assignee_user_id=member.id)
    if not res.get("ok"):
        return f"- اختصاص: {res.get('error')}"
    return f"- اختصاص: انجام شد · {lead.name} → {member.display_name or member.phone}"


def _set_stage(db: Session, org_id: str, args: Args) -> str:
    lead = args.lead
    if not lead:
        return _no_lead("مرحله")
    if not args.stage:
        return "- مرحله نامشخص است (مثلاً پیگیری / پیشنهاد / خرید)."
    if not wants_mutation(args.text):
        return _pending("مرحله", f"«{lead.name}» → {args.stage}؟")
    res = set_lead_stage(db, org_id=org_id, lead_id=lead.id, stage=args.stage)
    if not res.get("ok"):
        return f"- مرحله: {res.get('error')}"
    return f"- مرحله: به‌روز شد · {lead.name} → {res.get('stage')}"


def _bot(db: Session, org_id: str, args: Args, *, paused: bool) -> str:
    lead = args.lead
    if not lead:
        return _no_lead("ربات")
    state = "متوقف" if paused else "فعال"
    if not wants_mutation(args.text):
        return _pending("ربات", f"ربات برای «{lead.name}» {state} شود؟")
    res = set_bot_paused(db, org_id=org_id, lead_id=lead.id, paused=paused)
    if not res.get("ok"):
        return f"- ربات: {res.get('error')}"
    return f"- ربات: {state} شد · {lead.name}"


def _add_note(db: Session, org_id: str, args: Args) -> str:
    lead = args.lead
    if not lead:
        return _no_lead("یادداشت")
    note = args.note or _strip_command(args.text)
    if not note:
        return "- یادداشت: متنی که باید ثبت شود را بنویس."
    if not wants_mutation(args.text):
        return _pending("یادداشت", f"«{note[:80]}» به «{lead.name}» اضافه شود؟")
    res = append_lead_note(db, org_id=org_id, lead_id=lead.id, note=note)
    if not res.get("ok"):
        return f"- یادداشت: {res.get('error')}"
    return f"- یادداشت: ثبت شد · {lead.name}"


def _add_tag(db: Session, org_id: str, args: Args) -> str:
    lead = args.lead
    if not lead:
        return _no_lead("برچسب")
    tag = (args.tag or _tag_from_text(args.text)).strip()
    if not tag:
        return "- برچسب: نام برچسب را بنویس."
    if not wants_mutation(args.text):
        return _pending("برچسب", f"«{tag}» به «{lead.name}» اضافه شود؟")
    res = add_lead_tag(db, org_id=org_id, lead_id=lead.id, tag=tag)
    if not res.get("ok"):
        return f"- برچسب: {res.get('error')}"
    return f"- برچسب: ثبت شد · {lead.name} · {'، '.join(res.get('tags') or [])}"


def _complete_task(db: Session, org_id: str, args: Args) -> str:
    # No confirm step: «کار علی انجام شد» is already the instruction, and the alternative
    # (asking again) reads as the agent not understanding Persian.
    res = complete_org_task(db, org_id=org_id, text=args.text)
    if not res.get("ok"):
        return f"- وظیفه: {res.get('error')}"
    due = f" · {jalali_stamp(args.due)}" if args.due else ""
    return f"- وظیفه: انجام شد · {res.get('title')}{due}"


def _draft(db: Session, org_id: str, args: Args) -> str:
    lead = args.lead
    if not lead:
        return _no_lead("پیش‌نویس")
    draft = draft_followup_for_lead(db, org_id=org_id, lead_id=lead.id)
    if not draft.get("ok"):
        return f"- پیش‌نویس: {draft.get('error')}"
    hist = "\n".join(draft.get("history") or []) or "(بدون پیام)"
    return (
        f"- پیش‌نویس برای «{draft['lead_name']}» (مرحله {draft.get('stage')}).\n"
        f"  تاریخچه این سازمان:\n{hist}\n"
        f"  {draft.get('instruction')}\n"
        "  توجه: پیام را به واتساپ نفرست؛ فقط متن پیشنهاد بده."
    )


_COMMAND_PREFIX = re.compile(r"^.{0,40}?(یادداشت بذار|یادداشت کن|note بزن|برچسب بزن|تگ بزن|برچسب بذار)\s*[:—-]?\s*")


def _strip_command(text: str) -> str:
    """«برای علی یادداشت بذار: قرارداد امضا شد» → «قرارداد امضا شد»."""
    return _COMMAND_PREFIX.sub("", (text or "").strip(), count=1).strip()


_LEAD_PREFIX = re.compile(r"^(?:به|برای|با|رو|برایِ)\s+")
_TRAILING_VERB = re.compile(r"\s+(?:کن|بزن|بذار|کنید|نمایید)$")


def _tag_from_text(text: str) -> str:
    """«برچسب بزن به «علی رضایی» امضا» → «امضا».

    The quoted span is the lead's name, so it must not become the tag.
    """
    body = re.sub(r"[«\"][^»\"]*[»\"]", " ", _strip_command(text))
    body = _LEAD_PREFIX.sub("", body.strip()).strip()
    return _TRAILING_VERB.sub("", body).strip()[:40]


_HANDLERS: dict[str, Callable[[Session, str, Args], str]] = {
    "brief": lambda db, org_id, a: format_brief_report(build_morning_brief(db, org_id)),
    "remind": _remind,
    "find_lead": _find_lead,
    "lead_detail": _lead_detail,
    "open_tasks": _open_tasks,
    "team_members": _team_members,
    "search_kb": _search_kb,
    "create_task": _create_task,
    "create_lead": _create_lead,
    "assign_lead": _assign,
    "set_stage": _set_stage,
    "pause_bot": lambda db, org_id, a: _bot(db, org_id, a, paused=True),
    "resume_bot": lambda db, org_id, a: _bot(db, org_id, a, paused=False),
    "add_note": _add_note,
    "add_tag": _add_tag,
    "complete_task": _complete_task,
    "draft_followup": _draft,
}


def _handle(db: Session, org_id: str, tool: Tool, args: Args) -> str:
    handler = _HANDLERS.get(tool.name)
    if handler:
        return handler(db, org_id, args)
    if tool.intent:
        return _analytics(db, org_id, args, tool.intent)
    return f"- ابزار `{tool.name}` هنوز به این رجیستری وصل نشده."


# ── entry point ──────────────────────────────────────────────────────────────


def run(
    db: Session,
    *,
    org_id: str,
    message: str,
    user_id: str | None = None,
    allow_llm: bool = True,
    now: datetime | None = None,
) -> str:
    """Plan then execute org-scoped tools for one chat turn. '' when nothing applies."""
    from app.services.pashmak_agent import TenantIsolationError

    oid = (org_id or "").strip()
    if not oid:
        # Checked here rather than in each handler: a missing scope must fail loudly,
        # not quietly return another tenant's rows through an unfiltered query.
        raise TenantIsolationError("org_id لازم است — بدون سازمان اقدامی مجاز نیست")
    calls = plan(db, oid, message, user_id=user_id, allow_llm=allow_llm)
    if not calls:
        return ""
    blocks = [
        "### نتیجه اقدام ایجنت",
        f"سازمان فعال: `{oid}` — داده کسب‌وکار دیگر استفاده نشد.",
    ]
    for tool, raw in calls:
        args = build_args(db, oid, tool, message, user_id, raw, now=now)
        try:
            blocks.append(_handle(db, oid, tool, args))
            # Per tool, not per turn: the primitives only flush, so without this a write
            # reported as done would vanish if the surrounding request never committed.
            db.commit()
        except Exception:  # noqa: BLE001 - one broken tool must not lose the whole turn
            logger.exception("agent tool %s failed org=%s", tool.name, oid)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            blocks.append(f"- ابزار `{tool.name}` اجرا نشد.")
    if len(blocks) == 2:
        return ""
    return "\n".join(blocks)


def detected_action_names(message: str) -> list[str]:
    """Registry matches that are also legacy agent actions (kept for callers/tests)."""
    return [t.name for t in match_tools(message) if t.name in AGENT_ACTIONS][:2]
