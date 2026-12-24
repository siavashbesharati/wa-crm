"""Software licences, optional monthly membership and per-period AI quota.

The two products are independent:
- software_lifetime -> a perpetual row in ``licences`` (status active/revoked only)
- membership_monthly -> ``customer_memberships`` + appended 30-day ``membership_periods``

All other services (Server AI quota, VPN, support, courses, updates) are derived from the
active membership period; BYOK never touches this quota.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import (
    AiUsageEvent,
    CustomerMembership,
    Licence,
    Membership as OrgMembership,
    MembershipPeriod,
    User,
)
from app.plans import MEMBERSHIP_PRODUCT, SOFTWARE_PRODUCT, plan_limits
from app.services.phone import normalize_phone_for_storage, phone_aliases

DEFAULT_PERIOD_DAYS = 30
DEFAULT_AI_QUOTA = 3000


def _phone_aliases(raw: str) -> tuple[str, list[str]]:
    stored = normalize_phone_for_storage(raw or "") or (raw or "").strip()
    if not stored:
        return "", []
    return stored, (phone_aliases(stored) or [stored])


def _period_days(product: str = MEMBERSHIP_PRODUCT) -> int:
    try:
        days = int(plan_limits(product).get("duration_days") or 0)
    except Exception:  # noqa: BLE001
        days = 0
    return days if days > 0 else DEFAULT_PERIOD_DAYS


def _quota_limit(product: str = MEMBERSHIP_PRODUCT) -> int:
    try:
        limit = int(plan_limits(product).get("ai_monthly_quota") or 0)
    except Exception:  # noqa: BLE001
        limit = 0
    return limit if limit > 0 else DEFAULT_AI_QUOTA


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _license_row(db: Session, phone: str) -> Licence | None:
    _, aliases = _phone_aliases(phone)
    if not aliases:
        return None
    rows = (
        db.query(Licence)
        .filter(Licence.phone.in_(aliases))
        .order_by(Licence.last_seen_at.desc(), Licence.created_at.desc())
        .all()
    )
    rows.sort(key=lambda r: (r.status or "") != "active")
    return rows[0] if rows else None


def _membership_row(db: Session, phone: str) -> CustomerMembership | None:
    _, aliases = _phone_aliases(phone)
    if not aliases:
        return None
    return (
        db.query(CustomerMembership)
        .filter(CustomerMembership.phone.in_(aliases))
        .order_by(CustomerMembership.updated_at.desc(), CustomerMembership.created_at.desc())
        .first()
    )


def org_owner_phone(db: Session, org_id: str | None) -> str:
    if not org_id:
        return ""
    row = (
        db.query(User.phone)
        .join(OrgMembership, OrgMembership.user_id == User.id)
        .filter(OrgMembership.org_id == org_id, OrgMembership.role == "owner")
        .order_by(OrgMembership.created_at.asc())
        .first()
    )
    if not row:
        row = (
            db.query(User.phone)
            .join(OrgMembership, OrgMembership.user_id == User.id)
            .filter(OrgMembership.org_id == org_id)
            .order_by(OrgMembership.created_at.asc())
            .first()
        )
    return str(row[0]) if row and row[0] else ""


def resolve_customer(
    db: Session, *, phone: str | None = None, org_id: str | None = None
) -> tuple[str, Licence | None, CustomerMembership | None]:
    stored = normalize_phone_for_storage(phone or "") or (phone or "").strip()
    if not stored and org_id:
        stored = org_owner_phone(db, org_id)
    licence = _license_row(db, stored) if stored else None
    membership = _membership_row(db, stored) if stored else None
    if membership is None and org_id:
        membership = (
            db.query(CustomerMembership)
            .filter(CustomerMembership.org_id == org_id)
            .order_by(CustomerMembership.updated_at.desc())
            .first()
        )
        if membership and not stored:
            stored = membership.phone or ""
            licence = licence or _license_row(db, stored)
    if licence is None and org_id:
        owner_phone = org_owner_phone(db, org_id)
        licence = _license_row(db, owner_phone) if owner_phone else None
    if licence is None and org_id:
        rows = (
            db.query(Licence)
            .filter(Licence.org_id == org_id)
            .order_by(Licence.last_seen_at.desc(), Licence.created_at.desc())
            .all()
        )
        rows.sort(key=lambda r: (r.status or "") != "active")
        licence = rows[0] if rows else None
    return stored, licence, membership


def refresh_membership(db: Session, membership: CustomerMembership, now: datetime | None = None) -> MembershipPeriod | None:
    """Derive active/expired/scheduled status from dates and return the period containing now."""
    now = now or datetime.utcnow()
    periods = (
        db.query(MembershipPeriod)
        .filter(MembershipPeriod.membership_id == membership.id)
        .order_by(MembershipPeriod.period_start.asc())
        .all()
    )
    active: MembershipPeriod | None = None
    dirty = False
    for period in periods:
        if period.status == "cancelled":
            continue
        if now >= period.period_end:
            wanted = "completed"
        elif now >= period.period_start:
            wanted = "active"
            if active is None or period.period_start > active.period_start:
                active = period
        else:
            wanted = "scheduled"
        if period.status != wanted:
            period.status = wanted
            dirty = True
    if active is not None:
        if membership.status != "active":
            membership.status = "active"
            dirty = True
        if membership.current_period_start != active.period_start:
            membership.current_period_start = active.period_start
            dirty = True
        if membership.current_period_end != active.period_end:
            membership.current_period_end = active.period_end
            dirty = True
    elif periods:
        last = periods[-1]
        if membership.current_period_end != last.period_end:
            membership.current_period_end = last.period_end
            dirty = True
        if last.period_end <= now and membership.status == "active":
            membership.status = "expired"
            dirty = True
    if dirty:
        db.add(membership)
        db.commit()
        db.refresh(membership)
    return active


def grant_software_license(
    db: Session,
    *,
    phone: str,
    holder: str = "",
    org_id: str | None = None,
    payment_id: str | None = None,
    note: str = "",
) -> Licence:
    stored, aliases = _phone_aliases(phone)
    if not stored or len(stored) < 10:
        raise HTTPException(status_code=400, detail="شماره موبایل معتبر نیست (مثال: 09120674032)")
    row = _license_row(db, stored)
    now = datetime.utcnow()
    if row is None:
        row = Licence(
            phone=stored,
            holder=(holder or "").strip()[:120],
            plan=SOFTWARE_PRODUCT,
            status="active",
            expires_at=None,
            purchased_at=now,
            payment_id=payment_id,
            org_id=org_id,
            note=(note or "").strip()[:400],
            llm_calls=0,
        )
        db.add(row)
    else:
        if (row.status or "") != "active":
            row.status = "active"
        row.plan = SOFTWARE_PRODUCT
        row.expires_at = None
        if holder:
            row.holder = holder.strip()[:120]
        if org_id:
            row.org_id = org_id
        if payment_id:
            row.payment_id = payment_id
        if note:
            row.note = note.strip()[:400]
        if not row.purchased_at:
            row.purchased_at = now
        row.updated_at = now
        db.add(row)
    db.commit()
    db.refresh(row)
    return row


def grant_membership(
    db: Session,
    *,
    phone: str,
    holder: str = "",
    org_id: str | None = None,
    user_id: str | None = None,
    months: int = 1,
    payment_id: str | None = None,
    note: str = "",
    start_at: datetime | None = None,
) -> CustomerMembership:
    stored, _ = _phone_aliases(phone)
    if not stored or len(stored) < 10:
        raise HTTPException(status_code=400, detail="شماره موبایل معتبر نیست (مثال: 09120674032)")
    months = max(1, int(months or 1))
    now = datetime.utcnow()
    membership = _membership_row(db, stored)
    if membership is None:
        membership = CustomerMembership(
            phone=stored,
            holder=(holder or "").strip()[:120],
            org_id=org_id,
            user_id=user_id,
            status="active",
            started_at=now,
            note=(note or "").strip()[:400],
        )
        db.add(membership)
        db.flush()
    else:
        if holder:
            membership.holder = holder.strip()[:120]
        if org_id:
            membership.org_id = org_id
        if user_id:
            membership.user_id = user_id
        if note:
            membership.note = note.strip()[:400]
        membership.status = "active"
        db.add(membership)

    existing_periods = (
        db.query(MembershipPeriod)
        .filter(
            MembershipPeriod.membership_id == membership.id,
            MembershipPeriod.status != "cancelled",
        )
        .order_by(MembershipPeriod.period_end.desc())
        .all()
    )
    latest_end = existing_periods[0].period_end if existing_periods else None
    base = start_at or now
    if latest_end and latest_end > base:
        base = latest_end

    length = timedelta(days=_period_days())
    for idx in range(months):
        p_start = base + length * idx
        p_end = p_start + length
        db.add(
            MembershipPeriod(
                membership_id=membership.id,
                phone=stored,
                period_start=p_start,
                period_end=p_end,
                status="active" if p_start <= now < p_end else "scheduled",
                payment_id=payment_id if idx == 0 else None,
            )
        )
    db.flush()
    db.add(membership)
    db.commit()
    db.refresh(membership)
    period = refresh_membership(db, membership, now)
    try:
        from app.services import trial

        trial.convert_trial_on_membership(
            db, phone=stored, membership=membership, period=period, now=now
        )
    except Exception:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
    return membership


def active_period(db: Session, membership: CustomerMembership | None) -> MembershipPeriod | None:
    if membership is None:
        return None
    return refresh_membership(db, membership)


def quota_usage(db: Session, membership: CustomerMembership, period: MembershipPeriod) -> int:
    return (
        db.query(AiUsageEvent)
        .filter(
            AiUsageEvent.membership_id == membership.id,
            AiUsageEvent.mode == "server",
            AiUsageEvent.billing_scope == "platform",
            AiUsageEvent.success.is_(True),
            AiUsageEvent.created_at >= period.period_start,
            AiUsageEvent.created_at < period.period_end,
        )
        .count()
    )


def license_state(db: Session, phone: str) -> dict[str, Any]:
    row = _license_row(db, phone)
    if row is None:
        return {
            "active": False,
            "lifetime": True,
            "status": "none",
            "id": "",
            "holder": "",
            "purchased_at": None,
            "install_id": "",
            "payment_id": "",
        }
    return {
        "active": (row.status or "") == "active",
        "lifetime": True,
        "status": row.status or "",
        "id": row.id,
        "holder": row.holder or "",
        "purchased_at": _iso(row.purchased_at or row.created_at),
        "install_id": row.install_id or "",
        "payment_id": row.payment_id or "",
    }


def membership_state(db: Session, membership: CustomerMembership | None) -> dict[str, Any]:
    if membership is None:
        return {
            "active": False,
            "status": "none",
            "id": "",
            "started_at": None,
            "period_start": None,
            "period_end": None,
            "days_remaining": 0,
            "quota_limit": _quota_limit(),
            "quota_used": 0,
            "quota_remaining": _quota_limit(),
            "vpn_included": False,
            "support_included": False,
            "updates_included": False,
            "courses_included": False,
        }
    period = active_period(db, membership)
    active = period is not None and membership.status == "active"
    limit = _quota_limit()
    used = quota_usage(db, membership, period) if active and period else 0
    if active and period:
        seconds = (period.period_end - datetime.utcnow()).total_seconds()
        days_left = max(1, math.ceil(seconds / 86400)) if seconds > 0 else 0
    else:
        days_left = 0
    meta = plan_limits(MEMBERSHIP_PRODUCT)
    return {
        "active": active,
        "status": membership.status if active else ("expired" if membership.status == "active" else membership.status),
        "id": membership.id,
        "started_at": _iso(membership.started_at),
        "period_start": _iso(period.period_start if period else membership.current_period_start),
        "period_end": _iso(period.period_end if period else membership.current_period_end),
        "days_remaining": days_left,
        "quota_limit": limit,
        "quota_used": used,
        "quota_remaining": max(0, limit - used),
        "vpn_included": bool(meta.get("vpn_included", True)),
        "support_included": bool(meta.get("support_included", True)),
        "updates_included": bool(meta.get("updates_included", True)),
        "courses_included": bool(meta.get("courses_included", True)),
    }


def billing_status(
    db: Session, *, phone: str | None = None, org_id: str | None = None
) -> dict[str, Any]:
    stored, licence, membership = resolve_customer(db, phone=phone, org_id=org_id)
    lic = license_state(db, stored) if stored else license_state(db, "")
    mem = membership_state(db, membership)
    active = bool(mem.get("active"))
    return {
        "phone": stored,
        "license": lic,
        "membership": mem,
        "entitlements": {
            "software": bool(lic.get("active")),
            "membership": active,
            "ai_server": {
                "active": active and int(mem.get("quota_remaining") or 0) > 0,
                "quota_limit": int(mem.get("quota_limit") or 0),
                "quota_used": int(mem.get("quota_used") or 0),
                "quota_remaining": int(mem.get("quota_remaining") or 0),
                "period_start": mem.get("period_start"),
                "period_end": mem.get("period_end"),
            },
            "vpn": bool(active and mem.get("vpn_included")),
            "support": bool(active and mem.get("support_included")),
            "updates": bool(active and mem.get("updates_included")),
            "courses": bool(active and mem.get("courses_included")),
            "byok": True,
        },
    }


def _paid_server_ai_state(db: Session, membership: CustomerMembership | None) -> dict[str, Any] | None:
    if membership is None:
        return None
    state = membership_state(db, membership)
    if not state.get("active"):
        return None
    if int(state.get("quota_used") or 0) >= int(state.get("quota_limit") or DEFAULT_AI_QUOTA):
        raise HTTPException(
            status_code=402,
            detail="سهمیه مکالمات هوش مصنوعی این دوره عضویت تمام شده است — در دوره بعدی بازنشانی می‌شود یا از BYOK استفاده کنید",
        )
    return state


def require_server_ai(
    db: Session, *, phone: str | None = None, org_id: str | None = None
) -> dict[str, Any]:
    stored, _licence, membership = resolve_customer(db, phone=phone, org_id=org_id)
    if membership is None:
        raise HTTPException(
            status_code=402,
            detail="عضویت ماهانه فعال نیست — برای Server AI عضویت ماهانه را فعال کنید یا از BYOK استفاده کنید",
        )
    state = membership_state(db, membership)
    if not state.get("active"):
        raise HTTPException(
            status_code=402,
            detail="عضویت ماهانه منقضی شده است — برای ادامه Server AI عضویت را تمدید کنید یا از BYOK استفاده کنید",
        )
    if int(state.get("quota_used") or 0) >= int(state.get("quota_limit") or DEFAULT_AI_QUOTA):
        raise HTTPException(
            status_code=402,
            detail="سهمیه مکالمات هوش مصنوعی این دوره عضویت تمام شده است — در دوره بعدی بازنشانی می‌شود یا از BYOK استفاده کنید",
        )
    return {**state, "customer_phone": stored}


def web_billing_status(
    db: Session,
    *,
    phone: str | None = None,
    org_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Paid billing status plus server-side web trial state (never used by desktop router)."""
    base = billing_status(db, phone=phone, org_id=org_id)
    from app.services import trial

    tstatus = trial.trial_status(
        db, phone=base.get("phone"), user_id=user_id, org_id=org_id
    )
    tstate = tstatus.get("trial") or {}
    trial_active = bool(tstate.get("active"))
    trial_services = tstate.get("services") or {}
    paid = base.get("entitlements") or {}
    paid_membership = bool(paid.get("membership"))
    paid_ai = dict(paid.get("ai_server") or {})
    if trial_active and not paid_membership:
        web_ai = {
            "active": bool(trial_services.get("server_ai")),
            "quota_limit": int(tstate.get("quota_limit") or 0),
            "quota_used": int(tstate.get("quota_used") or 0),
            "quota_remaining": int(tstate.get("quota_remaining") or 0),
            "period_start": tstate.get("started_at"),
            "period_end": tstate.get("ends_at"),
            "source": "trial",
        }
        source = "trial"
    else:
        web_ai = {**paid_ai, "source": "membership" if paid_membership else "none"}
        source = "membership" if paid_membership else "none"
    base["trial"] = tstatus
    base["web_entitlements"] = {
        "software": bool(paid.get("software")),
        "membership": bool(paid_membership or trial_active),
        "trial": trial_active,
        "ai_server": web_ai,
        "ai_server_membership": {**paid_ai, "source": "membership" if paid_membership else "none"},
        "vpn": bool(paid.get("vpn")),
        "support": bool(
            paid.get("support") or (trial_active and trial_services.get("support"))
        ),
        "updates": bool(paid.get("updates")),
        "courses": bool(
            paid.get("courses") or (trial_active and trial_services.get("courses"))
        ),
        "byok": True,
        "source": source,
    }
    return base


