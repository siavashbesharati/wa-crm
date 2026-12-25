"""Affiliate/referral marketing: codes, attribution, commission accrual, stats."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.models import (
    AffiliateProfile,
    MemberRole,
    Membership,
    PlatformSetting,
    ReferralCommission,
    User,
)


def uid() -> str:
    return str(uuid.uuid4())

SETTINGS_KEY = "affiliate_settings"
SETTINGS_BASE = {"default_percent": 10.0, "window_days": 365}
REFERRAL_URL_BASE = "https://bidar-app.ir/?ref="


def settings_for(db: Session) -> dict:
    row = db.get(PlatformSetting, SETTINGS_KEY)
    conf = dict(SETTINGS_BASE)
    if row and isinstance(row.value, dict):
        conf.update(row.value)
    try:
        conf["default_percent"] = max(0.0, min(90.0, float(conf.get("default_percent") or 0)))
    except (TypeError, ValueError):
        conf["default_percent"] = SETTINGS_BASE["default_percent"]
    try:
        conf["window_days"] = max(0, min(3650, int(conf.get("window_days") or 0)))
    except (TypeError, ValueError):
        conf["window_days"] = SETTINGS_BASE["window_days"]
    return conf


def save_settings(db: Session, *, default_percent: float, window_days: int) -> dict:
    row = db.get(PlatformSetting, SETTINGS_KEY)
    value = {
        "default_percent": max(0.0, min(90.0, float(default_percent or 0))),
        "window_days": max(0, min(3650, int(window_days or 0))),
    }
    if not row:
        row = PlatformSetting(key=SETTINGS_KEY, value=value)
    else:
        row.value = value
        row.updated_at = datetime.utcnow()
    db.add(row)
    db.flush()
    return settings_for(db)


def ensure_profile(db: Session, user: User) -> AffiliateProfile:
    profile = (
        db.query(AffiliateProfile).filter(AffiliateProfile.user_id == user.id).first()
    )
    if not profile:
        profile = AffiliateProfile(user_id=user.id)
        db.add(profile)
        db.flush()
    return profile


def ensure_referral_code(db: Session, user: User) -> str:
    code = (getattr(user, "referral_code", None) or "").strip()
    if code:
        return code
    ensure_profile(db, user)
    for _ in range(6):
        candidate = uuid.uuid4().hex[:8].upper()
        clash = db.query(User).filter(User.referral_code == candidate).first()
        if not clash:
            user.referral_code = candidate
            db.add(user)
            db.flush()
            return candidate
    return ""


def resolve_referral(db: Session, code: str, new_user: User) -> None:
    """Attach the inviter to a fresh signup. Invalid codes are ignored — signup must never break."""
    clean = (code or "").strip().upper()[:12]
    if not clean:
        return
    referrer = db.query(User).filter(User.referral_code == clean).first()
    if not referrer or referrer.id == new_user.id:
        return
    ensure_profile(db, referrer)
    new_user.referred_by_user_id = referrer.id
    db.add(new_user)


def _payer_user(db: Session, payment) -> User | None:
    membership = (
        db.query(Membership)
        .filter(Membership.org_id == payment.org_id, Membership.role == MemberRole.owner)
        .order_by(Membership.created_at.asc())
        .first()
    )
    if membership:
        return db.get(User, membership.user_id)
    payment_user = getattr(payment, "user_id", None)
    return db.get(User, payment_user) if payment_user else None


def accrue_referral_commission(db: Session, payment) -> None:
    """Create the pending commission for a just-paid payment. No commit — the caller's
    transaction covers it (mock path, Zibal verify, onboarding)."""
    # Mock path calls this before db.add(payment): the uid column default only
    # fires at flush, so the commission row would otherwise carry payment_id=NULL.
    if not getattr(payment, "id", None):
        payment.id = uid()
    if (
        db.query(ReferralCommission)
        .filter(ReferralCommission.payment_id == payment.id)
        .first()
    ):
        return
    amount = int(getattr(payment, "amount_irr", 0) or 0)
    if amount <= 0:
        return
    payer = _payer_user(db, payment)
    if not payer or not payer.referred_by_user_id or payer.referred_by_user_id == payer.id:
        return
    affiliate = db.get(User, payer.referred_by_user_id)
    if not affiliate:
        return
    profile = (
        db.query(AffiliateProfile)
        .filter(AffiliateProfile.user_id == affiliate.id)
        .first()
    )
    if profile and not profile.is_active:
        return
    conf = settings_for(db)
    paid_at = getattr(payment, "paid_at", None) or datetime.utcnow()
    window = int(conf.get("window_days") or 0)
    if window > 0 and payer.created_at and payer.created_at + timedelta(days=window) < paid_at:
        return
    if profile and profile.commission_percent is not None:
        percent = float(profile.commission_percent)
    else:
        percent = float(conf.get("default_percent") or 0)
    if percent <= 0:
        return
    db.add(
        ReferralCommission(
            payment_id=payment.id,
            affiliate_user_id=affiliate.id,
            referred_user_id=payer.id,
            payment_amount_irr=amount,
            percent=percent,
            commission_irr=round(amount * percent / 100),
            status="pending",
        )
    )


def affiliate_stats(db: Session, user_id: str) -> dict:
    rows = (
        db.query(ReferralCommission)
        .filter(ReferralCommission.affiliate_user_id == user_id)
        .all()
    )
    referred = db.query(User).filter(User.referred_by_user_id == user_id).count()
    total = paid = pending = 0
    for row in rows:
        amount = int(row.commission_irr or 0)
        if row.status == "paid":
            paid += amount
        elif row.status == "pending":
            pending += amount
        if row.status in ("pending", "paid"):
            total += amount
    return {
        "referred_count": referred,
        "commissions_count": len(rows),
        "earned_total_irr": total,
        "paid_irr": paid,
        "pending_irr": pending,
        "payable_irr": pending,
    }


def mask_phone(phone: str) -> str:
    digits = (phone or "").strip()
    if len(digits) < 8:
        return "****"
    return f"{digits[:4]}****{digits[-3:]}"
