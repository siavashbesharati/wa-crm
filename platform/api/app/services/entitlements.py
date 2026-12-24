"""Lifetime software licence checks and desktop entitlement payloads.

A `licences` row with status='active' is a perpetual software licence; `expires_at` is never
used to revoke it. Membership (VPN, support, courses, updates, Server-AI quota) lives in
`customer_memberships` and is reported alongside so the desktop app can keep working while
the optional monthly membership is expired.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Licence
from app.plans import MEMBERSHIP_PRODUCT, SOFTWARE_PRODUCT, plan_limits
from app.services import membership_billing
from app.services.phone import normalize_phone_for_storage, phone_aliases

logger = logging.getLogger("entitlements")

REASON_ACTIVE = "active"
REASON_UNKNOWN = "unknown_number"
REASON_REVOKED = "revoked"
REASON_EXPIRED = "expired"

_DETAILS = {
    REASON_ACTIVE: "",
    REASON_UNKNOWN: "این شماره مجوز نرم‌افزار بیدار ندارد — نرم‌افزار را خریداری کنید",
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
    return sorted(rows, key=lambda row: (row.status or "") != "active")


def reason_for(db: Session, phone: str) -> tuple[str, Licence | None]:
    for row in _candidates(db, phone):
        if (row.status or "") != "active":
            return REASON_REVOKED, row
        # Lifetime licence: expiry is intentionally ignored.
        return REASON_ACTIVE, row
    return REASON_UNKNOWN, None


def check(db: Session, phone: str, install_id: str = "") -> dict[str, Any]:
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
    stored = (row.phone if row else "") or (phone or "").strip()
    billing = membership_billing.billing_status(db, phone=stored or phone)
    mem = billing.get("membership") or {}
    ent = billing.get("entitlements") or {}
    ai = ent.get("ai_server") or {}
    valid = reason == REASON_ACTIVE
    return {
        "ok": True,
        "valid": valid,
        "reason": reason,
        "detail": _DETAILS[reason],
        "phone": stored,
        "plan": row.plan if row else "",
        "perpetual": True,
        "expires_at": None,
        "install_id": (row.install_id if row else "") or device,
        "server_time": datetime.utcnow().isoformat(),
        "license": billing.get("license") or {},
        "membership": mem,
        "entitlements": ent,
        "software": valid,
        "membership_active": bool(mem.get("active")),
        "membership_status": str(mem.get("status") or "none"),
        "membership_started_at": mem.get("started_at"),
        "membership_period_start": mem.get("period_start"),
        "membership_period_end": mem.get("period_end"),
        "membership_days_remaining": int(mem.get("days_remaining") or 0),
        "ai_quota_limit": int(mem.get("quota_limit") or 0),
        "ai_quota_used": int(mem.get("quota_used") or 0),
        "ai_quota_remaining": int(mem.get("quota_remaining") or 0),
        "vpn": bool(ent.get("vpn")),
        "support": bool(ent.get("support")),
        "updates": bool(ent.get("updates")),
        "courses": bool(ent.get("courses")),
        "byok": True,
        "ai_server": ai,
    }


def guard_llm(db: Session, phone: str) -> Licence | None:
    """Software licence gate for hosted AI; monthly membership quota is checked separately."""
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
    plan: str = SOFTWARE_PRODUCT,
    months: int | None = None,
    note: str = "",
) -> Licence:
    """Create/activate a perpetual software licence. `plan`/`months` are kept for API compat."""
    _ = (plan, months)
    row = membership_billing.grant_software_license(
        db,
        phone=stored_phone(phone),
        holder=holder,
        note=note,
    )
    logger.info("lifetime licence granted phone=%s holder=%s", row.phone, row.holder)
    return row


def renew_from_payment(db: Session, *, phone: str, plan: str, days: int = 30) -> Licence | None:
    """Compatibility helper: dispatch a paid product to licence or membership."""
    _ = days
    meta = plan_limits(plan)
    if int(meta.get("price_irr") or 0) <= 0:
        return None
    product_type = str(meta.get("product_type") or "legacy").lower()
    stored = normalize_phone_for_storage(phone or "") or (phone or "").strip()
    if not stored:
        return None
    if product_type == "membership":
        membership_billing.grant_membership(db, phone=stored, months=1, payment_id=None, note="خرید از سایت بیدار")
        return None
    if product_type == "software":
        return membership_billing.grant_software_license(
            db, phone=stored, holder="", payment_id=None, note="خرید از سایت بیدار"
        )
    return None


def seats(plan: str, db: Session | None = None) -> int:
    try:
        return int(plan_limits(plan, db=db).get("max_seats") or 1)
    except Exception:  # noqa: BLE001
        return 1


def row_out(row: Licence, db: Session | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "phone": row.phone or "",
        "holder": row.holder or "",
        "plan": row.plan or SOFTWARE_PRODUCT,
        "seats": seats(row.plan or SOFTWARE_PRODUCT, db),
        "status": row.status,
        "expires_at": None,
        "perpetual": True,
        "lifetime": True,
        "purchased_at": row.purchased_at.isoformat() if getattr(row, "purchased_at", None) else None,
        "payment_id": getattr(row, "payment_id", "") or "",
        "org_id": getattr(row, "org_id", None) or "",
        "install_id": row.install_id or "",
        "llm_calls": int(row.llm_calls or 0),
        "note": row.note or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
    }
