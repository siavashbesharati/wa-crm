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
_NAME_PATTERNS = (
    re.compile(r"(?:نام\s*مه|نامم|اسمم|اسم\s*مه)\s*[:\-]?\s*(.+)", re.I),
    re.compile(r"من\s+(.+?)\s+هستم", re.I),
    re.compile(r"(?:نام|اسم)\s*[:\-]\s*(.+)", re.I),
)


def looks_like_person_name(text: str) -> bool:
    t = (text or "").strip()
    if len(t) < 2 or len(t) > 80:
        return False
    if try_normalize_ir_mobile(t):
        return False
    if _UUID_RE.match(t):
        return False
    if re.search(r"https?://|www\.", t, re.I):
        return False
    if re.search(r"\d{5,}", t):
        return False
    if not re.search(r"[\u0600-\u06FFA-Za-z]", t):
        return False
    if len(t) > 55 and not re.search(r"\s", t):
        return False
    return True


def _clean_name_candidate(cand: str) -> str:
    out = (cand or "").strip()
    for phone in extract_phones_from_text(out):
        out = out.replace(phone, "")
    out = re.sub(r"[\d۰-۹٠-٩]+", "", out).strip(" .،؛:-")
    out = re.sub(r"\s+هستم\s*$", "", out, flags=re.I).strip()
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


def extract_contact_name_from_text(text: str) -> str | None:
    raw = (text or "").strip()
    if not raw:
        return None
    for pat in _NAME_PATTERNS:
        m = pat.search(raw)
        if not m:
            continue
        cand = _clean_name_candidate(m.group(1).split("\n")[0])
        if looks_like_person_name(cand):
            return cand[:80]
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) == 1 and not extract_phones_from_text(lines[0]) and looks_like_person_name(lines[0]):
        return lines[0][:80]
    return None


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
) -> dict[str, str]:
    """Mutate lead in place; return keys actually applied."""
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
    if slug == "divar":
        if force_name_on_divar or divar_lead_name_should_be_replaced(lead) or name != current:
            if name != current:
                lead.name = name
                parts = name.split(maxsplit=1)
                lead.first_name = parts[0][:80]
                lead.last_name = (parts[1][:80] if len(parts) > 1 else "")
                applied["name"] = name
    elif not current or (looks_like_person_name(name) and not looks_like_person_name(current)):
        lead.name = name
        applied["name"] = name

    if applied:
        lead.updated_at = datetime.utcnow()
    return applied


def maybe_capture_lead_contact_from_inbound(lead: Lead, text: str) -> dict[str, str]:
    """Run on each inbound message — fast regex path before LLM enrich."""
    phones = extract_phones_from_text(text)
    name = extract_contact_name_from_text(text)
    return apply_contact_fields_to_lead(
        lead,
        contact_name=name,
        contact_phone=phones[0] if phones else None,
        force_name_on_divar=bool(name),
    )