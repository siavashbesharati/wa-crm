"""Web-only one-time trial of monthly-membership services.

Trial is a separate account-level record: it creates no lifetime licence and no paid
membership period. Start and expiry use server UTC only; transitions are one-way
(active -> expired | converted) and repeated requests never move the end time.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    AiUsageEvent,
    CustomerMembership,
    CustomerTrial,
    Organization,
    Payment,
    User,
)
from app.plans import MEMBERSHIP_PRODUCT, plan_limits
from app.services.phone import normalize_phone_for_storage, phone_aliases

DEFAULT_TRIAL_HOURS = 24
DEFAULT_TRIAL_QUOTA = 3000


def _phone_aliases(raw: str) -> tuple[str, list[str]]:
    stored = normalize_phone_for_storage(raw or "") or (raw or "").strip()
    if not stored:
        return "", []
    return stored, (phone_aliases(stored) or [stored])


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _trial_settings() -> tuple[bool, int, int]:
    try:
        meta = plan_limits(MEMBERSHIP_PRODUCT)
    except Exception:  # noqa: BLE001
        meta = {}
    enabled = bool(meta.get("trial_enabled", False))
    hours = int(meta.get("trial_hours") or DEFAULT_TRIAL_HOURS)
    if hours <= 0:
        hours = DEFAULT_TRIAL_HOURS
    quota = int(meta.get("trial_ai_quota") or 0)
    if quota <= 0:
        quota = int(meta.get("ai_monthly_quota") or 0)
    if quota <= 0:
        quota = DEFAULT_TRIAL_QUOTA
    return enabled, hours, quota


def get_trial(
    db: Session,
    *,
    phone: str | None = None,
    user_id: str | None = None,
    org_id: str | None = None,
) -> CustomerTrial | None:
    stored, aliases = _phone_aliases(phone or "")
    filters = []
    if aliases:
        filters.append(CustomerTrial.phone.in_(aliases))
    if user_id:
        filters.append(CustomerTrial.user_id == user_id)
    if org_id:
        filters.append(CustomerTrial.org_id == org_id)
    if not filters:
        return None
    return (
        db.query(CustomerTrial)
        .filter(or_(*filters))
        .order_by(CustomerTrial.created_at.asc())
        .first()
    )


def refresh_trial(
    db: Session, trial: CustomerTrial, now: datetime | None = None
) -> CustomerTrial:
    now = now or datetime.utcnow()
    if trial.status == "active" and now >= trial.ends_at:
        trial.status = "expired"
        trial.expired_at = trial.ends_at or now
        trial.updated_at = now
        db.add(trial)
        db.commit()
        db.refresh(trial)
    return trial


def trial_quota_usage(db: Session, trial: CustomerTrial) -> int:
    return (
        db.query(AiUsageEvent)
        .filter(
            AiUsageEvent.trial_id == trial.id,
            AiUsageEvent.mode == "server",
            AiUsageEvent.billing_scope == "platform",
            AiUsageEvent.success.is_(True),
            AiUsageEvent.created_at >= trial.started_at,
            AiUsageEvent.created_at < trial.ends_at,
        )
        .count()
    )


def trial_state(
    db: Session, trial: CustomerTrial, now: datetime | None = None
) -> dict:
    now = now or datetime.utcnow()
    trial = refresh_trial(db, trial, now)
    enabled, hours, default_quota = _trial_settings()
    _ = enabled, hours
    limit = int(trial.quota_limit or default_quota)
    used = trial_quota_usage(db, trial)
    active = trial.status == "active" and now < trial.ends_at
    remaining_seconds = (
        max(0, int((trial.ends_at - now).total_seconds())) if active else 0
    )
    try:
        meta = plan_limits(MEMBERSHIP_PRODUCT)
    except Exception:  # noqa: BLE001
        meta = {}
    services = {
        "active": active,
        "scope": "web",
        "membership": active,
        "server_ai": bool(active and used < limit),
        "ai_server": bool(active and used < limit),
        "byok": True,
        "support": bool(active and meta.get("support_included", False)),
        "courses": bool(active and meta.get("courses_included", False)),
        # Trial is web-only: no lifetime licence, desktop updates or fixed-IP VPN provisioning.
        "vpn": False,
        "updates": False,
        "software": False,
        "license": False,
    }
    return {
        "id": trial.id,
        "active": active,
        "status": trial.status,
        "started_at": _iso(trial.started_at),
        "ends_at": _iso(trial.ends_at),
        "remaining_seconds": remaining_seconds,
        "quota_limit": limit,
        "quota_used": used,
        "quota_remaining": max(0, limit - used),
        "source": trial.source,
        "expired_at": _iso(trial.expired_at),
        "converted_at": _iso(trial.converted_at),
        "converted_membership_id": trial.converted_membership_id,
        "services": services,
    }


def _has_membership_history(
    db: Session,
    *,
    phone: str,
    user_id: str | None = None,
    org_id: str | None = None,
) -> bool:
    _, aliases = _phone_aliases(phone)
    if aliases:
        if db.query(CustomerMembership.id).filter(CustomerMembership.phone.in_(aliases)).first():
            return True
    if user_id:
        if db.query(CustomerMembership.id).filter(CustomerMembership.user_id == user_id).first():
            return True
    if org_id:
        if db.query(CustomerMembership.id).filter(CustomerMembership.org_id == org_id).first():
            return True
        org = db.query(Organization).filter(Organization.id == org_id).first()
        if org and (org.plan or "") in ("growth", "scale", MEMBERSHIP_PRODUCT):
            return True
    payment_filters = [Payment.status == "paid"]
    owner_filters = []
    if aliases:
        owner_filters.append(
            Payment.user_id.in_(select(User.id).where(User.phone.in_(aliases)))
        )
    if user_id:
        owner_filters.append(Payment.user_id == user_id)
    if org_id:
        owner_filters.append(Payment.org_id == org_id)
    if owner_filters:
        paid_membership = (
            db.query(Payment.id)
            .filter(
                *payment_filters,
                Payment.product_type == MEMBERSHIP_PRODUCT,
                or_(*owner_filters),
            )
            .first()
        )
        if paid_membership:
            return True
    return False


def eligibility(
    db: Session,
    *,
    phone: str | None = None,
    user_id: str | None = None,
    org_id: str | None = None,
) -> tuple[bool, str]:
    stored, _ = _phone_aliases(phone or "")
    if get_settings().is_desktop:
        return False, "desktop"
    if not stored:
        return False, "missing_phone"
    if get_trial(db, phone=stored, user_id=user_id, org_id=org_id):
        return False, "trial_already_used"
    if user_id:
        user = db.query(User).filter(User.id == user_id).first()
        if user and getattr(user, "is_platform_admin", False):
            return False, "admin"
    if org_id:
        org = db.query(Organization).filter(Organization.id == org_id).first()
        if org and (org.name or "") == get_settings().demo_org_name:
            return False, "demo"
    enabled, _hours, _quota = _trial_settings()
    if not enabled:
        return False, "disabled"
    if _has_membership_history(db, phone=stored, user_id=user_id, org_id=org_id):
        return False, "membership_history"
    return True, ""


def _error_for_reason(reason: str) -> HTTPException:
    messages = {
        "desktop": "دوره آزمایشی فقط در نسخه وب بیدار در دسترس است",
        "missing_phone": "شماره موبایل حساب برای شروع دوره آزمایشی مشخص نیست",
        "trial_already_used": "دوره آزمایشی قبلاً برای این حساب استفاده شده است",
        "disabled": "دوره آزمایشی در حال حاضر فعال نیست",
        "admin": "دوره آزمایشی برای حساب‌های مدیریتی فعال نیست",
        "demo": "دوره آزمایشی برای کسب‌وکار نمایشی فعال نیست",
        "membership_history": "این حساب سابقه یا عضویت ماهانه فعال دارد و دوره آزمایشی مخصوص مشتریان جدید است",
    }
    return HTTPException(status_code=409, detail=messages.get(reason, "شروع دوره آزمایشی امکان‌پذیر نیست"))


def start_trial(
    db: Session,
    *,
    phone: str,
    user_id: str,
    org_id: str | None = None,
    source: str = "web",
    start_ip: str = "",
) -> tuple[CustomerTrial, bool]:
    stored, _aliases = _phone_aliases(phone)
    existing = get_trial(db, phone=stored, user_id=user_id, org_id=org_id)
    if existing:
        return existing, False
    ok, reason = eligibility(db, phone=stored, user_id=user_id, org_id=org_id)
    if not ok:
        raise _error_for_reason(reason)
    _enabled, hours, quota = _trial_settings()
    now = datetime.utcnow()
    row = CustomerTrial(
        org_id=(org_id or None),
        user_id=(user_id or None),
        phone=stored,
        status="active",
        started_at=now,
        ends_at=now + timedelta(hours=hours),
        quota_limit=quota,
        source=(source or "web")[:40],
        start_ip=(start_ip or "")[:64],
    )
    db.add(row)
    try:
        db.commit()
        db.refresh(row)
        return row, True
    except IntegrityError:
        db.rollback()
        existing = get_trial(db, phone=stored, user_id=user_id, org_id=org_id)
        if existing:
            return existing, False
        raise


def active_trial(
    db: Session,
    *,
    phone: str | None = None,
    user_id: str | None = None,
    org_id: str | None = None,
    now: datetime | None = None,
) -> CustomerTrial | None:
    row = get_trial(db, phone=phone, user_id=user_id, org_id=org_id)
    if not row:
        return None
    now = now or datetime.utcnow()
    row = refresh_trial(db, row, now)
    if row.status == "active" and now < row.ends_at:
        return row
    return None


def trial_status(
    db: Session,
    *,
    phone: str | None = None,
    user_id: str | None = None,
    org_id: str | None = None,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.utcnow()
    existing = get_trial(db, phone=phone, user_id=user_id, org_id=org_id)
    state = trial_state(db, existing, now) if existing else None
    if existing:
        if (state or {}).get("active"):
            reason = "trial_active"
        elif existing.status == "converted":
            reason = "trial_converted"
        else:
            reason = "trial_expired"
        return {
            "eligible": False,
            "can_start": False,
            "reason": reason,
            "trial": state,
        }
    ok, reason = eligibility(db, phone=phone, user_id=user_id, org_id=org_id)
    return {
        "eligible": bool(ok),
        "can_start": bool(ok),
        "reason": reason,
        "trial": None,
    }


def convert_trial_on_membership(
    db: Session,
    *,
    phone: str,
    membership: CustomerMembership,
    period=None,
    now: datetime | None = None,
) -> CustomerTrial | None:
    row = get_trial(
        db,
        phone=phone,
        user_id=getattr(membership, "user_id", None),
        org_id=getattr(membership, "org_id", None),
    )
    if not row:
        return None
    now = now or datetime.utcnow()
    row = refresh_trial(db, row, now)
    if row.status != "active":
        return row
    row.status = "converted"
    row.converted_at = now
    row.converted_membership_id = getattr(membership, "id", None)
    row.converted_period_id = getattr(period, "id", None)
    row.updated_at = now
    db.add(row)
    db.commit()
    db.refresh(row)
    return row
