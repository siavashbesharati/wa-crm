"""Business-panel affiliate endpoints: the user's own referral link and commissions."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, get_auth
from app.models import ReferralCommission
from app.services import affiliate

router = APIRouter(prefix="/affiliate", tags=["affiliate"])


@router.get("/me")
def my_affiliate(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    user = auth.user
    code = affiliate.ensure_referral_code(db, user)
    profile = affiliate.ensure_profile(db, user)
    db.commit()
    conf = affiliate.settings_for(db)
    override = (
        float(profile.commission_percent) if profile.commission_percent is not None else None
    )
    percent = override if override is not None else float(conf["default_percent"])
    return {
        "referral_code": code,
        "referral_url": f"{affiliate.REFERRAL_URL_BASE}{code}" if code else "",
        "commission_percent": percent,
        "commission_percent_override": override,
        "is_active": bool(profile.is_active),
        "window_days": int(conf["window_days"]),
        "stats": affiliate.affiliate_stats(db, user.id),
    }


@router.get("/me/commissions")
def my_commissions(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(ReferralCommission)
        .filter(ReferralCommission.affiliate_user_id == auth.user.id)
        .order_by(ReferralCommission.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    items = []
    for row in rows:
        items.append(
            {
                "id": row.id,
                "payment_amount_irr": int(row.payment_amount_irr or 0),
                "percent": float(row.percent or 0),
                "commission_irr": int(row.commission_irr or 0),
                "status": row.status,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return {"items": items}
