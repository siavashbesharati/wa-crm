"""Resolve WhatsApp JIDs for Baileys outbound sends."""

from __future__ import annotations

import re

from app.models import Lead, LeadAccountLink
from app.services.lead_identity import is_divar_peer_id

_PHONE_RE = re.compile(r"^\+?\d{8,15}$")


def _looks_like_phone(value: str | None) -> bool:
    t = re.sub(r"[\s\-()]", "", str(value or ""))
    return bool(_PHONE_RE.match(t))


def _is_wa_jid(value: str | None) -> bool:
    s = str(value or "")
    return (
        "@g.us" in s
        or "@c.us" in s
        or "@s.whatsapp.net" in s
        or "@lid" in s
    )


def normalize_to_jid(value: str | None) -> str:
    """Convert phone / JID / group id into a Baileys-sendable JID."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if raw.startswith("bale:") or raw.startswith("divar:"):
        return raw
    if _is_wa_jid(raw):
        # Legacy @c.us → @s.whatsapp.net
        if raw.endswith("@c.us"):
            return raw[: -len("@c.us")] + "@s.whatsapp.net"
        return raw
    digits = re.sub(r"[\s\-()+]", "", raw)
    if _looks_like_phone(digits):
        return f"{digits.lstrip('+')}@s.whatsapp.net"
    return ""


def _looks_like_display_name(value: str) -> bool:
    t = (value or "").strip()
    if not t:
        return True
    if " " in t or t.startswith("~") or "کاربر" in t:
        return True
    return False


def _outbound_channel(
    lead: Lead | None,
    link: LeadAccountLink | None,
    account_channel: str | None = None,
) -> str:
    """Pick routing channel from the account in use, not stale lead.source_channel."""
    ch = (account_channel or "").strip().lower()
    if ch:
        return ch
    ext = (link.external_chat_id if link else "") or ""
    if ext.startswith("bale:"):
        return "bale"
    if is_divar_peer_id(ext):
        return "divar"
    if ext and normalize_to_jid(ext):
        return "whatsapp"
    if lead:
        sch = (getattr(lead, "source_channel", None) or "").strip().lower()
        if sch:
            return sch
        ext2 = (getattr(lead, "external_chat_id", None) or "").strip()
        if ext2.startswith("bale:"):
            return "bale"
        if is_divar_peer_id(ext2):
            return "divar"
    return "whatsapp"


def resolve_target_jid(
    lead: Lead | None,
    link: LeadAccountLink | None = None,
    *,
    account_channel: str | None = None,
) -> str:
    """Prefer stable chat ids; never return a display name as JID.

    Also returns Divar conversation ids and Bale peer keys (`bale:user:…` / `bale:group:…`).
    """
    from app.services.bale_identity import heal_bale_lead, reconstruct_bale_key

    channel = _outbound_channel(lead, link, account_channel)

    if channel == "bale":
        if lead is not None:
            heal_bale_lead(lead)
        chat_type = (getattr(lead, "chat_type", None) or "pv") if lead else "pv"
        for c in (
            (link.external_chat_id if link else None),
            getattr(lead, "external_chat_id", None) if lead else None,
            getattr(lead, "phone", None) if lead else None,
        ):
            key = reconstruct_bale_key(c, chat_type=chat_type)
            if key.startswith("bale:"):
                return key
        return ""

    if channel == "divar":
        for c in (
            (link.external_chat_id if link else None),
            getattr(lead, "external_chat_id", None) if lead else None,
        ):
            t = (c or "").strip()
            if is_divar_peer_id(t):
                return t
        return ""

    candidates = (
        (link.external_chat_id if link else None),
        getattr(lead, "wa_lid", None) if lead else None,
        getattr(lead, "external_chat_id", None) if lead else None,
        getattr(lead, "group_id", None) if lead else None,
        getattr(lead, "phone", None) if lead else None,
    )
    for c in candidates:
        raw = (c or "").strip()
        if raw.startswith("bale:") or is_divar_peer_id(raw):
            continue
        jid = normalize_to_jid(c)
        if jid and not jid.startswith("bale:"):
            return jid
    for c in candidates:
        t = (c or "").strip()
        if not t or t.startswith("bale:") or is_divar_peer_id(t):
            continue
        if not _looks_like_display_name(t) and len(t) >= 4:
            return t
    return ""


def channel_type_label(account: object | None) -> str:
    if account is None:
        return ""
    ch = getattr(account, "channel", None)
    if ch is None:
        return ""
    return ch.value if hasattr(ch, "value") else str(ch).strip().lower()


def resolve_outbound_target(lead: Lead | None, link: LeadAccountLink | None = None) -> str:
    """Display / extension target (may be name). Prefer ids when present."""
    if not lead:
        return ""
    for candidate in (
        (link.external_chat_id if link else None),
        getattr(lead, "external_chat_id", None),
        lead.phone,
        lead.group_id,
        lead.name,
    ):
        t = (candidate or "").strip()
        if t:
            return t
    return (lead.name or "").strip()
