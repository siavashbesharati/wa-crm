"""Which AI voice answers a given phone number.

A persona is a sub-business: its own instructions and its own knowledge pages. Numbers get one
attached from the panel, and a number without one speaks with the organization's own voice and
sees only the shared pages.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import AiPersona, ChannelAccount, Lead, Message


def resolve_persona(
    db: Session, *, org_id: str, account_id: str = "", lead: Lead | None = None
) -> AiPersona | None:
    """The persona behind this reply, or None when the number (or the org) has none."""
    acc = None
    if account_id:
        row = db.get(ChannelAccount, account_id)
        if row is not None and row.org_id == org_id:
            acc = row
    if acc is None and lead is not None and lead.id:
        # A thread is normally one number's, but the same customer can write to several lines of
        # one org and land on a single lead; the newest message says which line to answer as.
        last = (
            db.query(Message)
            .filter(
                Message.org_id == org_id,
                Message.lead_id == lead.id,
                Message.account_id.isnot(None),
                Message.account_id != "",
            )
            .order_by(Message.created_at.desc())
            .first()
        )
        if last is not None and last.account_id:
            row = db.get(ChannelAccount, last.account_id)
            if row is not None and row.org_id == org_id:
                acc = row
    persona_id = (getattr(acc, "persona_id", "") or "") if acc is not None else ""
    if not persona_id:
        return None
    persona = db.get(AiPersona, persona_id)
    if persona is None or persona.org_id != org_id:
        return None
    return persona


def persona_id_for_org(db: Session, org_id: str, persona_id: str | None) -> str | None:
    """Validate an attachment. None = leave unchanged, "" = detach, an id = attach.

    Another organization's id is a 404 and never a silent no-op: an owner who believes a number is
    covered by a persona while it is not would keep answering for the wrong business.
    """
    if persona_id is None:
        return None
    pid = (persona_id or "").strip()
    if not pid:
        return ""
    row = db.get(AiPersona, pid)
    if row is None or row.org_id != org_id:
        raise HTTPException(status_code=404, detail="شخصیت یافت نشد")
    return pid
