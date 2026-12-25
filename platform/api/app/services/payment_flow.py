"""Shared payment completion helpers (mock + Zibal callback)."""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.models import Organization, Payment, User
from app.plans import MEMBERSHIP_PRODUCT, SOFTWARE_PRODUCT, plan_limits

SUBSCRIPTION_DAYS = 30


def subscription_days_left(org: Organization) -> int | None:
    """Legacy helper: remaining days until org.plan_expires_at (membership uses periods)."""
    exp = getattr(org, "plan_expires_at", None)
    if not exp:
        return None
    seconds = (exp - datetime.utcnow()).total_seconds()
    if seconds <= 0:
        return 0
    return max(1, math.ceil(seconds / 86400))


def extend_subscription(org: Organization, *, plan: str, days: int = SUBSCRIPTION_DAYS) -> None:
    price = int(plan_limits(plan).get("price_irr") or 0)
    if price <= 0:
        org.plan_expires_at = None
        return
    now = datetime.utcnow()
    current = getattr(org, "plan_expires_at", None)
    base = current if current and current > now else now
    org.plan_expires_at = base + timedelta(days=days)


def _holder(user: User | None) -> str:
    if user is None:
        return ""
    name = (user.display_name or "").strip()
    if not name:
        name = " ".join(x for x in ((user.first_name or "").strip(), (user.last_name or "").strip()) if x)
    return name[:120]


def apply_paid_plan(
    db: Session,
    org: Organization,
    *,
    plan: str,
    purpose: str,
    user: User | None = None,
    payment_id: str | None = None,
    create_seat: bool = False,
) -> dict:
    """Apply a paid product: software -> licence; membership -> period; bundle -> both."""
    _ = create_seat
    from app.services import membership_billing

    meta = plan_limits(plan, db=db)
    product_type = str(meta.get("product_type") or "legacy").strip().lower()
    phone = (getattr(user, "phone", None) or "").strip()
    if not phone:
        phone = membership_billing.org_owner_phone(db, getattr(org, "id", None))
    holder = _holder(user)
    result: dict = {"product_type": product_type, "plan": plan}

    if product_type == "bundle":
        current = membership_billing.billing_status(db, phone=phone, org_id=org.id)
        license_already_active = bool((current.get("license") or {}).get("active"))
        if not license_already_active:
            membership_billing.grant_software_license(
                db,
                phone=phone,
                holder=holder,
                org_id=org.id,
                payment_id=payment_id,
                note="خرید پکیج نرم‌افزار و باشگاه مشتریان از سایت بیدار",
            )
        membership = membership_billing.grant_membership(
            db,
            phone=phone,
            holder=holder,
            org_id=org.id,
            user_id=getattr(user, "id", None),
            months=1,
            payment_id=payment_id,
            note="خرید پکیج نرم‌افزار و باشگاه مشتریان از سایت بیدار",
        )
        period = membership_billing.active_period(db, membership)
        org.plan = MEMBERSHIP_PRODUCT
        org.plan_expires_at = period.period_end if period else membership.current_period_end
        result["license"] = not license_already_active
        result["license_already_active"] = license_already_active
        result["membership_id"] = membership.id
        result["period_end"] = (
            (period.period_end if period else membership.current_period_end).isoformat()
            if (period or membership.current_period_end)
            else None
        )
    elif product_type == "software":
        membership_billing.grant_software_license(
            db,
            phone=phone,
            holder=holder,
            org_id=org.id,
            payment_id=payment_id,
            note="خرید نرم‌افزار از سایت بیدار",
        )
        org.plan = SOFTWARE_PRODUCT
        org.plan_expires_at = None
        result["license"] = True
    elif product_type == "membership":
        membership = membership_billing.grant_membership(
            db,
            phone=phone,
            holder=holder,
            org_id=org.id,
            user_id=getattr(user, "id", None),
            months=1,
            payment_id=payment_id,
            note="خرید عضویت ماهانه از سایت بیدار",
        )
        period = membership_billing.active_period(db, membership)
        org.plan = MEMBERSHIP_PRODUCT
        org.plan_expires_at = period.period_end if period else membership.current_period_end
        result["membership_id"] = membership.id
        result["period_end"] = (
            (period.period_end if period else membership.current_period_end).isoformat()
            if (period or membership.current_period_end)
            else None
        )
    else:
        # Legacy/free rows: no software or membership grant.
        org.plan = plan
        extend_subscription(org, plan=plan, days=int(meta.get("duration_days") or SUBSCRIPTION_DAYS))

    if purpose == "onboarding":
        org.onboarding_step = "ai_settings"
    db.add(org)
    db.commit()
    return result


def mark_payment_paid(
    db: Session, payment: Payment, *, ref_number: str = "", raw_verify: str = ""
) -> None:
    payment.status = "paid"
    payment.ref_number = ref_number or payment.ref_number or ""
    payment.raw_verify = raw_verify or payment.raw_verify or ""
    payment.paid_at = datetime.utcnow()
    # Affiliate commission for every payment of a referred customer (mock, Zibal, onboarding).
    from app.services import affiliate

    affiliate.accrue_referral_commission(db, payment)


def mark_payment_failed(payment: Payment, *, raw_verify: str = "") -> None:
    payment.status = "failed"
    payment.raw_verify = raw_verify or payment.raw_verify or ""


def receipt_for(plan: str, *, ref: str, amount_irr: int | None = None) -> dict:
    meta = plan_limits(plan)
    return {
        "plan": plan,
        "product_type": meta.get("product_type", "legacy"),
        "label": meta.get("price_label", ""),
        "amount_irr": amount_irr if amount_irr is not None else meta.get("price_irr", 0),
        "ref": ref,
    }
