"""Extract contact name / Iranian mobile from inbound chat and update the lead."""

from __future__ import annotations

import re
from datetime import datetime

from app.models import Lead
from app.services.channel_labels import resolve_lead_channel_slug
from app.services.phone import try_normalize_ir_mobile

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.I,
)
_PHONE_CHUNK = re.compile(r"[\d۰-۹٠-٩][\d۰-۹٠-٩\s\-.]{8,22}[\d۰-۹٠-٩]")
# A courtesy or a question is never somebody's name; without this the regex path is glad to
# rename a lead to «ممنونم».
_NOT_A_NAME = frozenset(
    # courtesies and acknowledgements
    "سلام درود بخیر صبح شب ممنون ممنونم مرسی تشکر متشکرم بله نه آره چشم حتما باشه حله اوکی خوب "
    "خوبه لطفا لطفاً متشکرم قربون فدات ok hi hello yes no thanks price "
    # questions, and the talk about names that comes with them
    "چی چیه چیست چیسه چه کدوم کدام کِی کی کجا کیه چرا چطور چنده چند چندتا چن چندین آیا "
    "اسمان نامگذاری "
    # the shape of a booking conversation, not a person
    "قیمت هزینه وقت نوبت نوبته تلفن شماره آدرس اسم نام پیام پیامک تماس واری کارت فاکتور تخفیف "
    "تضمین جنس خانم آقا آگهی "
    # pronouns, postpositions, conjunctions — none of them ever a name on its own
    "من تو شما خودمون خودتون این اون آن و با به از که را در برای هم فقط خیلی دیگه دیگر یه "
    # verbs
    "هست هستم هستیم هستید بود بودم شد میشه میشود میشن میام میای میرم میری میتونم "
    "میشم دارم داری دارد دارید داشتم بفرما بفرمایید بده بگیر کمک کن"
    # days and times
    "الان حالا امروز فردا فردا هفته ساعت روز".split()
)
# «اسمت چیه» mentions a name, it is not one. Only the bare word and its possessive endings — a real
# name like «اسماعیل» must survive this.
_NAME_TALK_RE = re.compile(r"^(?:اسم|نام)(?:م|ت|ش|مون|تون|شون|ی|تان|شان)?$", re.I)
_HANDLE_RE = re.compile(r"\.(?:ir|com|net|org|info|shop|site|store|online)\b", re.I)
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")
_BRAND_WORDS = (
    "شرکت",
    "گروه",
    "فروشگاه",
    "کلینیک",
    "درمانگاه",
    "آژانس",
    "نمایندگی",
    "دفتر",
    "ساپورت",
    "پشتیبانی",
)

_NAME_PATTERNS = (
    re.compile(r"(?:نام\s*مه|نامم|اسمم|اسم\s*مه)\s*[:\-]?\s*(.+)", re.I),
    re.compile(r"من\s+(.+?)\s+هستم", re.I),
    re.compile(r"(?:نام|اسم)(?:\s+(?:من|بنده))?\s*(?:به\s+)?(.+?)\s+(?:هستم|هست)\s*$", re.I),
    re.compile(r"(?:نام|اسم)\s*[:\-]\s*(.+)", re.I),
)


def looks_like_person_name(text: str) -> bool:
    t = (text or "").strip()
    if len(t) < 2 or len(t) > 80:
        return False
    if t.startswith("[") and t.endswith("]"):  # [photo], [تصویر], [این پیام حذف شد]
        return False
    if try_normalize_ir_mobile(t):
        return False
    if _UUID_RE.match(t):
        return False
    if re.search(r"https?://|www\.", t, re.I):
        return False
    if t.endswith((".", "!", "!", "۔")):  # a sentence, not a name
        return False
    if re.search(r"\d{5,}", t):
        return False
    if not re.search(r"[\u0600-\u06FFA-Za-z]", t):
        return False
    if len(t) > 55 and not re.search(r"\s", t):
        return False
    return True


