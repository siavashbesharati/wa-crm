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

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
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

# How long a confirmation chip stays actionable. A turn older than this is treated as
# abandoned: the user changed their mind, so «انجام بده» must not write a day-old task.
PENDING_TTL = timedelta(minutes=15)

CONFIRM_WORDS = ("انجام بده", "انجامش بده", "ثبتش کن", "ثبت کن", "بسازش", "تأیید", "تایید", "بله انجام", "آره انجام")
DECLINE_WORDS = ("لغو", "کنسل", "بیخیال", "بی‌خیال", "نمی‌خوام", "انجام نده", "ثبت نکن")

# Readings of an imperative, detected with phrases rather than a model so the answer is
# the same offline as online. When both fire the user must be asked, never guessed for.
_TASK_READ = ("ثبت", "وظیفه", "تسک", "کار رو", "وارد کارها", "لیست کار", "یادآوری", "یادم بیار",
              "ددلاین", "موعد", "ساعت", "امروز", "فردا", "پس‌فردا", "بازدید", "تماس بگیر", "قرار")
_MSG_READ = ("پیام بنویس", "پیام بده", "متن بنویس", "متن پیام", "جوابش", "پاسخ", "بفرست",
             "رد و بدل", "استیکر", "پیش‌نویس", "پیش نویس", "چی بگم", "چه بگم")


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
    # Set when the user tapped a confirmation chip. The write handlers gate on it instead
    # of re-reading the (now absent) imperative from the chat text.
    confirmed: bool = False
    # Names the user/model actually said, kept so a failed lookup can be reported back
    # instead of silently writing a task for the wrong lead.
    lead_query: str = ""
    member_query: str = ""
    lead_candidates: list[str] = field(default_factory=list)
    member_candidates: list[str] = field(default_factory=list)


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
        ("وظیفه بساز", "تسک بساز", "ایجاد وظیفه", "ثبت وظیفه", "پیگیری بذار", "task بساز",
         "وظیفه", "تسک", "وارد کارها", "لیست کار", "به کارها", "ثبتش کن", "ثبت بشه",
         "ثبت کن", "بازدید بذار", "قرار بذار", "بذار برای"),
        write=True,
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
    phone = str(raw.get("phone") or "") or extract_phone(message)
    if named:
        hits = find_org_leads_by_name(db, org_id, named, limit=3)
        if hits:
            return hits[0]
        if not phone:
            # A name the user actually said beats "the lead we talked about last". Filing a
            # follow-up under a stranger is worse than asking whether the lead exists.
            return None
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
    args.lead_query = str(raw.get("lead") or "").strip()
    if tool.name in ("create_task", "remind") and not args.lead_query:
        args.lead_query = _lead_name_from_text(text)
    if tool.needs_lead or tool.name in ("find_lead", "lead_detail", "remind", "create_lead", "create_task"):
        args.lead = resolve_lead(db, org_id, text, {**raw, "lead": args.lead_query})
        if args.lead is None and args.lead_query:
            args.lead_candidates = _near_leads(db, org_id, args.lead_query)
    when = str(raw.get("when") or "").strip()
    if tool.name in ("remind", "create_task") or when:
        args.due = resolve_datetime_fa(when or text, now=now)
    if tool.write and tool.name != "create_lead":
        # «به سارا» is an assignee only for assign_lead; in a remind it names the contact
        member_raw = str(raw.get("member") or "").strip() or (
            _after_to(text) if tool.name == "assign_lead" else _after_brai(text)
        )
        args.member_query = member_raw
        args.member = resolve_org_member(db, org_id, member_raw) if member_raw else None
        if args.member is None and member_raw:
            args.member_candidates = [
                u.display_name or u.email or "" for u in _near_members(db, org_id, member_raw)
            ]
    if tool.name == "create_task" and not str(raw.get("name") or "").strip():
        args.name = _task_title(text, args) or args.name
    return args


def _task_title(text: str, args: Args) -> str:
    t = _text(text)
    for word in ("بازدید", "تماس", "جلسه", "قرارداد", "معاوضه", "پیگیری", "قیمت", "سند"):
        if word in t:
            who = args.lead_query or (args.lead.name if args.lead else "")
            return f"{word} {who}".strip()[:200]
    return 


_ASSIGN_SPLIT = re.compile(r"\s+(?:به|بیاد|واسه)\s+")


