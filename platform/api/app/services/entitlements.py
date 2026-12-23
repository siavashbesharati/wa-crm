"""Desktop entitlements: what the number this install logged in with may use right now.

The operator's ruling (platform/docs/backlog.md §3) replaced licence keys with an allowlist:
a number is valid when a `licences` row carries it with `status='active'`. One number can have
several rows — a sold key, a revoked one, a renewal — so "valid" means *any* live row, not the
most recently seen one. `guard_llm` is the enforcement side and `check` is what the exe polls
every 30 minutes; both read the same rows, so a phone cannot be valid to the banner and
invalid to the AI.

`app/services/licensing.py` still holds the key/ticket machinery, which nothing in the desktop
app calls any more; that module is deleted with its columns, not here.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Licence
from app.services.phone import normalize_phone_for_storage, phone_aliases

logger = logging.getLogger("entitlements")

# Machine-readable, so the UI owns the wording instead of parsing a Persian sentence.
REASON_ACTIVE = "active"
REASON_UNKNOWN = "unknown_number"
REASON_REVOKED = "revoked"
REASON_EXPIRED = "expired"

_DETAILS = {
    REASON_ACTIVE: "",
    REASON_UNKNOWN: "این شماره در فهرست مجاز نیست — با پشتیبانی تماس بگیرید",
    REASON_REVOKED: "دسترسی این شماره لغو شده است",
    REASON_EXPIRED: "مهلت این شماره تمام شده — برای تمدید تماس بگیرید",
}


def _candidates(db: Session, phone: str) -> list[Licence]:
    raw = normalize_phone_for_storage(phone or "") or (phone or "").strip()
    if not raw:
        return []
    aliases = phone_aliases(raw) or [raw]
    rows = (
        db.query(Licence)
        .filter(Licence.phone.in_(aliases))
        .order_by(Licence.last_seen_at.desc(), Licence.created_at.desc())
        .all()
    )
    # Live rows first: a revoked row that was seen yesterday must not hide a renewed one.
    return sorted(rows, key=lambda row: (row.status or "") != "active")


def _live(row: Licence) -> bool:
    return not row.expires_at or row.expires_at > datetime.utcnow()


def reason_for(db: Session, phone: str) -> tuple[str, Licence | None]:
    for row in _candidates(db, phone):
        if (row.status or "") != "active":
            return REASON_REVOKED, row
        if not _live(row):
            return REASON_EXPIRED, row
        return REASON_ACTIVE, row
    return REASON_UNKNOWN, None


def check(db: Session, phone: str, install_id: str = "") -> dict[str, Any]:
    """Current validity of a phone, plus the bookkeeping that tells /super which install is live."""
    reason, row = reason_for(db, phone)
    device = (install_id or "").strip()[:64]
    if row is not None:
        row.last_seen_at = datetime.utcnow()
        if device and not row.install_id:
            row.install_id = device
            logger.info("licence %s bound to install %s", row.id, device[:12])
        db.add(row)
        db.commit()
        db.refresh(row)
    return {
        "ok": True,
        "valid": reason == REASON_ACTIVE,
        "reason": reason,
        "detail": _DETAILS[reason],
        "phone": (row.phone if row else "") or (phone or "").strip(),
        "plan": row.plan if row else "",
        "perpetual": bool(row and row.expires_at is None),
        "expires_at": row.expires_at.isoformat() if row and row.expires_at else None,
        "install_id": (row.install_id if row else "") or device,
        # UTC, so a customer with a wrong laptop clock still gets a usable answer.
        "server_time": datetime.utcnow().isoformat(),
    }


def guard_llm(db: Session, phone: str) -> Licence | None:
    """Hosted-AI gate: the phone the OTP proved must hold a live allowlist row.

    Returns None (no bookkeeping) while entitlements are switched off, so the hosted router
    keeps serving AI before the operator has entered any number.
    """
    if not get_settings().licence_enforced:
        return None
    reason, row = reason_for(db, phone)
    if row is None or reason != REASON_ACTIVE:
        raise HTTPException(status_code=403, detail=_DETAILS[reason])
    row.llm_calls = int(row.llm_calls or 0) + 1
    row.last_seen_at = datetime.utcnow()
    db.add(row)
    db.commit()
    return row