def looks_like_business_handle(text: str) -> bool:
    """A chat profile is very often the shop's name rather than a person's.

    «IRANEXPEDIA.IR» passes looks_like_person_name — nothing about it is un-name-like — so on its own
    that test never lets a patient's stated name onto the lead.
    """
    raw = (text or "").strip()
    if not raw:
        return False
    if _HANDLE_RE.search(raw):
        return True
    low = raw.lower()
    if any(word in low for word in _BRAND_WORDS):
        return True
    return (
        not re.search(r"[\u0600-\u06FF]", raw)
        and len(raw.split()) == 1
        and bool(re.search(r"[A-Z].*[A-Z]", raw) or "_" in raw)
    )


def looks_like_stated_name(text: str, *, allow_single: bool = False) -> bool:
    """The shape of an answer to «اسم شما چیست»: bare words, no courtesy, no question.

    looks_like_person_name only rules out phone numbers, urls and digit runs, so it lets «ممنونم»
    through. One word on its own is not evidence of a name either — «گرونه», «عالی», «الو» are one word
    too — so it counts only when something vouched for it: the customer wrote «اسم من … هست», or the
    model that has read the conversation picked it out.
    """
    raw = (text or "").strip()
    words = raw.split()
    if not (1 if allow_single else 2) <= len(words) <= 4 or "?" in raw or "؟" in raw:
        return False
    if _EMOJI_RE.search(raw):
        return False
    if any(ch in raw for ch in "./@"):  # a caption, a url, a file name
        return False
    for w in words:
        token = w.strip(".,!?،!:")
        if token in _NOT_A_NAME or _NAME_TALK_RE.match(token):
            return False
    return True


def extends_current_name(current: str, name: str) -> bool:
    """True when the stated name is the same name said more fully, «سیاوش» then «سیاوش بشارتی».

    A name the customer put on their own profile is theirs to keep — but the fuller spelling of it is
    strictly more useful to the CRM, and it is the one case where renaming them is not a guess.
    """
    a = (current or "").split()
    b = (name or "").split()
    if not a or len(b) <= len(a) or not looks_like_stated_name(name):
        return False
    have = {w.casefold().strip(".,!?،!:") for w in b}
    return all(w.casefold().strip(".,!?،!:") in have for w in a)


def _clean_name_candidate(cand: str) -> str:
    out = (cand or "").strip()
    for phone in extract_phones_from_text(out):
        out = out.replace(phone, "")
    out = re.sub(r"[\d۰-۹٠-٩]+", "", out).strip(" .،؛:-")
    # «اسمم سیاوش هست» names a person, «هست» does not.
    out = re.sub(r"\s+(?:هستم|هست|هستیم|می‌?باشم)\s*$", "", out, flags=re.I).strip()
    return out.strip()


def extract_phones_from_text(text: str) -> list[str]:
    """All distinct Iranian mobiles found in the message (normalized 09…)."""
    found: list[str] = []
    raw = (text or "").strip()
    if not raw:
        return found
    ir = try_normalize_ir_mobile(raw)
    if ir:
        found.append(ir)
    for m in _PHONE_CHUNK.finditer(raw):
        ir = try_normalize_ir_mobile(m.group(0))
        if ir and ir not in found:
            found.append(ir)
    return found


def _extract_contact_name(text: str) -> tuple[str | None, bool]:
    """(candidate, explicit) — explicit when the message introduced the name itself.

    The single-line rule is a guess: any one-line message passes it. A pattern hit is not — the
    customer wrote «اسم من … هست», «نامم …», «اسم: …».
    """
    raw = (text or "").strip()
    if not raw:
        return None, False
    for pat in _NAME_PATTERNS:
        m = pat.search(raw)
        if not m:
            continue
        cand = _clean_name_candidate(m.group(1).split("\n")[0])
        if looks_like_person_name(cand):
            return cand[:80], True
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) == 1 and not extract_phones_from_text(lines[0]) and looks_like_person_name(lines[0]):
        return lines[0][:80], False
    return None, False


def extract_contact_name_from_text(text: str) -> str | None:
    return _extract_contact_name(text)[0]


