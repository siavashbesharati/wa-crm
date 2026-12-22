from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, get_auth, require_roles
from app.models import MemberRole, Membership, User
from app.plans import list_plans_public, plan_exists, plan_limits
from app.schemas import (
    InviteIn,
    MemberOut,
    OrgOut,
    PlanUpdateIn,
)
from app.services.user_profile import avatar_url, user_display_name

router = APIRouter(prefix="/orgs", tags=["orgs"])


def _org_out(org) -> OrgOut:
    from app.services.payment_flow import subscription_days_left

    exp = getattr(org, "plan_expires_at", None)
    return OrgOut(
        id=org.id,
        name=org.name,
        plan=org.plan,
        limits=plan_limits(org.plan),
        onboarding_step=getattr(org, "onboarding_step", None) or "done",
        industry=getattr(org, "industry", "") or "",
        city=getattr(org, "city", "") or "",
        plan_expires_at=exp.isoformat() if exp else None,
        days_remaining=subscription_days_left(org),
        plan_label=str(plan_limits(org.plan).get("label") or org.plan),
    )


def _step(org) -> str:
    return getattr(org, "onboarding_step", None) or "done"


@router.get("/current", response_model=OrgOut)
def current_org(auth: AuthContext = Depends(get_auth)):
    return _org_out(auth.org)


@router.get("/plans")
def public_plans():
    return {"plans": list_plans_public()}


@router.get("/members", response_model=list[MemberOut])
def list_members(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    rows = (
        db.query(Membership, User)
        .join(User, User.id == Membership.user_id)
        .filter(Membership.org_id == auth.org.id)
        .all()
    )
    return [
        MemberOut(
            id=m.id,
            user_id=u.id,
            phone=u.phone,
            display_name=user_display_name(u),
            role=m.role.value,
            avatar_url=avatar_url(u),
        )
        for m, u in rows
    ]


@router.post("/members", response_model=MemberOut)
def invite_member(
    body: InviteIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    limits = plan_limits(auth.org.plan)
    seat_count = db.query(Membership).filter(Membership.org_id == auth.org.id).count()
    if seat_count >= limits["max_seats"]:
        raise HTTPException(status_code=402, detail="سقف تعداد کاربران پلن پر شده است")

    phone = "".join(ch for ch in body.phone if ch.isdigit() or ch == "+")
    try:
        role = MemberRole(body.role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="نقش نامعتبر است") from exc

    user = db.query(User).filter(User.phone == phone).first()
    if not user:
        # Don't seed the display name with the phone; the member sets it in preferences.
        user = User(phone=phone, display_name=(body.display_name or "").strip())
        db.add(user)
        db.flush()

    existing = (
        db.query(Membership)
        .filter(Membership.org_id == auth.org.id, Membership.user_id == user.id)
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="کاربر از قبل عضو است")

    membership = Membership(org_id=auth.org.id, user_id=user.id, role=role)
    db.add(membership)
    db.commit()
    db.refresh(membership)
    return MemberOut(
        id=membership.id,
        user_id=user.id,
        phone=user.phone,
        display_name=user_display_name(user),
        role=membership.role.value,
        avatar_url=avatar_url(user),
    )


@router.patch("/plan", response_model=OrgOut)
def update_plan(
    body: PlanUpdateIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner)),
    db: Session = Depends(get_db),
):
    """Free starter switch only — paid plans go through /payments/start."""
    if not plan_exists(body.plan):
        raise HTTPException(status_code=400, detail="پلن نامعتبر است")
    price = int(plan_limits(body.plan).get("price_irr") or 0)
    if price > 0:
        raise HTTPException(
            status_code=400,
            detail="برای ارتقا یا تمدید پلن پولی از صفحه اشتراک (/billing) و پرداخت استفاده کنید",
        )
    from app.services.payment_flow import extend_subscription

    auth.org.plan = body.plan
    extend_subscription(auth.org, plan=body.plan)
    db.add(auth.org)
    db.commit()
    return _org_out(auth.org)