def _after_to(text: str) -> str:
    """«علی را واگذار کن به سارا» → «سارا»."""
    parts = _ASSIGN_SPLIT.split((text or "").strip(), maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


_BRAI_SPLIT = re.compile(r"\s+برای\s+")

# Words that end a dictated name. Persian has no case or boundary to lean on, so a person's
# name is cut where the sentence stops being about the person.
_STOP_TAIL = {
    "ثبت", "بشه", "بشه.", "بشو", "کن", "کنه", "انجام", "بذار", "بفرست", "برو", "لازم", "باید",
    "باشه", "و", "که", "با", "را", "از", "تو", "در", "ساعت", "امروز", "فردا", "پس", "ظهر",
    "عصر", "شب", "صبح", "بعدازظهر", "بعد", "کند", "کنم", "بره", "هست", "نیست", "داره", "دارم",
}
_STOP_HEAD = _STOP_TAIL | {
    "بازدید", "تماس", "جلسه", "قرارداد", "پیگیری", "وظیفه", "تسک", "کار", "یادآوری", "قرار",
    "آقای", "خانم", "آقا", "جناب", "ایشان", "مشتری", "موکل", "ادم", "شخص", "خودم", "خودت",
    "امشب", "نیمه", "ياد", "یاد", "حتما", "حتما", "لطفا", "لطفاً", "دقیقا", "مرسی", "لطفا",
}


def _phrase(tokens: list[str], stops: set[str], limit: int = 3, *, mode: str = "break") -> str:
    """break: the name is the first words of the span. skip: fillers are stepped over."""
    keep: list[str] = []
    for tok in tokens:
        n = normalize(tok)
        if len(keep) >= limit:
            break
        if not n or n.isdigit():
            if mode != "break":
                continue
            break
        if n.strip(".,،") in stops:
            if mode == "break":
                break
            continue
        keep.append(tok)
    return " ".join(keep).strip()[:80]


def _after_brai(text: str) -> str:
    """«… بازدید حسن نیرو ساعت ۲ برای علی محمدی باید ثبت بشه» → «علی محمدی»."""
    parts = _BRAI_SPLIT.split((text or "").strip(), maxsplit=1)
    if len(parts) < 2:
        return ""
    return _phrase(parts[1].split(), _STOP_TAIL, mode="break")


def _lead_name_from_text(text: str) -> str:
    """The person named before «برای …», e.g. «بازدید آقای حسن نیرو» → «حسن نیرو».

    Honorifics that our own leads carry (دکتر، مهندس) survive; the ones that only mean
    «Mr./Ms.» do not. No name before «برای» means no guess — the caller then falls back to
    the conversation's lead, which is what the old dispatcher did.
    """
    head = _BRAI_SPLIT.split((text or "").strip(), maxsplit=1)[0]
    if not head.strip():
        return ""
    return _phrase(head.split(), _STOP_HEAD, mode="skip")


def _near_leads(db: Session, org_id: str, query: str) -> list[str]:
    """Lead names that share a word with the name the user said, for «منظورت این بود?»."""
    out: list[str] = []
    for token in [t for t in normalize(query).split() if len(t) >= 3]:
        for lead in find_org_leads_by_name(db, org_id, token, limit=2):
            if lead.name and lead.name not in out:
                out.append(lead.name)
    return out[:3]


def _near_members(db: Session, org_id: str, query: str) -> list[User]:
    oid = (org_id or "").strip()
    ids = [m.user_id for m in db.query(Membership).filter(Membership.org_id == oid).all()]
    if not ids:
        return []
    needle = normalize(query)
    words = [w for w in needle.split() if len(w) >= 3]
    hits = [
        u
        for u in db.query(User).filter(User.id.in_(ids)).all()
        if needle and (needle in normalize(u.display_name or "") or any(w in normalize(u.display_name or "") for w in words))
    ]
    return hits[:3]


# ── planning ─────────────────────────────────────────────────────────────────


_WORK_WORDS = ("بازدید", "تماس", "جلسه", "قرارداد", "دنبال", "پیگیری", "تحویل", "قرار", "بگو", "برو", "قرار")


def _schedule_shaped(text: str) -> bool:
    """«فردا ساعت ۲ بازدید حسن نیرو برای علی محمدی» names a time and a person, so it is a
    task even when no verb we mapped appears. Proposing it is cheap: nothing is written
    until the user taps the chip, and a wrong guess costs one tap."""
    t = _text(text)
    if not any(w in t for w in _TIME_WORDS):
        return False
    if "message" in intent_reads(t):
        return False
    return bool(_after_brai(t)) or any(w in t for w in _WORK_WORDS)


def match_tools(message: str) -> list[Tool]:
    """Keyword pass: deterministic, offline, no tokens."""
    text = _text(message)
    if not text:
        return []
    hits = [t for t in TOOLS if any(_key_hit(k, text) for k in t.keywords)]
    if not any(t.write for t in hits) and _schedule_shaped(text):
        hits = [BY_NAME["create_task"], *hits]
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
            '{"calls":[{"tool":"create_lead","confidence":"high","name":"علی","phone":"0912…",'
            '"lead":"نام لید","member":"نام همکار","stage":"پیگیری","when":"فردا ساعت ۸",'
            '"note":"متن","tag":"برچسب"}]}\n'
            "confidence فقط وقتی high است که از نوع اقدام مطمئنی؛ اگر کاربر بین «ثبت در سیستم» "
            'و «نوشتن پیام» مردد مانده یا فعل اقدام را نگفته، low بده.\n'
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
        item = item if isinstance(item, dict) else {}
        name = str(item.get("tool") or "").strip()
        tool = BY_NAME.get(name)
        if tool:
            if str(item.get("confidence") or "").strip().lower() not in ("", "high"):
                item = {**item, "confidence": "low"}
            calls.append((tool, item))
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
    if not _authorized(args):
        return _pending("وظیفه", f"برای «{lead.name}» وظیفه «{title}» بسازم؟")
    res = create_followup_task(
        db,
        org_id=org_id,
        lead_id=lead.id,
        title=title,
        message=args.note or "ساخته‌شده توسط ایجنت",
        created_by_id=args.user_id,
        due_at=args.due,
        assignee_id=(args.member.id if args.member else args.user_id),
    )
    if not res.get("ok"):
        return f"- وظیفه: {res.get('error')}"
    when = f" · {jalali_stamp(args.due)}" if args.due else ""
    return f"- وظیفه: ثبت شد · {res.get('lead_name')} · {res.get('title')}{when}"


def _create_lead(db: Session, org_id: str, args: Args) -> str:
    if not args.name and not args.phone:
        return "- لید جدید: نام یا شماره لازم است."
    if not _authorized(args):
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
    if not _authorized(args):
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
    if not _authorized(args):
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
    if not _authorized(args):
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
    if not _authorized(args):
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
    if not _authorized(args):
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


# ── intent, entity gaps, confirmation ────────────────────────────────────────


def _authorized(args: Args) -> bool:
    """A write runs when a chip confirmed it, or when this very message ordered it."""
    return bool(args.confirmed) or wants_mutation(args.text)


def intent_reads(text: str) -> list[str]:
    """What the sentence could mean: a dashboard action, a chat message, both, or neither.

    Phrases, not a model — the answer has to be the same offline as online, and a wrong
    guess here costs more than one extra question costs.
    """
    t = _text(text or "")
    reads = []
    if any(w in t for w in _TASK_READ):
        reads.append("task")
    if any(w in t for w in _MSG_READ):
        reads.append("message")
    return reads


def _cand_line(names: list[str], kind: str) -> str:
    if not names:
        return ""
    return " نزدیک‌ترین " + kind + "ها: " + "، ".join(names) + "."


_TIME_WORDS = ("ساعت", "فردا", "امروز", "پس‌فردا", "پس فردا", "شنبه", "یکشنبه", "دوشنبه",
               "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "هفته", "ماه", "امشب", "عصر", "صبح")


_ACTION_LABEL = {
    "create_task": "ثبت وظیفه",
    "remind": "یادآوری",
    "create_lead": "ثبت لید",
    "assign_lead": "واگذاری لید",
    "set_stage": "تغییر مرحله",
    "pause_bot": "خاموش کردن ربات",
    "resume_bot": "روشن کردن ربات",
    "add_note": "یادداشت روی پرونده",
    "add_tag": "برچسب",
    "complete_task": "انجام‌شده زدن وظیفه",
}


def _summary(tool: Tool, args: Args) -> str:
    label = _ACTION_LABEL.get(tool.name, tool.name)
    if tool.name == "create_task" and args.lead:
        bits = [f"برای «{args.lead.name}»"]
        who = (args.member.display_name or args.member.email) if args.member else "خودت"
        bits.append(f"مسئول: {who}")
        bits.append(f"موعد: {jalali_stamp(args.due)}" if args.due else "بدون موعد")
        title = (args.name or f"پیگیری {args.lead.name}").strip()
        return f"{label} «{title}» · " + " · ".join(bits)
    if tool.name == "create_lead":
        return f"{label} «{args.name or args.phone}»"
    if tool.name == "assign_lead" and args.lead:
        return f"{label} «{args.lead.name}»" + (f" به {args.member.display_name}" if args.member else "")
    who = f" برای «{args.lead.name}»" if args.lead else ""
    return f"{label}{who}"


def write_plan(db: Session, org_id: str, tool: Tool, args: Args) -> dict:
    """What one write would do, phrased for a chip — or the question that must come first.

    Never touches a row. A named-but-unknown lead or teammate is returned as a question;
    the agent does not invent a record to make its own plan work.
    """
    label = _ACTION_LABEL.get(tool.name, tool.name)
    if tool.name == "create_lead":
        if not args.name and not args.phone:
            return {"ask": "لید جدید: نام یا شماره لازم است."}
    elif tool.needs_lead or tool.name == "create_task":
        if args.lead is None:
            if len(args.lead_query) >= 2:
                return {
                    "ask": f"لیدی به نام «{args.lead_query}» در این سازمان نیست."
                    + _cand_line(args.lead_candidates, "لید"),
                    "summary": f"{label} برای لید جدید «{args.lead_query}»",
                    "chip": f"✅ لید «{args.lead_query}» را بساز و {label}",
                    "pre": {"tool": "create_lead",
                            "args": {"name": args.lead_query, "phone": args.phone, "note": ""}},
                }
            return {"ask": f"{label}: برای کدام لید؟ نام لید را بنویس."
                    + _cand_line(args.lead_candidates, "لید")}
    if args.member_query and args.member is None and tool.name in ("create_task", "assign_lead", "remind"):
        return {
            "ask": f"«{args.member_query}» عضو تیم این سازمان نیست."
            + _cand_line(args.member_candidates, "عضو")
            + " از /team دعوتش کن، یا بگو «برای خودم».",
        }
    if tool.name == "create_task" and args.due is None and any(w in _text(args.text) for w in _TIME_WORDS):
        return {"ask": "زمان را نفهمیدم. بگو مثلاً «فردا ساعت ۱۴» تا وظیفه را با موعد ثبت کنم."}
    return {"summary": _summary(tool, args), "chip": f"✅ {label}", "pre": None}


def build_confirm_widget(pending: dict) -> dict:
    return {
        "kind": "chips",
        "title": "تأیید اقدام",
        "hint": pending.get("summary") or "",
        "options": [
            {"label": pending.get("chip") or "✅ انجام بده", "value": f"انجام بده {pending.get('token', '')}"},
            {"label": "❌ لغو", "value": "لغو"},
        ],
    }


def build_ambiguity_widget() -> dict:
    return {
        "kind": "chips",
        "title": "کدام‌شان را انجام بدهم؟",
        "hint": "هم ثبت وظیفه هم نوشتن پیام در جمله‌ات هست؛ با هم انجامشان می‌دهم.",
        "options": [
            {"label": "🗂 ثبت وظیفه در سیستم", "value": "ثبت وظیفه"},
            {"label": "✍️ فقط متن پیام را بنویس", "value": "پیام بنویس"},
            {"label": "هر دو", "value": "ثبت وظیفه و بعد متن پیام"},
        ],
    }


def _dump_args(args: Args) -> dict[str, Any]:
    """Only ids and plain text: a pending must survive a restart without holding a session."""
    return {
        "lead_id": args.lead.id if args.lead else "",
        "member_id": args.member.id if args.member else "",
        "name": args.name,
        "phone": args.phone,
        "stage": args.stage,
        "note": args.note,
        "tag": args.tag,
        "due_iso": args.due.isoformat() if args.due else "",
        "lead_query": args.lead_query,
        "member_query": args.member_query,
    }


def _load_args(db: Session, org_id: str, payload: dict, user_id: str | None, text: str) -> Args:
    """Rebuild Args from a stored payload, re-validating every id against this org."""
    from app.services.pashmak_agent import get_org_lead

    d = payload.get("args") if isinstance(payload.get("args"), dict) else payload
    args = Args(text=text, user_id=user_id, confirmed=True)
    args.name = str(d.get("name") or "")[:200]
    args.phone = str(d.get("phone") or "")[:32]
    args.stage = str(d.get("stage") or "")[:40]
    args.note = str(d.get("note") or "")[:500]
    args.tag = str(d.get("tag") or "")[:40]
    args.lead_query = str(d.get("lead_query") or "")[:120]
    args.member_query = str(d.get("member_query") or "")[:120]
    lead_id = str(d.get("lead_id") or "")
    if lead_id:
        args.lead = get_org_lead(db, org_id, lead_id)
    member_id = str(d.get("member_id") or "")
    if member_id and db.query(Membership).filter(
        Membership.org_id == org_id, Membership.user_id == member_id
    ).first():
        args.member = db.get(User, member_id)
    due = str(d.get("due_iso") or "")
    if due:
        try:
            args.due = datetime.fromisoformat(due)
        except ValueError:
            args.due = None
    return args


def is_confirmation(text: str, pending: dict | None = None) -> bool:
    body = _text(text)
    if pending and str(pending.get("token") or "") and str(pending.get("token")) in body.replace(" ", ""):
        return True
    return any(w in body for w in CONFIRM_WORDS)


def is_decline(text: str) -> bool:
    body = _text(text)
    return any(w in body for w in DECLINE_WORDS) or "لغو" in body


def pending_age(pending: dict, now: datetime) -> bool:
    """True when the confirmation window has closed."""
    try:
        created = datetime.fromisoformat(str(pending.get("created_at") or ""))
    except ValueError:
        return True
    return (now or datetime.utcnow()) - created > PENDING_TTL


def _dupe_task(db: Session, org_id: str, args: Args) -> Task | None:
    """Same AI task in the last 30 minutes — a double click or a second tab must not split a follow-up."""
    q = db.query(Task).filter(
        Task.org_id == org_id,
        Task.source == "ai",
        Task.title == (args.name or f"پیگیری {args.lead.name}").strip()[:200],
        Task.created_at >= datetime.utcnow() - timedelta(minutes=30),
    )
    if args.lead:
        q = q.filter(Task.lead_id == args.lead.id)
    return q.first()


def execute_pending(db: Session, org_id: str, pending: dict, user_id: str | None, *, text: str = "") -> str:
    """Run the action the user just confirmed. Ids were stored, so they are checked again here."""
    from app.services.pashmak_agent import TenantIsolationError, create_org_lead, get_org_lead

    oid = (org_id or "").strip()
    if not oid:
        raise TenantIsolationError("org_id لازم است — بدون سازمان اقدامی مجاز نیست")
    tool = BY_NAME.get(str(pending.get("tool") or ""))
    if not tool or not tool.write:
        return "- آن اقدام دیگر در دسترس نیست."
    # «انجام بده» is the tap; the sentence that dictated the action is what the handlers parse.
    body = str(pending.get("text") or text or "")
    args = _load_args(db, oid, pending, user_id, body)
    pre = pending.get("pre") if isinstance(pending.get("pre"), dict) else None
    if pre and args.lead is None:
        pre_name = str((pre.get("args") or {}).get("name") or "")[:200]
        pre_phone = str((pre.get("args") or {}).get("phone") or "")[:32]
        # create_org_lead dedupes on the phone alone, and a dictated name usually has none.
        same_name = find_org_leads_by_name(db, oid, pre_name, limit=1) if pre_name and not pre_phone else []
        if same_name:
            args.lead = same_name[0]
        else:
            made = create_org_lead(db, org_id=oid, name=pre_name, phone=pre_phone)
            if made.get("lead_id"):
                args.lead = get_org_lead(db, oid, made["lead_id"])
            elif made.get("error"):
                return f"- اقدام انجام نشد: {made['error']}"
    if (tool.needs_lead or tool.name == "create_task") and args.lead is None:
        return "- اقدام انجام نشد: لید موردنظر دیگر در این سازمان نیست."
    if tool.name == "create_task":
        dupe = _dupe_task(db, oid, args)
        if dupe:
            return f"- وظیفه: از قبل ثبت شده بود · {dupe.title}"
    try:
        line = _handle(db, oid, tool, args)
        db.commit()
    except Exception:  # noqa: BLE001 - a failed confirmation must not lose the turn
        logger.exception("agent confirm %s failed org=%s", tool.name, oid)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return f"- ابزار `{tool.name}` اجرا نشد."
    return line


# ── entry point ──────────────────────────────────────────────────────────────


def plan_turn(
    db: Session,
    *,
    org_id: str,
    message: str,
    user_id: str | None = None,
    allow_llm: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """One agent turn, structured: what ran, what is being asked, what awaits confirmation.

    Reads run immediately. Writes never do — they come back as ``pending`` plus chips, and
    only ``execute_pending`` on a later turn touches rows.
    """
    from app.services.pashmak_agent import TenantIsolationError

    oid = (org_id or "").strip()
    if not oid:
        # Checked here rather than in each handler: a missing scope must fail loudly,
        # not quietly return another tenant's rows through an unfiltered query.
        raise TenantIsolationError("org_id لازم است — بدون سازمان اقدامی مجاز نیست")
    out: dict[str, Any] = {"report": "", "widget": None, "pending": None, "ask": ""}
    calls = plan(db, oid, message, user_id=user_id, allow_llm=allow_llm)
    if not calls:
        return out
    blocks: list[str] = []
    for tool, raw in calls:
        args = build_args(db, oid, tool, message, user_id, raw, now=now)
        if not tool.write:
            try:
                blocks.append(_handle(db, oid, tool, args))
            except Exception:  # noqa: BLE001 - one broken tool must not lose the whole turn
                logger.exception("agent tool %s failed org=%s", tool.name, oid)
                try:
                    db.rollback()
                except Exception:  # noqa: BLE001
                    pass
                blocks.append(f"- ابزار `{tool.name}` اجرا نشد.")
            continue
        if out["pending"] is not None:
            blocks.append(f"- {_ACTION_LABEL.get(tool.name, tool.name)}: بعد از تأیید اقدام قبلی.")
            continue
        if str(raw.get("confidence") or "").lower() == "low" and not match_tools(message):
            out["ask"] = (
                "مطمئن نیستم دقیقاً چه اقدامی مد نظرت است — "
                + _ACTION_LABEL.get(tool.name, tool.name)
                + "؟ اسم لید یا عضو تیم را کامل بنویس تا انجامش بدهم."
            )
            continue
        if _ACTION_LABEL.get(tool.name) and len(intent_reads(message)) == 2:
            out["widget"] = build_ambiguity_widget()
            out["ask"] = "معلوم نیست منظورت ثبت یک اقدام در سیستم است یا نوشتن متن پیام. کدام را انجام بدهم؟"
            break
        proposal = write_plan(db, oid, tool, args)
        if proposal.get("ask") and not proposal.get("pre"):
            out["ask"] = (out["ask"] + "\n" if out["ask"] else "") + proposal["ask"]
            continue
        created = now or datetime.utcnow()
        token = hashlib.sha1(
            f"{tool.name}|{proposal['summary']}|{created.isoformat()}".encode()
        ).hexdigest()[:10]
        out["pending"] = {
            "token": token,
            "tool": tool.name,
            "summary": proposal["summary"],
            "chip": proposal["chip"],
            "pre": proposal.get("pre"),
            "status": "pending",
            "created_at": created.isoformat(),
            "text": (args.text or "")[:1200],
            "args": _dump_args(args),
        }
        out["widget"] = build_confirm_widget(out["pending"])
        blocks.append(f"- پیشنهاد: {proposal['summary']}" + (" (اول لیدش را می‌سازم)" if proposal.get("pre") else ""))
    if out["ask"]:
        blocks.append("- سؤال: " + out["ask"])
    if len(blocks):
        out["report"] = "\n".join(
            ["### نتیجه اقدام ایجنت", f"سازمان فعال: `{oid}` — داده کسب‌وکار دیگر استفاده نشد.", *blocks]
        )
    return out


def run(
    db: Session,
    *,
    org_id: str,
    message: str,
    user_id: str | None = None,
    allow_llm: bool = True,
    now: datetime | None = None,
) -> str:
    """The report for one chat turn. '' when nothing applies. Writes need a confirmation."""
    return plan_turn(
        db, org_id=org_id, message=message, user_id=user_id, allow_llm=allow_llm, now=now
    )["report"]


def detected_action_names(message: str) -> list[str]:
    """Registry matches that are also legacy agent actions (kept for callers/tests)."""
    return [t.name for t in match_tools(message) if t.name in AGENT_ACTIONS][:2]