def divar_lead_name_should_be_replaced(lead: Lead) -> bool:
    """Divar thread titles are often ad headlines, not the buyer's name."""
    slug = resolve_lead_channel_slug(lead)
    if slug != "divar":
        return False
    name = (lead.name or "").strip()
    if not name:
        return True
    if len(name) > 50:
        return True
    if not looks_like_person_name(name):
        return True
    if try_normalize_ir_mobile(lead.phone or "") and len(name.split()) <= 4:
        return False
    # Short plausible name with no phone yet — still allow explicit correction
    if not try_normalize_ir_mobile(lead.phone or ""):
        return True
    return False


def apply_contact_fields_to_lead(
    lead: Lead,
    *,
    contact_name: str | None = None,
    contact_phone: str | None = None,
    force_name_on_divar: bool = False,
    stated_explicitly: bool = False,
) -> dict[str, str]:
    """Mutate lead in place; return keys actually applied.

    `stated_explicitly` says the name was introduced in the message, or drawn out of the conversation
    by the enrichment model, rather than guessed from a lone line of chat.
    """
    applied: dict[str, str] = {}
    phone = try_normalize_ir_mobile((contact_phone or "").strip()) if contact_phone else None
    if not phone and contact_phone:
        phone = try_normalize_ir_mobile(str(contact_phone))
    if phone and (lead.phone or "").strip() != phone:
        lead.phone = phone
        applied["phone"] = phone

    name = (contact_name or "").strip()[:200]
    if not name or not looks_like_person_name(name):
        return applied

    slug = resolve_lead_channel_slug(lead)
    current = (lead.name or "").strip()
    vouched = bool(stated_explicitly or force_name_on_divar)
    if slug == "divar":
        # A Divar thread title is the ad's headline, so the buyer's name takes its place: on a name
        # statement, or on two bare words when the title is plainly not a person's name.
        replace = bool(
            (vouched or divar_lead_name_should_be_replaced(lead))
            and looks_like_stated_name(name, allow_single=vouched)
        )
    elif not current:
        # Nothing to protect, but a courtesy is still not a name — a lead named «ممنونم» is worse
        # than a lead with no name, and the panel has the number and the chat title to show instead.
        replace = looks_like_stated_name(name, allow_single=True)
    else:
        # On WhatsApp or Bale the current name is the one the customer chose for their own profile, so
        # it takes a name statement, or the enrichment model's word for it, to move — with one
        # exception: a name this module wrote itself is ours to correct, not theirs to keep. A line
        # that only looks like a name («هر ماه», «سریال های خارجی») renames nothing.
        wrote = (getattr(lead, "ai_meta", None) or {}).get("captured_name") if isinstance(
            getattr(lead, "ai_meta", None), dict
        ) else ""
        ours = bool((wrote or "").strip()) and current.casefold() == str(wrote).strip().casefold()
        stale = looks_like_business_handle(current) or not looks_like_person_name(current)
        replace = bool(
            (ours and vouched and looks_like_stated_name(name, allow_single=True))
            or (stale and not ours and vouched and looks_like_stated_name(name, allow_single=True))
            or extends_current_name(current, name)
        )
    if replace and name != current:
        lead.name = name[:200]
        parts = name.split(maxsplit=1)
        lead.first_name = parts[0][:80]
        lead.last_name = parts[1][:80] if len(parts) > 1 else ""
        applied["name"] = name
        # JSON needs the object replaced, not edited, and the key is what tells a name we captured
        # from the profile name that must be left alone.
        meta = dict(lead.ai_meta) if isinstance(lead.ai_meta, dict) else {}
        if meta.get("captured_name") != name:
            meta["captured_name"] = name
            lead.ai_meta = meta

    if applied:
        lead.updated_at = datetime.utcnow()
    return applied


def maybe_capture_lead_contact_from_inbound(lead: Lead, text: str) -> dict[str, str]:
    """Run on each inbound message — fast regex path before LLM enrich."""
    phones = extract_phones_from_text(text)
    name, explicit = _extract_contact_name(text)
    return apply_contact_fields_to_lead(
        lead,
        contact_name=name,
        contact_phone=phones[0] if phones else None,
        force_name_on_divar=explicit,
        stated_explicitly=explicit,
    )