from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import AuthContext, get_auth
from app.models import (
    AiPolicy,
    MemberRole,
    Membership,
    Organization,
    PlatformSetting,
    User,
)
from app.plans import plan_limits
from app.schemas import (
    LogoutIn,
    OtpRequestIn,
    OtpVerifyIn,
    TokenOut,
    TokenRefreshIn,
    UserProfileIn,
)
from app.services import affiliate, router_client
from app.services.otp import consume_otp, issue_otp, request_ip
from app.services.phone import phone_aliases, require_ir_mobile
from app.services.security import (
    create_access_token,
    create_refresh_token,
    get_membership,
    revoke_refresh_token,
    verify_refresh_token,
)
from app.services.user_profile import user_payload

router = APIRouter(prefix="/auth", tags=["auth"])
settings = get_settings()

AI_DEFAULTS_KEY = "ai_defaults"

AVATAR_MIMES = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
}
MAX_AVATAR_BYTES = 2 * 1024 * 1024


def _find_user_by_phone(db: Session, phone: str) -> User | None:
    aliases = phone_aliases(phone)
    if not aliases:
        return None
    return db.query(User).filter(User.phone.in_(aliases)).first()


def _ai_defaults(db: Session) -> dict:
    row = db.get(PlatformSetting, AI_DEFAULTS_KEY)
    base = {"auto_send_default": False, "default_min_confidence": 0.55}
    if row and isinstance(row.value, dict):
        base.update(row.value)
    return base


def _org_step(org: Organization) -> str:
    return getattr(org, "onboarding_step", None) or "done"


def _create_business_for_user(db: Session, user: User) -> tuple[Organization, Membership]:
    """The business half of signup, for a phone the OTP has already proven.

    Rows are written parent-first because the link between them is a hand-set id, not a
    relationship: with no dependency edge, SQLAlchemy orders a single flush by set iteration,
    which silently inserts a membership before its organization on Postgres.
    """
    defaults = _ai_defaults(db)
    org = Organization(
        name="کسب‌وکار جدید",
        plan="starter",
        status="active",
        onboarding_step="profile",
    )
    db.add(org)
    db.flush()
    membership = Membership(org_id=org.id, user_id=user.id, role=MemberRole.owner)
    db.add(membership)
    db.add(
        AiPolicy(
            org_id=org.id,
            auto_send_enabled=bool(defaults.get("auto_send_default")),
            min_confidence=float(defaults.get("default_min_confidence") or 0.55),
        )
    )
    # Channel accounts are created explicitly from the Channels page, so new orgs start empty.
    return org, membership


def _create_draft_business(db: Session, phone: str) -> tuple[User, Organization, Membership]:
    """Phone-only signup: draft org; profile completed in wizard."""
    user = User(phone=phone, display_name="")
    db.add(user)
    db.flush()
    org, membership = _create_business_for_user(db, user)
    return user, org, membership


def _token_out(
    db: Session,
    user: User,
    org: Organization,
    membership: Membership,
    *,
    is_new: bool = False,
    is_demo: bool = False,
) -> TokenOut:
    access = create_access_token(user.id, org.id, membership.role.value, scope="org")
    refresh = create_refresh_token(db, user.id)
    return TokenOut(
        access_token=access,
        refresh_token=refresh,
        user_id=user.id,
        org_id=org.id,
        role=membership.role.value,
        is_new=is_new,
        onboarding_step=_org_step(org),
        is_demo=is_demo,
    )


@router.post("/otp/request")
def request_otp(body: OtpRequestIn, request: Request, db: Session = Depends(get_db)):
    """Unified phone OTP — works for both existing and new numbers.

    Desktop edition forwards the request to the hosted router (bidar-app.ir) so the
    SMS.ir key stays on the server; the hosted edition sends it directly.
    """
    phone = require_ir_mobile(body.phone)
    if settings.is_desktop:
        router_client.otp_request(phone)
        return {
            "ok": True,
            "exists": True,
            "message": "کد تأیید پیامک شد",
        }

    existing = _find_user_by_phone(db, phone)
    issue_otp(db, phone, client_ip=request_ip(request))
    return {
        "ok": True,
        "exists": bool(existing),
        "message": "کد تأیید پیامک شد",
    }