def require_web_server_ai(
    db: Session,
    *,
    phone: str | None = None,
    org_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Server AI gate for web: active paid membership first, otherwise active web trial.

    Desktop router calls require_server_ai (paid-only) instead and never reaches this path.
    """
    stored, _licence, membership = resolve_customer(db, phone=phone, org_id=org_id)
    paid = _paid_server_ai_state(db, membership)
    if paid is not None:
        return {
            **paid,
            "source": "membership",
            "membership_id": paid.get("id"),
            "trial_id": None,
            "customer_phone": stored,
        }

    from app.services import trial

    row = trial.get_trial(db, phone=stored, user_id=user_id, org_id=org_id)
    if row is not None:
        state = trial.trial_state(db, row)
        if state.get("active"):
            if int(state.get("quota_used") or 0) >= int(state.get("quota_limit") or 0):
                raise HTTPException(
                    status_code=402,
                    detail="سهمیه مکالمات هوش مصنوعی دوره آزمایشی تمام شده است — برای ادامه عضویت ماهانه را تهیه کنید یا از BYOK استفاده کنید",
                )
            return {
                **state,
                "source": "trial",
                "membership_id": None,
                "trial_id": row.id,
                "customer_phone": stored,
            }
        if row.status == "expired":
            detail = "دوره آزمایشی ۲۴ ساعته به پایان رسیده است — برای ادامه خدمات عضویت ماهانه را تهیه کنید یا از BYOK استفاده کنید"
        else:
            detail = "عضویت ماهانه فعال نیست — برای Server AI عضویت ماهانه را تهیه کنید یا از BYOK استفاده کنید"
    elif membership is not None:
        detail = "عضویت ماهانه منقضی شده است — برای ادامه Server AI عضویت را تمدید کنید یا از BYOK استفاده کنید"
    else:
        detail = "عضویت ماهانه فعال نیست — می‌توانید دوره آزمایشی ۲۴ ساعته را در نسخه وب شروع کنید یا از BYOK استفاده کنید"
    raise HTTPException(status_code=402, detail=detail)


def apply_purchased_product(
    db: Session,
    *,
    phone: str,
    holder: str = "",
    org_id: str | None = None,
    user_id: str | None = None,
    plan: str,
    payment_id: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    from app.plans import plan_limits

    meta = plan_limits(plan)
    product_type = str(meta.get("product_type") or "legacy").strip().lower()
    if product_type == "software":
        row = grant_software_license(
            db,
            phone=phone,
            holder=holder,
            org_id=org_id,
            payment_id=payment_id,
            note=note,
        )
        return {"product_type": "software", "license_id": row.id}
    if product_type == "membership":
        months = 1
        row = grant_membership(
            db,
            phone=phone,
            holder=holder,
            org_id=org_id,
            user_id=user_id,
            months=months,
            payment_id=payment_id,
            note=note,
        )
        return {"product_type": "membership", "membership_id": row.id, "months": months}
    raise HTTPException(status_code=400, detail="محصول نامعتبر است")
