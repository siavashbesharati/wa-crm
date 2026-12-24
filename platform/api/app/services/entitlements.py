"""Desktop entitlements: what the number this install logged in with may use right now.

The operator's ruling (platform/docs/backlog.md §3) replaced licence keys with an allowlist:
a number is valid when a `licences` row carries it with `status='active'`. One number can have
several rows — a sold key, a revoked one, a renewal — so "valid" means *any* live row, not the
most recently seen one. `guard_llm` is the enforcement side and `check` is what the exe polls
every 30 minutes; both read the same rows, so a phone cannot be valid to the banner and
invalid to the AI.

`grant` is the other half: the operator typing a number into /super IS the act of selling, so
nothing has to be activated on the customer machine for this table to answer. The key/ticket
machinery that used to sit next to it (`app/services/licensing.py`) is gone with its columns.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Licence
from app.plans import plan_exists, plan_limits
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


def stored_phone(raw: str) -> str:
    """Normalize an operator-typed number, refusing one that would silently grant nobody.

    The rule lives here rather than in the route because `grant` is the only writer of a row:
    a Persian-digit or spaced number that reaches the table matches no alias in `_candidates`.
    """
    typed = (raw or "").strip()
    if not typed:
        return ""
    stored = normalize_phone_for_storage(typed)
    if not stored or len(stored) < 10:
        raise HTTPException(status_code=400, detail="شماره موبایل معتبر نیست (مثال: 09120674032)")
    return stored


def grant(
    db: Session,
    *,
    phone: str = "",
    holder: str = "",
    plan: str = "scale",
    months: int | None = None,
    note: str = "",
) -> Licence:
    """Allow a number. `months` empty means perpetual, because a sold desktop app is not rented."""
    slug = (plan or "").strip().lower()
    if not plan_exists(slug, db=db):
        raise HTTPException(status_code=400, detail=f"پلن «{slug}» تعریف نشده است")
    if months is not None and int(months) < 1:
        raise HTTPException(status_code=400, detail="مدت مجوز باید حداقل یک ماه باشد")
    row = Licence(
        phone=stored_phone(phone),
        holder=(holder or "").strip()[:120],
        plan=slug,
        status="active",
        expires_at=None if months is None else datetime.utcnow() + timedelta(days=30 * int(months)),
        note=(note or "").strip()[:400],
        llm_calls=0,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info("allowlist granted phone=%s plan=%s holder=%s", row.phone, row.plan, row.holder)
    return row


def renew_from_payment(db: Session, *, phone: str, plan: str, days: int = 30) -> Licence | None:
    """A website payment is the act of selling: it writes the allowlist row the desktop polls.

    The customer who pays on the site is the same person who installs the exe (no cloud tier), so
    a number that was never on the allowlist **gets a row here** — that is how a self-serve buyer
    is unblocked without the operator touching /super. A free plan is not a sale and is ignored,
    so a demo payment can never hand out the paid app. A perpetual row stays perpetual; a dated
    one is extended from the later of now and its own expiry. A revoked row is revived — the
    customer paid, exactly the "renewed row supersedes a revoked one" case `_candidates` allows.
    """
    slug = (plan or "").strip().lower()
    if not slug or not plan_exists(slug, db=db):
        return None
    if int(plan_limits(slug, db=db).get("price_irr") or 0) <= 0:
        return None
    stored = normalize_phone_for_storage(phone or "") or (phone or "").strip()
    if not stored:
        return None
    now = datetime.utcnow()
    rows = _candidates(db, stored)
    if not rows:
        row = Licence(
            phone=stored,
            plan=slug,
            status="active",
            expires_at=now + timedelta(days=days),
            note="خرید از سایت بیدار",
            llm_calls=0,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        logger.info("allowlist created by payment phone=%s plan=%s", row.phone, row.plan)
        return row
    row = rows[0]
    row.status = "active"
    row.plan = slug
    if row.expires_at is not None:
        base = row.expires_at if row.expires_at > now else now
        row.expires_at = base + timedelta(days=days)
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info("allowlist renewed by payment phone=%s plan=%s", row.phone, row.plan)
    return row


def seats(plan: str, db: Session | None = None) -> int:
    from app.plans import plan_limits

    try:
        return int(plan_limits(plan, db=db).get("max_seats") or 1)
    except Exception:  # noqa: BLE001 - a row must still be listable when its plan vanished
        return 1


def row_out(row: Licence, db: Session | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "phone": row.phone or "",
        "holder": row.holder or "",
        "plan": row.plan,
        "seats": seats(row.plan, db),
        "status": row.status,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "perpetual": row.expires_at is None,
        "install_id": row.install_id or "",
        "llm_calls": int(row.llm_calls or 0),
        "note": row.note or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
    }