@router.post("/otp/verify", response_model=TokenOut)
def verify_otp(body: OtpVerifyIn, db: Session = Depends(get_db)):
    """If phone exists → login. If not → create draft business + start wizard."""
    phone = require_ir_mobile(body.phone)

    if settings.is_desktop:
        data = router_client.otp_verify(phone, body.code.strip())
        router_client.save_router_session(
            db,
            token=str(data.get("router_token") or ""),
            phone=str(data.get("phone") or phone),
        )
        from app.services.local_identity import ensure_local_owner

        user, org, mship = ensure_local_owner(db, phone=phone)
        if getattr(org, "status", "active") == "suspended":
            raise HTTPException(status_code=403, detail="این کسب‌وکار موقتاً غیرفعال است")
        # Ask the router about this number now, on its own thread, instead of waiting for the
        # half-hour tick. A login must never fail because the answer is slow.
        from app.services import entitlement_keeper

        entitlement_keeper.kick()
        return _token_out(db, user, org, mship, is_new=False)

    consume_otp(db, phone, body.code)

    user = _find_user_by_phone(db, phone)

    if user:
        if user.phone != phone:
            user.phone = phone
            db.add(user)
        # Oldest first: a phone that was migrated between businesses keeps the one it started in.
        for membership in (
            db.query(Membership)
            .filter(Membership.user_id == user.id)
            .order_by(Membership.created_at.asc())
            .all()
        ):
            org = db.get(Organization, membership.org_id)
            if not org:
                continue
            if getattr(org, "status", "active") == "suspended":
                raise HTTPException(status_code=403, detail="این کسب‌وکار موقتاً غیرفعال است")
            db.commit()
            return _token_out(db, user, org, membership, is_new=False)

    # Upsert: no user at all, or a user with no live business. A row in `users` without a membership
    # is what a signup interrupted between the OTP and the wizard leaves behind — and refusing it
    # with 404 "برای این شماره کسب‌وکاری تعریف نشده است" strands a number that has already proven
    # itself with an SMS code, which is the one thing login must never do.
    if user is not None and getattr(user, "is_platform_admin", False):
        raise HTTPException(
            status_code=400,
            detail="این شماره برای سوپر ادمین است. از /super وارد شوید.",
        )
    if user is None:
        user, org, membership = _create_draft_business(db, phone)
    else:
        org, membership = _create_business_for_user(db, user)
    # Referral attribution + the new user's own shareable code (is_new only).
    affiliate.resolve_referral(db, body.referral_code, user)
    affiliate.ensure_referral_code(db, user)
    db.commit()
    return _token_out(db, user, org, membership, is_new=True)


@router.post("/demo/login", response_model=TokenOut)
def demo_login(
    db: Session = Depends(get_db),
    variant: str = Query("default", pattern="^(default|travel)$"),
):
    """Sales / showcase login — bypasses OTP and seeds a fully-populated demo
    business on first call. Disabled in production unless DEMO_ENABLED=True.
    variant=travel opens the travel-agency demo org instead of the default one.
    """
    if not settings.demo_enabled:
        raise HTTPException(status_code=404, detail="دمو در دسترس نیست")

    if variant == "travel":
        # Idempotently seed the travel demo org on first call
        try:
            from scripts.seed_demo_travel import seed as _seed_travel  # type: ignore

            _seed_travel()
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger("auth").warning("seed_demo_travel failed: %s", exc)
        org = (
            db.query(Organization)
            .filter(Organization.name == settings.travel_demo_org_name)
            .first()
        )
        if not org:
            raise HTTPException(
                status_code=503,
                detail="دموی آژانس مسافرتی آماده نیست — seed_demo_travel.py را اجرا کنید",
            )
        membership = (
            db.query(Membership)
            .filter(Membership.org_id == org.id, Membership.role == MemberRole.owner)
            .order_by(Membership.created_at.asc())
            .first()
        )
        if not membership:
            raise HTTPException(status_code=503, detail="مالک ارگ دمو پیدا نشد")
        owner = db.get(User, membership.user_id)
        if getattr(org, "status", "active") == "suspended":
            raise HTTPException(status_code=403, detail="این کسب‌وکار موقتاً غیرفعال است")
        return _token_out(db, owner, org, membership, is_new=False, is_demo=True)

    # Idempotently seed the demo org on first call (seed() uses its own session)
    try:
        from scripts.seed_demo_full import seed as _seed_demo  # type: ignore

        _seed_demo()
    except Exception as exc:  # noqa: BLE001
        # If the seed script can't run (e.g. packaged build), we fall through
        # and expect the org to already exist in the database.
        import logging
        logging.getLogger("auth").warning("seed_demo_full failed: %s", exc)

    # Always re-load everything in THIS session (the seed() closes its own).
    org = (
        db.query(Organization)
        .filter(Organization.name == settings.demo_org_name)
        .first()
    )
    if not org:
        raise HTTPException(
            status_code=503,
            detail="سرویس دمو آماده نیست — لطفاً seed_demo_full.py را اجرا کنید",
        )

    owner = db.query(User).filter(User.phone == settings.demo_owner_phone).first()
    if not owner:
        owner = User(phone=settings.demo_owner_phone, display_name=settings.demo_owner_name)
        db.add(owner)
        db.flush()
        mship = Membership(org_id=org.id, user_id=owner.id, role=MemberRole.owner)
        db.add(mship)
        db.commit()
        db.refresh(mship)
    else:
        mship = (
            db.query(Membership)
            .filter(Membership.user_id == owner.id, Membership.org_id == org.id)
            .first()
        )
        if not mship:
            mship = Membership(org_id=org.id, user_id=owner.id, role=MemberRole.owner)
            db.add(mship)
            db.commit()
            db.refresh(mship)

    if getattr(org, "status", "active") == "suspended":
        raise HTTPException(status_code=403, detail="این کسب‌وکار موقتاً غیرفعال است")

    return _token_out(db, owner, org, mship, is_new=False, is_demo=True)


