"""Human-facing channel names and AI reply context — one map for new connectors."""

from __future__ import annotations

import re

from app.models import ChannelType, Lead

# Persian product names; add one line when a new ChannelType ships.
CHANNEL_LABELS_FA: dict[str, str] = {
    "whatsapp": "واتساپ",
    "divar": "دیوار",
    "bale": "بله",
    "instagram": "اینستاگرام",
    "telegram": "تلگرام",
    "sms": "پیامک",
    "phone": "تماس تلفنی",
    "manual": "ثبت دستی",
    "referral": "معرفی",
}

# Optional platform hints per channel (not the business script — facts only).
CHANNEL_AI_HINTS: dict[str, list[str]] = {
    "divar": [
        "دیوار معمولاً شماره موبایل طرف مقابل را در CRM نمی‌دهد؛ شناسه گفتگو جدا از شماره است.",
        "نام لید ممکن است عنوان آگهی باشد، نه نام حقیقی مشتری.",
        "اگر مشتری نام یا موبایل فرستاد، سیستم خودکار پرونده لید را به‌روز می‌کند؛ فقط تأیید کن و تکرار نکن.",
    ],
    "bale": [
        "در بله ممکن است شماره در CRM خالی باشد و فقط شناسه بله ثبت شده باشد.",
    ],
}

_SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def normalize_channel_slug(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    # connector_type values like divar_api → divar
    if raw.endswith("_api"):
        raw = raw[: -len("_api")]
    if raw in ("baileys", "wa"):
        return "whatsapp"
    return raw


def channel_label_fa(slug: str | None) -> str:
    """Display name for prompts and errors; unknown slugs still get a readable label."""
    key = normalize_channel_slug(slug)
    if not key:
        return "کانال نامشخص"
    if key in CHANNEL_LABELS_FA:
        return CHANNEL_LABELS_FA[key]
    for member in ChannelType:
        if member.value == key:
            return CHANNEL_LABELS_FA.get(key, member.value)
    if _SLUG_RE.match(key):
        return key.replace("_", " ")
    return key


def resolve_lead_channel_slug(lead: Lead | None) -> str:
    if not lead:
        return ""
    ch = normalize_channel_slug(lead.source_channel)
    if ch:
        return ch
    ext = (lead.external_chat_id or "").strip().lower()
    if ext.startswith("bale:"):
        return "bale"
    if ext.endswith("@s.whatsapp.net") or ext.endswith("@g.us") or ext.endswith("@lid"):
        return "whatsapp"
    return ""


def _missing_contact_phone_hint(lead: Lead | None, slug: str) -> str | None:
    if not lead or not slug:
        return None
    from app.services.phone import try_normalize_ir_mobile

    if try_normalize_ir_mobile(lead.phone or ""):
        return None
    # WhatsApp often has PN later; still ok to skip if you prefer — keep generic for chat apps
    if slug == "whatsapp" and (lead.wa_lid or lead.external_chat_id):
        return None
    return (
        "شماره موبایل معتبر ایرانی در پرونده لید نیست؛ "
        "اگر کسب‌وکار برای پیگیری به شماره نیاز دارد، مؤدبانه از خود مشتری بپرس."
    )


def format_channel_awareness_for_prompt(lead: Lead | None) -> str:
    """
    Platform awareness block injected into the AI system stack before org role/knowledge.
    New channels: set source_channel on ingest + optional CHANNEL_LABELS_FA / CHANNEL_AI_HINTS.
    """
    slug = resolve_lead_channel_slug(lead)
    if not slug:
        return ""
    label = channel_label_fa(slug)
    lines = [
        "## بستر گفتگو",
        (
            f"مخاطبی که الان به او پاسخ می‌دهی در {label} با تو گفتگو می‌کند "
            f"(کانال: {slug}). پاسخ باید مناسب همین بستر باشد؛ "
            "ادعای داشتن اطلاعاتی که در CRM نیست ممنوع است."
        ),
    ]
    for hint in CHANNEL_AI_HINTS.get(slug, ()):
        lines.append(f"- {hint}")
    extra = _missing_contact_phone_hint(lead, slug)
    if extra:
        lines.append(f"- {extra}")
    return "\n".join(lines)