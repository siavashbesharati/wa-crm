"""Super-admin affiliate management: rates, referred customers, commissions, payouts."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import SuperAuthContext, get_super_auth
from app.models import (
    AffiliateProfile,
    AffiliatePayout,
    Membership,
    Organization,
    ReferralCommission,
    User,
)
from app.services import affiliate

router = APIRouter(prefix="/admin/affiliates", tags=["admin-affiliates"])

MAX_PERCENT = 90.0


class AffiliatePatchIn(BaseModel):
    commission_percent: float | None = None
    is_active: bool | None = None
    payout_note: str | None = None


class PayoutIn(BaseModel):
    amount_irr: int
    note: str = ""


class SettingsIn(BaseModel):
    default_percent: float
    window_days: int


def _profile_user(db: Session, user_id: str) -> tuple[User, AffiliateProfile]:
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="کاربر یافت نشد")
    return user, affiliate.ensure_profile(db, user)


def _affiliate_item(db: Session, user: User, profile: AffiliateProfile | None) -> dict:
    profile = profile or (
        db.query(AffiliateProfile).filter(AffiliateProfile.user_id == user.id).first()
    )
    conf = affiliate.settings_for(db)
    override = (
        float(profile.commission_percent)
        if profile and profile.commission_percent is not None
        else None
    )
    stats = affiliate.affiliate_stats(db, user.id)
    return {
        "user_id": user.id,
        "phone": affiliate.mask_phone(user.phone),
        "display_name": user.display_name or "",
        "referral_code": user.referral_code or "",
        "commission_percent_override": override,
        "commission_percent": (
            override if override is not None else float(conf["default_percent"])
        ),
        "is_active": bool(profile.is_active) if profile else True,
        "payout_note": profile.payout_note if profile else "",
        "created_at": user.created_at.isoformat() if user.created_at else None,
        **stats,
    }


@router.get("")
def list_affiliates(
    q: str = "",
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    auth: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    query = db.query(User).filter(
        or_(
            User.id.in_(db.query(AffiliateProfile.user_id)),
            User.id.in_(
                db.query(User.referred_by_user_id)
                .filter(User.referred_by_user_id.isnot(None))
                .distinct()
            ),
        )
    )
    clean = (q or "").strip()
    if clean:
        like = f"%{clean}%"
        query = query.filter(
            or_(
                User.phone.ilike(like),
                User.display_name.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                User.referral_code.ilike(like),
            )
        )
    users = query.order_by(User.created_at.desc()).offset(offset).limit(limit).all()
    profiles = {
        p.user_id: p
        for p in db.query(AffiliateProfile)
        .filter(AffiliateProfile.user_id.in_([u.id for u in users]))
        .all()
    }
    return {
        "items": [
            _affiliate_item(db, u, profiles.get(u.id)) for u in users
        ],
        "total": query.count(),
    }


@router.get("/settings")
def get_settings(auth: SuperAuthContext = Depends(get_super_auth), db: Session = Depends(get_db)):
    return affiliate.settings_for(db)


@router.put("/settings")
def put_settings(
    body: SettingsIn,
    auth: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    conf = affiliate.save_settings(
        db, default_percent=body.default_percent, window_days=body.window_days
    )
    db.commit()
    return conf


@router.patch("/{user_id}")
def patch_affiliate(
    user_id: str,
    body: AffiliatePatchIn,
    auth: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    user, profile = _profile_user(db, user_id)
    if body.commission_percent is not None and not (
        0 <= float(body.commission_percent) <= MAX_PERCENT
    ):
        raise HTTPException(status_code=400, detail="درصد کمیسیون باید بین ۰ تا ۹۰ باشد")
    if body.commission_percent is not None:
        profile.commission_percent = float(body.commission_percent)
    if body.is_active is not None:
        profile.is_active = bool(body.is_active)
    if body.payout_note is not None:
        profile.payout_note = str(body.payout_note)[:2000]
    profile.updated_at = datetime.utcnow()
    db.add(profile)
    db.commit()
    return _affiliate_item(db, user, profile)


@router.get("/{user_id}/commissions")
def affiliate_commissions(
    user_id: str,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    auth: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    _profile_user(db, user_id)
    rows = (
        db.query(ReferralCommission)
        .filter(ReferralCommission.affiliate_user_id == user_id)
        .order_by(ReferralCommission.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    items = []
    for row in rows:
        referred = db.get(User, row.referred_user_id)
        items.append(
            {
                "id": row.id,
                "payment_id": row.payment_id,
                "payment_amount_irr": int(row.payment_amount_irr or 0),
                "percent": float(row.percent or 0),
                "commission_irr": int(row.commission_irr or 0),
                "status": row.status,
                "payout_id": row.payout_id or None,
                "referred_phone": referred.phone if referred else "",
                "referred_name": (referred.display_name or "") if referred else "",
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return {"items": items}


@router.get("/{user_id}/referred")
def affiliate_referred(
    user_id: str,
    auth: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    _profile_user(db, user_id)
    users = (
        db.query(User)
        .filter(User.referred_by_user_id == user_id)
        .order_by(User.created_at.desc())
        .all()
    )
    items = []
    for u in users:
        orgs = (
            db.query(Organization)
            .join(Membership, Membership.org_id == Organization.id)
            .filter(Membership.user_id == u.id)
            .all()
        )
        items.append(
            {
                "user_id": u.id,
                "phone": u.phone,
                "display_name": u.display_name or "",
                "created_at": u.created_at.isoformat() if u.created_at else None,
                "orgs": [
                    {
                        "id": o.id,
                        "name": o.name,
                        "plan": o.plan,
                        "plan_expires_at": o.plan_expires_at.isoformat()
                        if o.plan_expires_at
                        else None,
                    }
                    for o in orgs
                ],
            }
        )
    return {"items": items}


@router.get("/{user_id}/payouts")
def affiliate_payouts(
    user_id: str,
    auth: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    _profile_user(db, user_id)
    rows = (
        db.query(AffiliatePayout)
        .filter(AffiliatePayout.affiliate_user_id == user_id)
        .order_by(AffiliatePayout.paid_at.desc())
        .all()
    )
    return {
        "items": [
            {
                "id": row.id,
                "amount_irr": int(row.amount_irr or 0),
                "note": row.note or "",
                "paid_at": row.paid_at.isoformat() if row.paid_at else None,
                "created_by_user_id": row.created_by_user_id,
            }
            for row in rows
        ]
    }


@router.post("/{user_id}/payouts")
def create_payout(
    user_id: str,
    body: PayoutIn,
    auth: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    _profile_user(db, user_id)
    amount = int(body.amount_irr or 0)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="مبلغ تسویه باید بیشتر از صفر باشد")
    stats = affiliate.affiliate_stats(db, user_id)
    if amount > int(stats["payable_irr"]):
        raise HTTPException(
            status_code=400,
            detail="مبلغ تسویه بیشتر از موجودی قابل پرداخت است",
        )
    payout = AffiliatePayout(
        affiliate_user_id=user_id,
        amount_irr=amount,
        note=str(body.note or "")[:1000],
        created_by_user_id=auth.user.id,
    )
    db.add(payout)
    db.flush()
    remaining = amount
    for row in (
        db.query(ReferralCommission)
        .filter(ReferralCommission.affiliate_user_id == user_id, ReferralCommission.status == "pending")
        .order_by(ReferralCommission.created_at.asc())
        .all()
    ):
        if remaining <= 0:
            break
        row.status = "paid"
        row.payout_id = payout.id
        remaining -= int(row.commission_irr or 0)
        db.add(row)
    db.commit()
    after = affiliate.affiliate_stats(db, user_id)
    return {
        "payout_id": payout.id,
        "amount_irr": amount,
        "remaining_payable_irr": int(after["payable_irr"]),
    }