@router.get("/demo/status")
def demo_status():
    """Public probe used by the login page to know whether to show the demo button."""
    return {
        "enabled": bool(settings.demo_enabled),
        "org_name": settings.demo_org_name,
        "variants": [
            {"key": "default", "org_name": settings.demo_org_name},
            {"key": "travel", "org_name": settings.travel_demo_org_name},
        ],
    }


@router.post("/refresh", response_model=TokenOut)
def refresh_session(body: TokenRefreshIn, db: Session = Depends(get_db)):
    """Issue a new access token from a valid refresh token."""
    try:
        user = verify_refresh_token(db, body.refresh_token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    org_id = (body.org_id or "").strip()
    membership = get_membership(db, user.id, org_id) if org_id else None
    if not membership:
        membership = (
            db.query(Membership)
            .filter(Membership.user_id == user.id)
            .order_by(Membership.created_at.asc())
            .first()
        )
    if not membership:
        raise HTTPException(status_code=404, detail="عضویت سازمان یافت نشد")

    org = db.get(Organization, membership.org_id)
    if not org:
        raise HTTPException(status_code=404, detail="سازمان یافت نشد")
    if getattr(org, "status", "active") == "suspended":
        raise HTTPException(status_code=403, detail="این کسب‌وکار موقتاً غیرفعال است")

    role = membership.role.value
    revoke_refresh_token(db, body.refresh_token)
    access = create_access_token(
        user.id,
        org.id,
        role,
        scope="org",
        access_minutes=settings.jwt_access_minutes,
    )
    refresh = create_refresh_token(db, user.id)
    db.commit()
    return TokenOut(
        access_token=access,
        refresh_token=refresh,
        user_id=user.id,
        org_id=org.id,
        role=role,
        is_new=False,
        onboarding_step=_org_step(org),
        is_demo=False,
    )


@router.post("/logout")
def logout(body: LogoutIn, db: Session = Depends(get_db)):
    """Revoke refresh token so the client session cannot be renewed."""
    revoke_refresh_token(db, body.refresh_token)
    if settings.is_desktop:
        old = router_client.clear_router_session(db)
        if old:
            router_client.logout(old)
    db.commit()
    return {"ok": True}


@router.get("/me")
def me(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    from app.services import membership_billing
    from app.services.payment_flow import subscription_days_left

    exp = getattr(auth.org, "plan_expires_at", None)
    billing = membership_billing.web_billing_status(
        db,
        phone=getattr(auth.user, "phone", None),
        org_id=auth.org.id,
        user_id=auth.user.id,
    )
    mem = billing.get("membership") or {}
    trial_info = billing.get("trial") or {}
    trial_state = trial_info.get("trial") or {}
    web_ent = billing.get("web_entitlements") or {}
    web_ai = web_ent.get("ai_server") or {}
    return {
        "user": user_payload(auth.user),
        "org": {
            "id": auth.org.id,
            "name": auth.org.name,
            "plan": auth.org.plan,
            "plan_label": plan_limits(auth.org.plan).get("label") or auth.org.plan,
            "limits": plan_limits(auth.org.plan),
            "onboarding_step": _org_step(auth.org),
            "industry": getattr(auth.org, "industry", "") or "",
            "city": getattr(auth.org, "city", "") or "",
            "status": getattr(auth.org, "status", "active") or "active",
            "plan_expires_at": exp.isoformat() if exp else None,
            "days_remaining": subscription_days_left(auth.org),
            "license_active": bool((billing.get("license") or {}).get("active")),
            "membership_active": bool(mem.get("active")),
            "membership_status": str(mem.get("status") or "none"),
            "membership_period_end": mem.get("period_end"),
            "membership_days_remaining": int(mem.get("days_remaining") or 0),
            "trial_active": bool(trial_state.get("active")),
            "trial_status": str(trial_state.get("status") or "none"),
            "trial_eligible": bool(trial_info.get("eligible")),
            "trial_can_start": bool(trial_info.get("can_start")),
            "trial_started_at": trial_state.get("started_at"),
            "trial_ends_at": trial_state.get("ends_at"),
            "trial_remaining_seconds": int(trial_state.get("remaining_seconds") or 0),
            "ai_quota_limit": int(web_ai.get("quota_limit") or 0),
            "ai_quota_used": int(web_ai.get("quota_used") or 0),
            "ai_quota_remaining": int(web_ai.get("quota_remaining") or 0),
            "ai_server_active": bool(web_ai.get("active")),
            "ai_server_source": str(web_ai.get("source") or "none"),
        },
        "billing": billing,
        "role": auth.role.value,
        "onboarding_step": _org_step(auth.org),
        # Only owners must finish wizard; invited operators can use the CRM
        "needs_onboarding": _org_step(auth.org) != "done"
        and auth.role == MemberRole.owner,
    }


@router.patch("/me")
def update_me(
    body: UserProfileIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    user = auth.user
    data = body.model_dump(exclude_unset=True)

    if "first_name" in data:
        user.first_name = str(data["first_name"] or "").strip()[:80]
    if "last_name" in data:
        user.last_name = str(data["last_name"] or "").strip()[:80]
    if "email" in data:
        email = str(data["email"] or "").strip()[:200]
        if email:
            local, _, domain = email.partition("@")
            if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
                raise HTTPException(status_code=400, detail="ایمیل نامعتبر است")
        user.email = email
    if "birthdate" in data:
        user.birthdate = data["birthdate"]
    if "job_title" in data:
        user.job_title = str(data["job_title"] or "").strip()[:120]
    if "bio" in data:
        user.bio = str(data["bio"] or "").strip()[:1000]

    explicit = str(data.get("display_name") or "").strip()
    phone = (user.phone or "").strip()
    if explicit and explicit != phone:
        user.display_name = explicit[:120]
    elif "first_name" in data or "last_name" in data:
        combo = f"{user.first_name} {user.last_name}".strip()
        if combo:
            user.display_name = combo[:120]

    user.updated_at = datetime.utcnow()
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"user": user_payload(user)}


@router.post("/me/avatar")
async def upload_avatar(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    mime = (file.content_type or "").split(";")[0].strip().lower()
    if mime not in AVATAR_MIMES:
        raise HTTPException(status_code=400, detail="فقط تصویر PNG، JPG، WebP یا GIF مجاز است")
    content = await file.read(MAX_AVATAR_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="فایل خالی است")
    if len(content) > MAX_AVATAR_BYTES:
        raise HTTPException(status_code=413, detail="حجم تصویر بیش از ۲ مگابایت است")

    user = auth.user
    user.avatar_data = content
    user.avatar_mime = mime
    user.avatar_updated_at = datetime.utcnow()
    user.updated_at = datetime.utcnow()
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"user": user_payload(user)}


@router.delete("/me/avatar")
def delete_avatar(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    user = auth.user
    user.avatar_data = None
    user.avatar_mime = ""
    user.avatar_updated_at = None
    user.updated_at = datetime.utcnow()
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"user": user_payload(user)}
