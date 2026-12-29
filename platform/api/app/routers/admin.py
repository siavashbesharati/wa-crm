"""Platform super-admin API — manage businesses, global AI defaults, system."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import Base, get_db
from app.deps import SuperAuthContext, get_super_auth
from app.plans import ensure_default_plans, list_plans_admin, plan_exists, plan_limits, row_to_meta
from app.schemas import LogoutIn, OtpRequestIn, OtpVerifyIn, TokenOut, TokenRefreshIn
from app.services.otp import consume_otp, issue_otp, request_ip
from app.services import audit
from app.services.sms import normalize_mobile_for_sms_ir
from app.services.phone import normalize_phone_for_storage, phone_aliases
from app.services.security import (
    create_access_token,
    create_platform_access_token,
    create_refresh_token,
    revoke_refresh_token,
    verify_refresh_token,
)
from app.models import (
    AiPolicy,
    AuditEvent,
    ChannelAccount,
    CustomerMembership,
    Lead,
    Licence,
    MemberRole,
    Membership,
    MembershipPeriod,
    Organization,
    Payment,
    PlatformSetting,
    PricingPlan,
    SmsTemplate,
    User,
)

logger = logging.getLogger("admin")
router = APIRouter(prefix="/admin", tags=["admin"])
settings = get_settings()

AI_DEFAULTS_KEY = "ai_defaults"


def _normalize_phone(phone: str) -> str:
    n = normalize_phone_for_storage(phone)
    return n or "".join(ch for ch in (phone or "") if ch.isdigit() or ch == "+")


def _phones_match(a: str, b: str) -> bool:
    try:
        return normalize_mobile_for_sms_ir(a) == normalize_mobile_for_sms_ir(b)
    except HTTPException:
        return _normalize_phone(a) == _normalize_phone(b)


def _find_user_by_phone(db: Session, phone: str) -> User | None:
    aliases = phone_aliases(phone)
    if not aliases:
        return None
    return db.query(User).filter(User.phone.in_(aliases)).first()


def _ensure_platform_admin(db: Session) -> User:
    phone = _normalize_phone(settings.super_admin_phone)
    user = _find_user_by_phone(db, phone)
    if user and user.phone != phone:
        user.phone = phone
        db.add(user)
    if not user:
        user = User(
            phone=phone,
            display_name="سوپر ادمین",
            is_platform_admin=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    elif not user.is_platform_admin:
        user.is_platform_admin = True
        db.commit()
        db.refresh(user)

    # Only this phone may be platform admin
    others = (
        db.query(User)
        .filter(User.is_platform_admin.is_(True), User.id != user.id)
        .all()
    )
    for other in others:
        other.is_platform_admin = False
        db.add(other)
    if others:
        db.commit()
    return user


def _owner_for_org(db: Session, org_id: str) -> User | None:
    membership = (
        db.query(Membership)
        .filter(Membership.org_id == org_id, Membership.role == MemberRole.owner)
        .first()
    )
    if not membership:
        return None
    return db.get(User, membership.user_id)


def _business_out(db: Session, org: Organization) -> "BusinessOut":
    owner = _owner_for_org(db, org.id)
    return BusinessOut(
        org_id=org.id,
        name=org.name,
        plan=org.plan,
        status=getattr(org, "status", None) or "active",
        owner_phone=owner.phone if owner else "",
        owner_name=(owner.display_name if owner else "") or (owner.phone if owner else ""),
        limits=plan_limits(org.plan),
        created_at=org.created_at,
    )


def _get_ai_defaults(db: Session) -> dict:
    from app.services.ai_reply import get_platform_ai_settings

    return get_platform_ai_settings(db)


class SuperLoginIn(BaseModel):
    """Deprecated — use OTP endpoints. Kept for type compatibility only."""
    phone: str = ""
    password: str = ""


class SuperTokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user_id: str
    role: str = "super_admin"
    scope: str = "platform"


class BusinessIn(BaseModel):
    name: str = Field(min_length=1)
    phone: str = Field(min_length=8)
    plan: str = "software_lifetime"
    display_name: str = ""


class BusinessPatchIn(BaseModel):
    name: str | None = None
    plan: str | None = None
    status: str | None = None  # active | suspended
    owner_phone: str | None = None


class BusinessOut(BaseModel):
    org_id: str
    name: str
    plan: str
    status: str = "active"
    owner_phone: str
    owner_name: str
    limits: dict
    created_at: datetime | None = None


class EnterIn(BaseModel):
    org_id: str = ""
    phone: str = ""


class AiDefaultsIn(BaseModel):
    provider: str = "openai_compatible"  # openai_compatible | gemini
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    temperature: float = 0.4
    max_tokens: int = 2048
    top_p: float = 1.0
    reasoning_effort: str = ""  # "", low, medium, high (Groq / reasoning models)
    system_prompt: str = ""
    fallback_message: str = ""
    default_min_confidence: float = 0.55
    auto_send_default: bool = False
    notes: str = ""
    # legacy Gemini
    gemini_api_key: str = ""
    gemini_model: str = ""
    # legacy aliases
    openai_model: str = ""
    openai_base_url: str = ""
    # Pinecone RAG
    pinecone_api_key: str = ""
    # گفتار به متن — omit to keep the stored block untouched
    stt: dict | None = None


def _clean_stt(raw: dict | None, current: dict | None) -> dict:
    """Whitelist the STT block; a missing payload must not silently disable voice notes."""
    from app.services import stt as stt_service

    if raw is None:
        return dict(current or {})
    prices = dict(stt_service.PRICES_TOMAN_PER_MIN)
    for key, value in (raw.get("prices") or {}).items():
        try:
            price = float(value)
        except (TypeError, ValueError):
            continue
        if price >= 0:
            prices[str(key)[:80]] = round(price, 2)
    try:
        max_seconds = int(raw.get("max_seconds") or stt_service.DEFAULT_MAX_SECONDS)
    except (TypeError, ValueError):
        max_seconds = stt_service.DEFAULT_MAX_SECONDS
    try:
        timeout = float(raw.get("timeout_seconds") or stt_service.DEFAULT_TIMEOUT_SECONDS)
    except (TypeError, ValueError):
        timeout = stt_service.DEFAULT_TIMEOUT_SECONDS
    return {
        "enabled": bool(raw.get("enabled")),
        "model": (str(raw.get("model") or stt_service.DEFAULT_MODEL).strip() or stt_service.DEFAULT_MODEL)[:80],
        "language": (str(raw.get("language") or stt_service.DEFAULT_LANGUAGE).strip() or "fa")[:10],
        "max_seconds": max(5, min(600, max_seconds)),
        "timeout_seconds": max(5.0, min(180.0, timeout)),
        "prices": prices,
    }


def _mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    return key[:4] + "…" + key[-4:] if len(key) > 10 else "****"


def _ai_defaults_public(data: dict) -> dict:
    from app.services import openai_compat
    from app.services.ai_reply import llm_is_configured

    provider = (data.get("provider") or "openai_compatible").strip().lower()
    api_key = (data.get("api_key") or "").strip()
    gemini_key = (data.get("gemini_api_key") or "").strip()
    pinecone_key = (data.get("pinecone_api_key") or "").strip()
    configured = llm_is_configured(data)
    active_key = gemini_key if provider == "gemini" else api_key
    return {
        **data,
        "api_key": "",
        "gemini_api_key": "",
        "pinecone_api_key": "",
        "api_key_masked": _mask_key(api_key),
        "api_key_configured": bool(api_key),
        "gemini_api_key_masked": _mask_key(gemini_key),
        "gemini_api_key_configured": bool(gemini_key),
        "pinecone_api_key_masked": _mask_key(pinecone_key),
        "pinecone_api_key_configured": bool(pinecone_key),
        "llm_configured": configured,
        "active_key_masked": _mask_key(active_key),
        "presets": openai_compat.PROVIDER_PRESETS,
    }


@router.post("/otp/request")
def super_otp_request(
    body: OtpRequestIn, request: Request, db: Session = Depends(get_db)
):
    """OTP for platform owner only (phone must match SUPER_ADMIN_PHONE)."""
    phone = _normalize_phone(body.phone or settings.super_admin_phone)
    expected = _normalize_phone(settings.super_admin_phone)
    if not _phones_match(phone, expected):
        raise HTTPException(status_code=403, detail="این شماره مجاز به ورود سوپر ادمین نیست")
    # Store challenge against the canonical env phone so verify is consistent
    issue_phone = expected
    _ensure_platform_admin(db)
    issue_otp(db, issue_phone, client_ip=request_ip(request))
    return {"ok": True, "message": "کد تأیید پیامک شد"}


@router.post("/otp/verify", response_model=SuperTokenOut)
def super_otp_verify(body: OtpVerifyIn, db: Session = Depends(get_db)):
    phone = _normalize_phone(body.phone or settings.super_admin_phone)
    expected = _normalize_phone(settings.super_admin_phone)
    if not _phones_match(phone, expected):
        raise HTTPException(status_code=403, detail="این شماره مجاز به ورود سوپر ادمین نیست")
    consume_otp(db, expected, body.code)
    user = _ensure_platform_admin(db)
    audit.record(
        db,
        "admin.login",
        user_id=user.id,
        message="ورود به پیشخوان سوپر با کد پیامکی",
        meta={"phone": expected},
    )
    access = create_platform_access_token(user.id)
    refresh = create_refresh_token(db, user.id)
    db.commit()
    return SuperTokenOut(
        access_token=access,
        refresh_token=refresh,
        user_id=user.id,
    )


@router.post("/login", response_model=SuperTokenOut, deprecated=True)
def super_login(body: SuperLoginIn, db: Session = Depends(get_db)):
    """Removed password login — use /admin/otp/request + /admin/otp/verify."""
    raise HTTPException(
        status_code=410,
        detail="ورود با رمز حذف شده است. از کد پیامکی (/admin/otp) استفاده کنید.",
    )


@router.post("/logout")
def super_logout(body: LogoutIn, db: Session = Depends(get_db)):
    revoke_refresh_token(db, body.refresh_token)
    db.commit()
    return {"ok": True}


@router.post("/refresh", response_model=SuperTokenOut)
def super_refresh(body: TokenRefreshIn, db: Session = Depends(get_db)):
    """Renew platform access token from a valid refresh token (survives API restarts)."""
    try:
        user = verify_refresh_token(db, body.refresh_token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if not getattr(user, "is_platform_admin", False):
        raise HTTPException(status_code=403, detail="فقط سوپر ادمین")
    revoke_refresh_token(db, body.refresh_token)
    access = create_platform_access_token(user.id)
    refresh = create_refresh_token(db, user.id)
    db.commit()
    return SuperTokenOut(
        access_token=access,
        refresh_token=refresh,
        user_id=user.id,
    )


@router.get("/me")
def super_me(auth: SuperAuthContext = Depends(get_super_auth)):
    return {
        "user": {
            "id": auth.user.id,
            "phone": auth.user.phone,
            "display_name": auth.user.display_name or "سوپر ادمین",
        },
        "role": "super_admin",
        "scope": "platform",
        "env": settings.app_env,
    }


@router.get("/businesses", response_model=list[BusinessOut])
def list_businesses(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    orgs = db.query(Organization).order_by(Organization.created_at.desc()).all()
    return [_business_out(db, org) for org in orgs]


@router.post("/businesses", response_model=BusinessOut)
def create_business(
    body: BusinessIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    phone = _normalize_phone(body.phone)
    if len(phone) < 8:
        raise HTTPException(status_code=400, detail="شماره موبایل نامعتبر است")
    plan = body.plan if plan_exists(body.plan) else "software_lifetime"
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="نام کسب‌وکار لازم است")

    existing = _find_user_by_phone(db, phone)
    if existing:
        raise HTTPException(status_code=400, detail="این شماره از قبل ثبت شده است")

    defaults = _get_ai_defaults(db)
    user = User(phone=phone, display_name=(body.display_name or name).strip() or phone)
    org = Organization(name=name, plan=plan, status="active", onboarding_step="done")
    db.add(user)
    db.add(org)
    db.flush()
    db.add(Membership(org_id=org.id, user_id=user.id, role=MemberRole.owner))
    db.add(
        AiPolicy(
            org_id=org.id,
            auto_send_enabled=bool(defaults.get("auto_send_default")),
            min_confidence=float(defaults.get("default_min_confidence") or 0.55),
        )
    )
    # Channel accounts are created from the panel (Baileys QR / Divar OTP).
    audit.record(
        db,
        "business.create",
        org_id=org.id,
        user_id=auth.user.id,
        message=f"کسب‌وکار تازه «{name}» با شمارهٔ {phone}",
        meta={"org_id": org.id, "plan": plan, "owner_user_id": user.id},
    )
    db.commit()
    db.refresh(org)
    return _business_out(db, org)


@router.patch("/businesses/{org_id}", response_model=BusinessOut)
def patch_business(
    org_id: str,
    body: BusinessPatchIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    org = db.get(Organization, org_id)
    if not org:
        raise HTTPException(status_code=404, detail="کسب‌وکار یافت نشد")

    before = {"name": org.name, "plan": org.plan, "status": org.status}
    owner_phone_change: dict | None = None

    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="نام نامعتبر است")
        org.name = name
    if body.plan is not None:
        if not plan_exists(body.plan):
            raise HTTPException(status_code=400, detail="پلن نامعتبر است")
        org.plan = body.plan
    if body.status is not None:
        if body.status not in ("active", "suspended"):
            raise HTTPException(status_code=400, detail="وضعیت نامعتبر است")
        org.status = body.status

    if body.owner_phone is not None:
        phone = _normalize_phone(body.owner_phone)
        if len(phone) < 8:
            raise HTTPException(status_code=400, detail="شماره موبایل نامعتبر است")
        owner = _owner_for_org(db, org.id)
        clash = _find_user_by_phone(db, phone)
        if clash and (not owner or clash.id != owner.id):
            raise HTTPException(status_code=400, detail="این شماره متعلق به کاربر دیگری است")
        if owner:
            owner_phone_change = {"from": owner.phone, "to": phone}
            owner.phone = phone

    changes = audit.diff(before, {"name": org.name, "plan": org.plan, "status": org.status})
    if owner_phone_change:
        changes["owner_phone"] = owner_phone_change
    if changes:
        audit.record(
            db,
            "business.update",
            org_id=org.id,
            user_id=auth.user.id,
            message=f"ویرایش کسب‌وکار «{org.name}»",
            meta={"org_id": org.id, "changes": changes},
        )
    db.commit()
    db.refresh(org)
    return _business_out(db, org)


# Every org-scoped table, children before parents. All of these carry a real FK to
# organizations.id, so Postgres refuses to delete the org while one row is left behind; the order
# only matters for SQLite, where FKs are off unless a connection turns them on.
def _owned_tables() -> list[tuple[str, str]]:
    """Every table whose rows belong to one business, as (table, sql-condition) pairs.

    Walked backwards through `sorted_tables` — SQLAlchemy's creation order — so a row is always
    erased after everything that points at it; a RESTRICT constraint is the only thing standing
    between a wrong order and half a customer left behind. Most tables carry their own org_id;
    a device state hangs off the channel account instead, so it is reached through that account.
    A new table is covered by a deletion without anyone adding its name here.
    """
    scoped = {t.name for t in Base.metadata.sorted_tables if "org_id" in t.columns}
    owned: list[tuple[str, str]] = []
    for table in reversed(Base.metadata.sorted_tables):
        if "org_id" in table.columns:
            owned.append((table.name, "org_id = :org"))
            continue
        for fk in table.foreign_keys:
            if fk.column.table.name in scoped:
                owned.append(
                    (
                        table.name,
                        f"{fk.parent.name} in (select id from {fk.column.table.name} where org_id = :org)",
                    )
                )
                break
    return owned


class BusinessDeleteIn(BaseModel):
    """The name has to be typed back: one stray DELETE must not erase a customer's whole year."""

    confirm: str = Field(default="", max_length=200)


@router.delete("/businesses/{org_id}")
def delete_business(
    org_id: str,
    body: BusinessDeleteIn | None = None,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    """Erase a business and everything it produced. Users, plans and licences survive."""
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    org = db.get(Organization, org_id)
    if not org:
        raise HTTPException(status_code=404, detail="کسب‌وکار یافت نشد")
    name = org.name
    if (body.confirm if body else "").strip() != name:
        raise HTTPException(status_code=400, detail=f"برای حذف، نام «{name}» را دقیقاً تایپ کنید")

    owner = _owner_for_org(db, org_id)
    snapshot = {"name": name, "plan": org.plan, "status": org.status, "owner_phone": owner.phone if owner else ""}

    # Vectors live outside the database, so they have to go while the rows are still readable.
    from app.services import pinecone_kb

    doc_ids = db.execute(
        text("select id from knowledge_docs where org_id = :org"), {"org": org_id}
    ).scalars().all()
    for doc_id in doc_ids:
        pinecone_kb.delete_doc(org_id=org_id, doc_id=doc_id, db=db)

    params = {"org": org_id}
    counts: dict[str, int] = {}
    try:
        for table, where in (*_owned_tables(), ("organizations", "id = :org")):
            gone = int(db.execute(text(f"delete from {table} where {where}"), params).rowcount)  # noqa: S608
            if gone > 0:
                counts[table] = gone
        # Queued, not committed: the trail and the erasure are one transaction or neither.
        audit.record(
            db,
            "business.delete",
            user_id=auth.user.id,
            message=f"حذف کسب‌وکار «{name}»",
            meta={**snapshot, "counts": counts, "rows": sum(counts.values())},
        )
        db.commit()
    except IntegrityError as exc:
        # An org_id column with no FK behind it would let half a business survive here; the
        # rollback means it is all-or-nothing, and the operator gets to keep the row.
        db.rollback()
        logger.error("business delete blocked org=%s: %s", org_id, exc)
        raise HTTPException(status_code=409, detail="چیزی حذف نشد: این کسب‌وکار به داده‌ای وابسته است که این فهرست نمی‌شناسد") from exc

    rows = sum(counts.values())
    logger.info("business deleted org=%s name=%s rows=%s", org_id, name, rows)
    return {"ok": True, "name": name, "rows": rows, "counts": counts}


@router.post("/enter", response_model=TokenOut)
def enter_business(
    body: EnterIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    """Impersonate business owner — for platform support only."""
    org = None
    user = None
    membership = None
    if body.org_id:
        org = db.get(Organization, body.org_id)
        if not org:
            raise HTTPException(status_code=404, detail="کسب‌وکار یافت نشد")
        membership = (
            db.query(Membership)
            .filter(Membership.org_id == org.id, Membership.role == MemberRole.owner)
            .first()
        )
        if not membership:
            raise HTTPException(status_code=404, detail="مالک کسب‌وکار یافت نشد")
        user = db.get(User, membership.user_id)
    else:
        phone = _normalize_phone(body.phone)
        user = _find_user_by_phone(db, phone)
        if not user:
            raise HTTPException(status_code=404, detail="این شماره در سیستم ثبت نشده است")
        membership = (
            db.query(Membership)
            .filter(Membership.user_id == user.id, Membership.role == MemberRole.owner)
            .first()
        )
        if not membership:
            membership = db.query(Membership).filter(Membership.user_id == user.id).first()
        if not membership:
            raise HTTPException(status_code=404, detail="کسب‌وکاری برای این شماره نیست")
        org = db.get(Organization, membership.org_id)

    if not user or not org or not membership:
        raise HTTPException(status_code=404, detail="کسب‌وکار یافت نشد")

    audit.record(
        db,
        "admin.enter_business",
        org_id=org.id,
        user_id=auth.user.id,
        message=f"ورود پشتیبانی به «{org.name}»",
        meta={"target_user_id": user.id, "target_phone": user.phone},
    )
    access = create_access_token(user.id, org.id, membership.role.value, scope="org")
    refresh = create_refresh_token(db, user.id)
    return TokenOut(
        access_token=access,
        refresh_token=refresh,
        user_id=user.id,
        org_id=org.id,
        role=membership.role.value,
    )


@router.get("/ai-defaults")
def get_ai_defaults(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    data = _get_ai_defaults(db)
    return _ai_defaults_public(data)


@router.put("/ai-defaults")
def put_ai_defaults(
    body: AiDefaultsIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services import gemini as gemini_svc
    from app.services import openai_compat
    from app.services.ai_reply import DEFAULT_FALLBACK_MESSAGE, DEFAULT_PLATFORM_SYSTEM, PROVIDERS

    current = _get_ai_defaults(db)
    provider = (body.provider or "openai_compatible").strip().lower()
    if provider not in PROVIDERS:
        provider = "openai_compatible"

    new_api_key = (body.api_key or "").strip()
    api_key = new_api_key if new_api_key else (current.get("api_key") or "")

    new_gemini_key = (body.gemini_api_key or "").strip()
    gemini_key = new_gemini_key if new_gemini_key else (current.get("gemini_api_key") or "")

    new_pinecone_key = (body.pinecone_api_key or "").strip()
    pinecone_key = (
        new_pinecone_key if new_pinecone_key else (current.get("pinecone_api_key") or "")
    )

    base_url = (body.base_url or body.openai_base_url or "").strip() or (
        current.get("base_url") or openai_compat.DEFAULT_BASE_URL
    )
    model = (body.model or body.openai_model or "").strip() or (
        current.get("model") or openai_compat.DEFAULT_MODEL
    )
    gemini_model = (body.gemini_model or "").strip() or (
        current.get("gemini_model") or gemini_svc.DEFAULT_MODEL
    )
    system_prompt = (body.system_prompt or "").strip() or DEFAULT_PLATFORM_SYSTEM
    fallback_message = (body.fallback_message or "").strip() or DEFAULT_FALLBACK_MESSAGE

    value = {
        "provider": provider,
        "api_key": api_key,
        "base_url": base_url.rstrip("/"),
        "model": model,
        "temperature": float(body.temperature),
        "max_tokens": int(body.max_tokens or 2048),
        "top_p": float(body.top_p),
        "reasoning_effort": (body.reasoning_effort or "").strip(),
        "system_prompt": system_prompt,
        "fallback_message": fallback_message,
        "default_min_confidence": float(body.default_min_confidence),
        "auto_send_default": bool(body.auto_send_default),
        "notes": (body.notes or "").strip(),
        "gemini_api_key": gemini_key,
        "gemini_model": gemini_model,
        "pinecone_api_key": pinecone_key,
        "stt": _clean_stt(body.stt, current.get("stt") or {}),
        # keep legacy mirrors in sync
        "openai_model": model,
        "openai_base_url": base_url.rstrip("/"),
    }
    secrets = ("api_key", "gemini_api_key", "pinecone_api_key")
    replaced = [
        name
        for name, sent in (
            ("api_key", new_api_key),
            ("gemini_api_key", new_gemini_key),
            ("pinecone_api_key", new_pinecone_key),
        )
        if sent
    ]
    audit.record(
        db,
        "ai.defaults.update",
        user_id=auth.user.id,
        message="تغییر پیش‌فرض‌های AI — روی همهٔ کسب‌وکارهای بدون تنظیمات محلی اثر می‌گذارد",
        meta={
            "changes": audit.diff(
                {k: v for k, v in current.items() if k not in secrets},
                {k: v for k, v in value.items() if k not in secrets},
            ),
            "secrets_replaced": replaced,
        },
    )
    row = db.get(PlatformSetting, AI_DEFAULTS_KEY)
    if not row:
        row = PlatformSetting(key=AI_DEFAULTS_KEY, value=value)
        db.add(row)
    else:
        row.value = value
        row.updated_at = datetime.utcnow()
        db.add(row)
    db.commit()
    out = _get_ai_defaults(db)
    return {**_ai_defaults_public(out), "saved": True}


def _stt_ledger(db: Session, *, limit: int = 15) -> dict:
    """Voice-note cost sheet: what the last N transcriptions actually cost."""
    from sqlalchemy import case, func

    from app.models import SttEvent

    agg = (
        db.query(
            func.count(SttEvent.id),
            func.coalesce(func.sum(SttEvent.seconds), 0.0),
            func.coalesce(func.sum(SttEvent.cost_toman), 0.0),
            func.coalesce(func.sum(case((SttEvent.success.is_(True), 1), else_=0)), 0),
            func.max(SttEvent.created_at),
        )
        .one()
    )
    notes = int(agg[0] or 0)
    ok_notes = int(agg[3] or 0)
    seconds = float(agg[1] or 0.0)
    cost = float(agg[2] or 0.0)
    by_model = (
        db.query(
            SttEvent.model,
            func.count(SttEvent.id),
            func.coalesce(func.sum(SttEvent.seconds), 0.0),
            func.coalesce(func.sum(SttEvent.cost_toman), 0.0),
        )
        .group_by(SttEvent.model)
        .order_by(func.count(SttEvent.id).desc())
        .all()
    )
    rows = db.query(SttEvent).order_by(SttEvent.created_at.desc()).limit(limit).all()
    names = {}
    if rows:
        lead_ids = [r.lead_id for r in rows if r.lead_id]
        if lead_ids:
            names = {
                lead.id: (lead.name or lead.phone or "")
                for lead in db.query(Lead).filter(Lead.id.in_(lead_ids)).all()
            }
    return {
        "notes": notes,
        "notes_ok": ok_notes,
        "seconds_total": round(seconds, 2),
        "cost_toman_total": round(cost, 2),
        "avg_seconds": round(seconds / ok_notes, 2) if ok_notes else 0.0,
        "avg_cost_toman": round(cost / ok_notes, 2) if ok_notes else 0.0,
        "last_at": agg[4].isoformat() if agg[4] else "",
        "by_model": [
            {
                "model": str(m or ""),
                "notes": int(n),
                "seconds": round(float(s or 0.0), 2),
                "cost_toman": round(float(c or 0.0), 2),
            }
            for m, n, s, c in by_model
        ],
        "recent": [
            {
                "id": r.id,
                "created_at": r.created_at.isoformat() if r.created_at else "",
                "model": r.model,
                "lead": names.get(r.lead_id, ""),
                "seconds": round(float(r.seconds or 0.0), 2),
                "bytes_in": int(r.bytes_in or 0),
                "cost_toman": round(float(r.cost_toman or 0.0), 2),
                "duration_ms": int(r.duration_ms or 0),
                "success": bool(r.success),
                "error": r.error or "",
                "is_test": not (r.message_id or ""),
            }
            for r in rows
        ],
    }


@router.get("/stt")
def get_stt(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services import stt as stt_service

    platform = _get_ai_defaults(db)
    cfg = stt_service.settings_for(platform)
    return {
        "settings": cfg,
        "provider": {
            "base_url": platform.get("base_url") or "",
            "configured": bool((platform.get("api_key") or "").strip()),
        },
        "models": stt_service.list_transcription_models(
            api_key=platform.get("api_key") or "", base_url=platform.get("base_url") or ""
        ),
        **_stt_ledger(db),
    }


class SttIn(BaseModel):
    enabled: bool = False
    model: str = ""
    language: str = "fa"
    max_seconds: int = 180
    timeout_seconds: float = 45.0
    prices: dict | None = None


@router.put("/stt")
def put_stt(
    body: SttIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    """Patch only the `stt` block of ai_defaults — the chat settings are untouched."""
    from app.services import stt as stt_service

    row = db.get(PlatformSetting, AI_DEFAULTS_KEY)
    raw = dict(row.value or {}) if row else {}
    current = raw.get("stt") or {}
    raw["stt"] = _clean_stt(body.model_dump(), current)
    if row:
        row.value = raw
        row.updated_at = datetime.utcnow()
        db.add(row)
    else:
        db.add(PlatformSetting(key=AI_DEFAULTS_KEY, value=raw))
    db.commit()
    audit.record(
        db,
        "stt.settings.update",
        user_id=auth.user.id,
        message=f"تنظیمات گفتار به متن — مدل {raw['stt'].get('model')}",
        meta=audit.diff(current, raw["stt"]),
    )
    cfg = stt_service.settings_for(_get_ai_defaults(db))
    return {"settings": cfg, "saved": True}


@router.post("/stt/test")
async def post_stt_test(
    file: UploadFile = File(...),
    model: str = Form(""),
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    """Transcribe one uploaded clip — the admin's A/B bench for comparing models by price."""
    from app.services import stt as stt_service

    platform = _get_ai_defaults(db)
    cfg = stt_service.settings_for(platform)
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="فایل صوتی خالی است")
    if len(raw) > 8_000_000:
        raise HTTPException(status_code=400, detail="حداکثر ۸ مگابایت")
    out = stt_service.transcribe(
        audio=raw,
        mime=getattr(file, "content_type", "") or "audio/ogg",
        api_key=platform.get("api_key") or "",
        base_url=platform.get("base_url") or "",
        cfg=cfg,
        model=(model or "").strip(),
    )
    stt_service.record_event(
        org_id="",
        lead_id="",
        message_id="",
        model=out["model"],
        seconds=out["seconds"],
        bytes_in=len(raw),
        cost_toman=out["cost_toman"],
        duration_ms=out["duration_ms"],
        success=bool(out["text"]),
        error="" if out["text"] else str(out.get("rejected") or "empty_transcript"),
    )
    audit.record(
        db,
        "stt.test",
        user_id=auth.user.id,
        message=f"آزمون گفتار به متن با {out['model']}",
        meta={"model": out["model"], "seconds": out["seconds"], "cost_toman": out["cost_toman"]},
    )
    return out


@router.get("/ai-usage")
def get_ai_usage(
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services import provider_mcp, provider_usage, stt as stt_service

    platform = _get_ai_defaults(db)
    cfg = stt_service.settings_for(platform)
    return {
        "report": provider_usage.report(db, days=days),
        "live": provider_usage.live_totals(
            api_key=platform.get("api_key") or "", base_url=platform.get("base_url") or ""
        ),
        # The provider's own roll-up: gift credit included, one unmetered call.
        "mcp": provider_mcp.account_summary(
            platform.get("api_key") or "", platform.get("base_url") or "", days=days
        ),
        "stt": _stt_ledger(db, limit=12),
        "prices": cfg.get("prices") or {},
    }


@router.post("/ai-usage/sync")
def post_ai_usage_sync(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services import provider_usage

    platform = _get_ai_defaults(db)
    out = provider_usage.sync(
        db,
        api_key=platform.get("api_key") or "",
        base_url=platform.get("base_url") or "",
    )
    return {**out, "report": provider_usage.report(db)}


@router.post("/ai/reindex-knowledge")
def reindex_knowledge(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    """Upsert all SQLite knowledge chunks into Pinecone (one-shot backfill)."""
    from app.services import pinecone_kb

    if not pinecone_kb.is_configured(db):
        raise HTTPException(status_code=400, detail="کلید Pinecone تنظیم نشده است")
    try:
        result = pinecone_kb.reindex_all(db)
    except pinecone_kb.PineconeNotConfigured as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"خطای Pinecone: {exc}") from exc
    return {"ok": True, **result}


@router.post("/jobs/heal-bubbles")
def heal_bubbles(
    org_id: str = "",
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    """Reconcile outbound bubbles with the jobs that were supposed to send them."""
    from app.services.outbound_results import heal_stuck_bubbles

    return {"ok": True, **heal_stuck_bubbles(db, org_id=org_id.strip())}


@router.post("/ai/stamp-knowledge")
def stamp_knowledge(
    org_id: str = "",
    limit: int = 0,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    """Give knowledge chunks their embedding provenance (hash, dim, provider).

    Rows written before provenance existed have no provider, so a search cannot tell a
    384-d local-hash vector from a model vector. This stamps them and, when a model key is
    configured, upgrades them in the same pass. `limit` keeps a big corpus interruptible.
    """
    from app.services import kb_vector
    from app.services.kb_retrieval import stamp_existing

    try:
        stats = stamp_existing(db, org_id=org_id.strip(), limit=max(0, int(limit or 0)))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"خطای embedding: {exc}") from exc
    # Same pass, other half of the migration: the pgvector column the server ranks on.
    vector = kb_vector.sync_missing(db, org_id=org_id.strip())
    return {"ok": True, "org_id": org_id.strip(), **stats, "vector": vector}


@router.post("/ai/reindex-crm")
def reindex_crm(
    org_id: str = "",
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    """Backfill CRM semantic index (leads/conversations/tasks) for آقای میوژن."""
    from app.models import Organization
    from app.services.crm_index import reindex_org

    if org_id.strip():
        org = db.get(Organization, org_id.strip())
        if not org:
            raise HTTPException(status_code=404, detail="سازمان یافت نشد")
        stats = reindex_org(db, org.id)
        return {"ok": True, "org_id": org.id, **stats}

    orgs = db.query(Organization).limit(50).all()
    out = []
    for org in orgs:
        stats = reindex_org(db, org.id)
        out.append({"org_id": org.id, "name": org.name, **stats})
    return {"ok": True, "orgs": out}


class AiModelsIn(BaseModel):
    base_url: str = ""
    api_key: str = ""


@router.post("/ai-models")
def ai_models(
    body: AiModelsIn,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    """List the models the given key/base URL can call (falls back to saved config)."""
    from app.services import gemini as gemini_svc
    from app.services import openai_compat

    current = _get_ai_defaults(db)
    provider = (current.get("provider") or "openai_compatible").strip().lower()
    key = (body.api_key or "").strip()

    if provider == "gemini":
        models = gemini_svc.list_models(
            api_key=key or (current.get("gemini_api_key") or "")
        )
    else:
        models = openai_compat.list_models(
            api_key=key or (current.get("api_key") or ""),
            base_url=(body.base_url or "").strip()
            or (current.get("base_url") or openai_compat.DEFAULT_BASE_URL),
        )
    return {"ok": True, "provider": provider, "models": models}


class AiPlaygroundIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    org_id: str = ""
    lead_id: str = ""
    lead_name: str = "مشتری تست"
    lead_stage: str = "جدید"
    system_prompt_override: str = ""
    agent_role_override: str = ""
    temperature: float = Field(default=0.4, ge=0.0, le=1.5)
    base_url_override: str = ""
    api_key_override: str = ""
    model_override: str = ""


@router.post("/ai-playground")
def ai_playground(
    body: AiPlaygroundIn,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    """Test platform LLM config (optional: attach a business knowledge base).

    Always returns the captured LLM request/response trace so the super-admin can
    monitor the exact HTTP exchange — including the failure that stopped the call.
    """
    import time

    from app.services import llm_trace
    from app.services.ai_reply import playground_reply

    org_id = (body.org_id or "").strip() or None
    org_name = ""
    if org_id:
        org = db.get(Organization, org_id)
        if not org:
            raise HTTPException(status_code=404, detail="کسب‌وکار یافت نشد")
        org_name = org.name or ""

    llm_trace.start()
    started = time.perf_counter()
    error = ""
    try:
        result = playground_reply(
            db,
            message=body.message.strip(),
            org_id=org_id,
            lead_id=(body.lead_id or "").strip() or None,
            lead_name=(body.lead_name or "").strip() or "مشتری تست",
            lead_stage=(body.lead_stage or "").strip() or "جدید",
            system_prompt_override=(body.system_prompt_override or "").strip() or None,
            agent_role_override=(body.agent_role_override or "").strip() or None,
            temperature=float(body.temperature),
            base_url_override=(body.base_url_override or "").strip() or None,
            api_key_override=(body.api_key_override or "").strip() or None,
            model_override=(body.model_override or "").strip() or None,
            skip_quota=True,
            quota_exempt=True,
        )
    except ValueError as e:
        error = str(e)
    except HTTPException as e:
        error = e.detail if isinstance(e.detail, str) else str(e.detail)
    except Exception as e:  # noqa: BLE001
        error = str(e)[:400]

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    trace = llm_trace.snapshot()

    if error:
        return {
            "ok": False,
            "error": error,
            "reply": "",
            "confidence": 0.0,
            "sources": [],
            "provider": "",
            "model": "",
            "system_prompt_used": "",
            "knowledge_hits": 0,
            "history_messages": 0,
            "org_id": org_id or "",
            "org_name": org_name,
            "elapsed_ms": elapsed_ms,
            "llm_trace": trace,
        }

    return {
        "ok": True,
        "error": "",
        "reply": result["reply"],
        "confidence": result["confidence"],
        "sources": result.get("sources") or [],
        "provider": result.get("provider"),
        "model": result.get("model"),
        "system_prompt_used": result.get("system_prompt_used") or "",
        "knowledge_hits": int(result.get("knowledge_hits") or 0),
        "history_messages": int(result.get("history_messages") or 0),
        "org_id": result.get("org_id") or "",
        "org_name": org_name,
        "elapsed_ms": elapsed_ms,
        "llm_trace": trace,
    }


@router.get("/system")
def system_status(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    orgs = db.query(Organization).count()
    active = (
        db.query(Organization)
        .filter(Organization.status == "active")
        .count()
        if hasattr(Organization, "status")
        else orgs
    )
    users = db.query(User).count()
    leads = db.query(Lead).count()
    channels = db.query(ChannelAccount).count()
    online = (
        db.query(ChannelAccount)
        .filter(ChannelAccount.status.in_(["connected", "online", "ready"]))
        .count()
    )
    return {
        "ok": True,
        "env": settings.app_env,
        "counts": {
            "businesses": orgs,
            "active_businesses": active,
            "users": users,
            "leads": leads,
            "channel_accounts": channels,
            "channels_online": online,
        },
        "openai_api_key_configured": bool(settings.openai_api_key),
        "openai_model": settings.openai_model,
    }


@router.get("/exception-logs")
def list_exception_logs(
    limit: int = 80,
    offset: int = 0,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services.exception_log import list_exceptions

    rows, total = list_exceptions(db, limit=limit, offset=offset)
    return {
        "total": total,
        "items": [
            {
                "id": r.id,
                "method": r.method,
                "path": r.path,
                "status_code": r.status_code,
                "exception_type": r.exception_type,
                "message": r.message,
                "traceback": r.traceback,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ],
    }


@router.delete("/exception-logs")
def delete_exception_logs(
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services.exception_log import clear_exceptions

    deleted = clear_exceptions(db)
    audit.record(
        db,
        "admin.exception_logs.clear",
        user_id=auth.user.id,
        message=f"پاک کردن {deleted} رویداد خطا از پیشخوان",
        meta={"deleted": deleted},
        commit=True,
    )
    return {"ok": True, "deleted": deleted}


@router.get("/audit")
def admin_audit(
    limit: int = Query(default=100, ge=1, le=500),
    event_type: str = Query(default=""),
    org_id: str = Query(default=""),
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    """What /super did, newest first. `event_type` matches a prefix, so `licence` covers
    both licence.issue and licence.update. Platform actions have no org by design."""
    query = db.query(AuditEvent).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
    if event_type:
        query = query.filter(AuditEvent.event_type.like(f"{event_type}%"))
    if org_id:
        query = query.filter(AuditEvent.org_id == org_id)
    rows = query.limit(limit).all()
    actors = {
        user.id: (user.display_name or user.phone or user.id)
        for user in db.query(User).filter(User.id.in_({r.user_id for r in rows if r.user_id})).all()
    }
    return {
        "ok": True,
        "count": len(rows),
        "events": [
            {
                "id": row.id,
                "event_type": row.event_type,
                "org_id": row.org_id or "",
                "actor": actors.get(row.user_id, "") if row.user_id else "",
                "message": row.message,
                "meta": row.meta or {},
                "created_at": row.created_at,
            }
            for row in rows
        ],
    }


# ── Pricing plans CRUD ──────────────────────────────────────────────


class PlanIn(BaseModel):
    id: str = Field(min_length=2, max_length=40)
    label: str = Field(min_length=1, max_length=120)
    product_type: str = Field(default="legacy", pattern="^(software|membership|legacy)$")
    price_irr: int = 0
    price_label: str = ""
    duration_days: int = Field(default=0, ge=0, le=3650)
    ai_monthly_quota: int = Field(default=0, ge=0)
    vpn_included: bool = False
    support_included: bool = False
    updates_included: bool = False
    courses_included: bool = False
    max_seats: int = Field(default=1, ge=1)
    max_channel_accounts: int = Field(default=9999, ge=1)
    ai_suggest: bool = True
    ai_auto_send: bool = False
    ai_server_daily_limit: int = Field(default=0, ge=0)
    ai_byok_enabled: bool = True
    trial_enabled: bool = False
    trial_hours: int = Field(default=24, ge=0, le=720)
    trial_ai_quota: int = Field(default=0, ge=0)
    message_retention_days: int = Field(default=30, ge=1)
    features: list[str] = Field(default_factory=list)
    sort_order: int = 0
    is_active: bool = True


class PlanPatchIn(BaseModel):
    label: str | None = None
    product_type: str | None = Field(default=None, pattern="^(software|membership|legacy)$")
    price_irr: int | None = None
    price_label: str | None = None
    duration_days: int | None = Field(default=None, ge=0, le=3650)
    ai_monthly_quota: int | None = Field(default=None, ge=0)
    vpn_included: bool | None = None
    support_included: bool | None = None
    updates_included: bool | None = None
    courses_included: bool | None = None
    max_seats: int | None = Field(default=None, ge=1)
    max_channel_accounts: int | None = Field(default=None, ge=1)
    ai_suggest: bool | None = None
    ai_auto_send: bool | None = None
    ai_server_daily_limit: int | None = Field(default=None, ge=0)
    ai_byok_enabled: bool | None = None
    trial_enabled: bool | None = None
    trial_hours: int | None = Field(default=None, ge=0, le=720)
    trial_ai_quota: int | None = Field(default=None, ge=0)
    message_retention_days: int | None = Field(default=None, ge=1)
    features: list[str] | None = None
    sort_order: int | None = None
    is_active: bool | None = None


def _slugify_plan_id(raw: str) -> str:
    s = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in raw.strip().lower())
    s = "-".join(p for p in s.replace("_", "-").split("-") if p)
    return s[:40]


@router.get("/plans")
def admin_list_plans(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    ensure_default_plans(db)
    return {"plans": list_plans_admin(db=db)}


@router.post("/plans")
def admin_create_plan(
    body: PlanIn,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    ensure_default_plans(db)
    pid = _slugify_plan_id(body.id)
    if len(pid) < 2:
        raise HTTPException(status_code=400, detail="شناسه پلن نامعتبر است")
    if db.get(PricingPlan, pid):
        raise HTTPException(status_code=400, detail="این شناسه پلن از قبل وجود دارد")
    features = [str(x).strip() for x in (body.features or []) if str(x).strip()]
    price_label = body.price_label.strip()
    if not price_label:
        price_label = "رایگان" if body.price_irr <= 0 else f"{body.price_irr:,} ریال / ماه"
    row = PricingPlan(
        id=pid,
        label=body.label.strip(),
        product_type=body.product_type,
        duration_days=int(body.duration_days),
        ai_monthly_quota=int(body.ai_monthly_quota),
        vpn_included=bool(body.vpn_included),
        support_included=bool(body.support_included),
        updates_included=bool(body.updates_included),
        courses_included=bool(body.courses_included),
        price_irr=int(body.price_irr),
        price_label=price_label,
        max_seats=int(body.max_seats),
        max_channel_accounts=int(body.max_channel_accounts),
        ai_suggest=bool(body.ai_suggest),
        ai_auto_send=bool(body.ai_auto_send),
        ai_server_daily_limit=int(body.ai_server_daily_limit),
        ai_byok_enabled=bool(body.ai_byok_enabled),
        trial_enabled=bool(body.trial_enabled),
        trial_hours=int(body.trial_hours),
        trial_ai_quota=int(body.trial_ai_quota),
        message_retention_days=int(body.message_retention_days),
        features=features,
        sort_order=int(body.sort_order),
        is_active=bool(body.is_active),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row_to_meta(row)


@router.patch("/plans/{plan_id}")
def admin_patch_plan(
    plan_id: str,
    body: PlanPatchIn,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    row = db.get(PricingPlan, plan_id)
    if not row:
        raise HTTPException(status_code=404, detail="پلن یافت نشد")
    data = body.model_dump(exclude_unset=True)
    if "label" in data and data["label"] is not None:
        label = str(data["label"]).strip()
        if not label:
            raise HTTPException(status_code=400, detail="نام پلن خالی است")
        row.label = label
    if "product_type" in data and data["product_type"] is not None:
        row.product_type = str(data["product_type"]).strip().lower()
    if "price_irr" in data and data["price_irr"] is not None:
        row.price_irr = int(data["price_irr"])
    if "price_label" in data and data["price_label"] is not None:
        row.price_label = str(data["price_label"]).strip()
    if "duration_days" in data and data["duration_days"] is not None:
        row.duration_days = max(0, int(data["duration_days"]))
    if "ai_monthly_quota" in data and data["ai_monthly_quota"] is not None:
        row.ai_monthly_quota = max(0, int(data["ai_monthly_quota"]))
    for flag in ("vpn_included", "support_included", "updates_included", "courses_included"):
        if flag in data and data[flag] is not None:
            setattr(row, flag, bool(data[flag]))
    if "max_seats" in data and data["max_seats"] is not None:
        row.max_seats = int(data["max_seats"])
    if "max_channel_accounts" in data and data["max_channel_accounts"] is not None:
        row.max_channel_accounts = int(data["max_channel_accounts"])
    if "ai_suggest" in data and data["ai_suggest"] is not None:
        row.ai_suggest = bool(data["ai_suggest"])
    if "ai_auto_send" in data and data["ai_auto_send"] is not None:
        row.ai_auto_send = bool(data["ai_auto_send"])
    if "ai_server_daily_limit" in data and data["ai_server_daily_limit"] is not None:
        row.ai_server_daily_limit = max(0, int(data["ai_server_daily_limit"]))
    if "ai_byok_enabled" in data and data["ai_byok_enabled"] is not None:
        row.ai_byok_enabled = bool(data["ai_byok_enabled"])
    if "trial_enabled" in data and data["trial_enabled"] is not None:
        row.trial_enabled = bool(data["trial_enabled"])
    if "trial_hours" in data and data["trial_hours"] is not None:
        row.trial_hours = max(0, int(data["trial_hours"]))
    if "trial_ai_quota" in data and data["trial_ai_quota"] is not None:
        row.trial_ai_quota = max(0, int(data["trial_ai_quota"]))
    if "message_retention_days" in data and data["message_retention_days"] is not None:
        row.message_retention_days = int(data["message_retention_days"])
    if "features" in data and data["features"] is not None:
        row.features = [str(x).strip() for x in data["features"] if str(x).strip()]
    if "sort_order" in data and data["sort_order"] is not None:
        row.sort_order = int(data["sort_order"])
    if "is_active" in data and data["is_active"] is not None:
        row.is_active = bool(data["is_active"])
    db.add(row)
    db.commit()
    db.refresh(row)
    return row_to_meta(row)


@router.delete("/plans/{plan_id}")
def admin_delete_plan(
    plan_id: str,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    row = db.get(PricingPlan, plan_id)
    if not row:
        raise HTTPException(status_code=404, detail="پلن یافت نشد")
    in_use = db.query(Organization).filter(Organization.plan == plan_id).count()
    if in_use > 0:
        # Soft-delete so existing orgs keep resolving limits
        row.is_active = False
        db.add(row)
        db.commit()
        return {
            "ok": True,
            "deleted": False,
            "deactivated": True,
            "in_use": in_use,
            "message": f"پلن توسط {in_use} کسب‌وکار استفاده می‌شود — غیرفعال شد",
        }
    db.delete(row)
    db.commit()
    return {"ok": True, "deleted": True, "deactivated": False, "in_use": 0}


# ── SMS templates (sms.ir) ───────────────────────────────────────────


class SmsParamIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    source: str = Field(default="otp", pattern="^(otp|static)$")
    value: str = ""


class SmsTemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    template_id: int = Field(gt=0)
    parameters: list[SmsParamIn] = Field(default_factory=list)
    purpose: str = Field(default="otp", pattern="^(otp|custom)$")
    is_active: bool = True
    is_default: bool = False


class SmsTemplatePatchIn(BaseModel):
    name: str | None = None
    template_id: int | None = Field(default=None, gt=0)
    parameters: list[SmsParamIn] | None = None
    purpose: str | None = Field(default=None, pattern="^(otp|custom)$")
    is_active: bool | None = None
    is_default: bool | None = None


def _sms_template_out(row: SmsTemplate) -> dict:
    from app.services.sms import _normalize_parameters

    return {
        "id": row.id,
        "name": row.name,
        "template_id": int(row.template_id or 0),
        "parameters": _normalize_parameters(list(row.parameters or [])),
        "purpose": row.purpose or "otp",
        "is_active": bool(row.is_active),
        "is_default": bool(row.is_default),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _clear_other_defaults(db: Session, *, keep_id: str | None = None) -> None:
    q = db.query(SmsTemplate).filter(SmsTemplate.is_default.is_(True))
    if keep_id:
        q = q.filter(SmsTemplate.id != keep_id)
    for other in q.all():
        other.is_default = False
        db.add(other)


@router.get("/sms-templates")
def list_sms_templates(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    rows = (
        db.query(SmsTemplate)
        .order_by(SmsTemplate.is_default.desc(), SmsTemplate.updated_at.desc())
        .all()
    )
    return {"templates": [_sms_template_out(r) for r in rows]}


@router.post("/sms-templates")
def create_sms_template(
    body: SmsTemplateIn,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services.sms import _normalize_parameters

    params = _normalize_parameters([p.model_dump() for p in body.parameters])
    if not params:
        params = [{"name": "Code", "source": "otp", "value": ""}]
    if body.is_default:
        _clear_other_defaults(db)
    row = SmsTemplate(
        name=body.name.strip(),
        template_id=int(body.template_id),
        parameters=params,
        purpose=body.purpose,
        is_active=bool(body.is_active),
        is_default=bool(body.is_default),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _sms_template_out(row)


@router.patch("/sms-templates/{template_row_id}")
def patch_sms_template(
    template_row_id: str,
    body: SmsTemplatePatchIn,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services.sms import _normalize_parameters

    row = db.get(SmsTemplate, template_row_id)
    if not row:
        raise HTTPException(status_code=404, detail="قالب یافت نشد")
    data = body.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is not None:
        name = str(data["name"]).strip()
        if not name:
            raise HTTPException(status_code=400, detail="نام قالب خالی است")
        row.name = name
    if "template_id" in data and data["template_id"] is not None:
        row.template_id = int(data["template_id"])
    if "parameters" in data and data["parameters"] is not None:
        row.parameters = _normalize_parameters(list(data["parameters"]))
    if "purpose" in data and data["purpose"] is not None:
        row.purpose = data["purpose"]
    if "is_active" in data and data["is_active"] is not None:
        row.is_active = bool(data["is_active"])
    if "is_default" in data and data["is_default"] is not None:
        if data["is_default"]:
            _clear_other_defaults(db, keep_id=row.id)
        row.is_default = bool(data["is_default"])
    db.add(row)
    db.commit()
    db.refresh(row)
    return _sms_template_out(row)


@router.delete("/sms-templates/{template_row_id}")
def delete_sms_template(
    template_row_id: str,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    row = db.get(SmsTemplate, template_row_id)
    if not row:
        raise HTTPException(status_code=404, detail="قالب یافت نشد")
    db.delete(row)
    db.commit()
    return {"ok": True, "deleted": True}


# ── Platform dashboard / payments / support ───────────────────────────


def _payment_out(p: Payment, *, org_name: str = "", include_raw: bool = False) -> dict:
    out = {
        "id": p.id,
        "org_id": p.org_id,
        "org_name": org_name,
        "user_id": p.user_id,
        "purpose": p.purpose,
        "plan": p.plan,
        "amount_irr": int(p.amount_irr or 0),
        "provider": p.provider,
        "track_id": p.track_id or "",
        "ref_number": p.ref_number or "",
        "status": p.status,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "paid_at": p.paid_at.isoformat() if p.paid_at else None,
    }
    if include_raw:
        out["raw_request"] = p.raw_request or ""
        out["raw_callback"] = getattr(p, "raw_callback", "") or ""
        out["raw_verify"] = p.raw_verify or ""
    return out


@router.get("/dashboard")
def admin_dashboard(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from sqlalchemy import func

    from app.models import Message, Payment, SupportTicket

    week_ago = datetime.utcnow() - timedelta(days=7)
    orgs = db.query(Organization).count()
    active = db.query(Organization).filter(Organization.status == "active").count()
    suspended = db.query(Organization).filter(Organization.status == "suspended").count()
    users = db.query(User).count()
    leads = db.query(Lead).count()
    channels = db.query(ChannelAccount).count()

    pay_paid = (
        db.query(func.count(Payment.id)).filter(Payment.status == "paid").scalar() or 0
    )
    pay_failed = (
        db.query(func.count(Payment.id)).filter(Payment.status == "failed").scalar() or 0
    )
    pay_pending = (
        db.query(func.count(Payment.id)).filter(Payment.status == "pending").scalar() or 0
    )
    revenue = (
        db.query(func.coalesce(func.sum(Payment.amount_irr), 0))
        .filter(Payment.status == "paid")
        .scalar()
        or 0
    )
    revenue_7d = (
        db.query(func.coalesce(func.sum(Payment.amount_irr), 0))
        .filter(Payment.status == "paid", Payment.paid_at >= week_ago)
        .scalar()
        or 0
    )
    tickets_open = (
        db.query(func.count(SupportTicket.id))
        .filter(SupportTicket.status.in_(["open", "in_progress"]))
        .scalar()
        or 0
    )
    messages_7d = (
        db.query(func.count(Message.id)).filter(Message.created_at >= week_ago).scalar()
        or 0
    )

    recent_payments = (
        db.query(Payment, Organization)
        .join(Organization, Organization.id == Payment.org_id)
        .order_by(Payment.created_at.desc())
        .limit(12)
        .all()
    )
    recent_tickets = (
        db.query(SupportTicket, Organization)
        .join(Organization, Organization.id == SupportTicket.org_id)
        .order_by(SupportTicket.updated_at.desc())
        .limit(8)
        .all()
    )

    return {
        "ok": True,
        "metrics": {
            "businesses": orgs,
            "active_businesses": active,
            "suspended_businesses": suspended,
            "users": users,
            "leads": leads,
            "channel_accounts": channels,
            "payments_paid": int(pay_paid),
            "payments_failed": int(pay_failed),
            "payments_pending": int(pay_pending),
            "revenue_irr": int(revenue),
            "revenue_7d_irr": int(revenue_7d),
            "tickets_open": int(tickets_open),
            "messages_7d": int(messages_7d),
        },
        "recent_payments": [
            _payment_out(p, org_name=o.name) for p, o in recent_payments
        ],
        "recent_tickets": [
            {
                "id": t.id,
                "subject": t.subject,
                "status": t.status,
                "priority": t.priority,
                "category": t.category,
                "org_id": t.org_id,
                "org_name": o.name,
                "updated_at": t.updated_at.isoformat() if t.updated_at else None,
            }
            for t, o in recent_tickets
        ],
    }


@router.get("/payments")
def admin_list_payments(
    status: str | None = None,
    org_id: str | None = None,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    q = (
        db.query(Payment, Organization)
        .join(Organization, Organization.id == Payment.org_id)
        .order_by(Payment.created_at.desc())
    )
    if status:
        q = q.filter(Payment.status == status.strip())
    if org_id:
        q = q.filter(Payment.org_id == org_id.strip())
    rows = q.limit(300).all()
    return {"payments": [_payment_out(p, org_name=o.name) for p, o in rows]}


@router.get("/payments/{payment_id}")
def admin_get_payment(
    payment_id: str,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    row = (
        db.query(Payment, Organization)
        .join(Organization, Organization.id == Payment.org_id)
        .filter(Payment.id == payment_id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="پرداخت یافت نشد")
    p, o = row
    return _payment_out(p, org_name=o.name, include_raw=True)


@router.get("/tickets")
def admin_list_tickets(
    status: str | None = None,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from sqlalchemy import func

    from app.models import SupportMessage, SupportTicket

    q = (
        db.query(SupportTicket, Organization)
        .join(Organization, Organization.id == SupportTicket.org_id)
        .order_by(SupportTicket.updated_at.desc())
    )
    if status:
        q = q.filter(SupportTicket.status == status.strip())
    rows = q.limit(200).all()
    ids = [t.id for t, _ in rows]
    counts: dict[str, int] = {}
    if ids:
        counts = dict(
            db.query(SupportMessage.ticket_id, func.count(SupportMessage.id))
            .filter(SupportMessage.ticket_id.in_(ids))
            .group_by(SupportMessage.ticket_id)
            .all()
        )
    return {
        "tickets": [
            {
                "id": t.id,
                "subject": t.subject,
                "status": t.status,
                "priority": t.priority,
                "category": t.category,
                "org_id": t.org_id,
                "org_name": o.name,
                "created_at": t.created_at.isoformat() if t.created_at else None,
                "updated_at": t.updated_at.isoformat() if t.updated_at else None,
                "message_count": int(counts.get(t.id, 0)),
            }
            for t, o in rows
        ]
    }


@router.get("/tickets/{ticket_id}")
def admin_get_ticket(
    ticket_id: str,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from sqlalchemy.orm import joinedload

    from app.models import SupportMessage, SupportTicket

    ticket = (
        db.query(SupportTicket)
        .options(joinedload(SupportTicket.messages))
        .filter(SupportTicket.id == ticket_id)
        .first()
    )
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد")
    org = db.get(Organization, ticket.org_id)
    return {
        "id": ticket.id,
        "subject": ticket.subject,
        "status": ticket.status,
        "priority": ticket.priority,
        "category": ticket.category,
        "org_id": ticket.org_id,
        "org_name": org.name if org else "",
        "created_at": ticket.created_at.isoformat() if ticket.created_at else None,
        "updated_at": ticket.updated_at.isoformat() if ticket.updated_at else None,
        "messages": [
            {
                "id": m.id,
                "sender_side": m.sender_side,
                "body": m.body,
                "user_name": (
                    (db.get(User, m.user_id).display_name or db.get(User, m.user_id).phone)
                    if m.user_id and db.get(User, m.user_id)
                    else "—"
                ),
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "attachment": (
                    {
                        "name": m.attachment_name or "attachment",
                        "mime": m.attachment_mime or "application/octet-stream",
                        "size": int(m.attachment_size or 0),
                        "url": f"/admin/tickets/{ticket.id}/messages/{m.id}/attachment",
                    }
                    if m.attachment_path
                    else None
                ),
            }
            for m in (ticket.messages or [])
        ],
    }


@router.get("/tickets/{ticket_id}/messages/{message_id}/attachment")
def admin_ticket_attachment(
    ticket_id: str,
    message_id: str,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from fastapi.responses import FileResponse

    from app.models import SupportMessage, SupportTicket
    from app.services.support_files import download_media_type, resolve_attachment

    ticket = db.get(SupportTicket, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد")
    message = db.get(SupportMessage, message_id)
    if not message or message.ticket_id != ticket.id:
        raise HTTPException(status_code=404, detail="پیام یافت نشد")
    path = resolve_attachment(message.attachment_path)
    if not path:
        raise HTTPException(status_code=404, detail="پیوست یافت نشد")
    return FileResponse(
        path,
        media_type=download_media_type(message.attachment_mime),
        filename=message.attachment_name or path.name,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=300",
        },
    )


class AdminTicketPatchIn(BaseModel):
    status: str | None = None
    priority: str | None = None


class AdminTicketMessageIn(BaseModel):
    body: str = Field(min_length=1)


@router.patch("/tickets/{ticket_id}")
def admin_patch_ticket(
    ticket_id: str,
    body: AdminTicketPatchIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.models import SupportTicket

    ticket = db.get(SupportTicket, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد")
    if body.status:
        if body.status not in ("open", "in_progress", "resolved", "closed"):
            raise HTTPException(status_code=400, detail="وضعیت نامعتبر")
        ticket.status = body.status
    if body.priority:
        if body.priority not in ("low", "normal", "high"):
            raise HTTPException(status_code=400, detail="اولویت نامعتبر")
        ticket.priority = body.priority
    ticket.updated_at = datetime.utcnow()
    db.add(ticket)
    db.commit()
    return {"ok": True, "id": ticket.id, "status": ticket.status, "priority": ticket.priority}


@router.post("/tickets/{ticket_id}/messages")
def admin_reply_ticket(
    ticket_id: str,
    body: AdminTicketMessageIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.models import SupportMessage, SupportTicket

    ticket = db.get(SupportTicket, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد")
    db.add(
        SupportMessage(
            ticket_id=ticket.id,
            user_id=auth.user.id,
            sender_side="platform",
            body=body.body.strip(),
        )
    )
    if ticket.status == "open":
        ticket.status = "in_progress"
    ticket.updated_at = datetime.utcnow()
    db.add(ticket)
    db.commit()
    return {"ok": True}


# ── Desktop allowlist ────────────────────────────────────────────
# A row here IS the entitlement: /api/router/session/check answers for a number because this
# table holds it. Nothing is typed into the exe, and nothing is signed.


def _who(row: Licence) -> str:
    return row.phone or f"ردیف {row.id[:8]}"


class LicenceIn(BaseModel):
    # Lifetime software licence keyed on the mobile number; no expiry/renewal.
    phone: str = Field(default="", max_length=32)
    holder: str = Field(default="", max_length=120)
    plan: str = Field(default="software_lifetime", min_length=2, max_length=40)
    months: int | None = Field(default=None, ge=1, le=120)
    note: str = Field(default="", max_length=400)


class LicencePatchIn(BaseModel):
    phone: str | None = Field(default=None, max_length=32)
    holder: str | None = Field(default=None, max_length=120)
    plan: str | None = Field(default=None, min_length=2, max_length=40)
    status: str | None = Field(default=None, pattern="^(active|revoked)$")
    note: str | None = Field(default=None, max_length=400)
    extend_days: int | None = Field(default=None, ge=1, le=3650)
    reset_device: bool | None = None


class MembershipGrantIn(BaseModel):
    phone: str = Field(default="", max_length=32)
    holder: str = Field(default="", max_length=120)
    months: int = Field(default=1, ge=1, le=36)
    note: str = Field(default="", max_length=400)
    org_id: str | None = Field(default=None, max_length=36)


class MembershipExtendIn(BaseModel):
    months: int = Field(default=1, ge=1, le=36)
    note: str = Field(default="", max_length=400)


class MembershipPatchIn(BaseModel):
    status: str | None = Field(default=None, pattern="^(active|cancelled)$")
    holder: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=400)


@router.get("/licences")
def admin_list_licences(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services.entitlements import row_out

    from app.services import membership_billing

    rows = db.query(Licence).order_by(Licence.created_at.desc()).limit(500).all()
    licences = []
    for r in rows:
        out = row_out(r, db)
        _stored, _lic, mem = membership_billing.resolve_customer(db, phone=r.phone)
        out["membership"] = membership_billing.membership_state(db, mem)
        licences.append(out)
    memberships = db.query(CustomerMembership).order_by(CustomerMembership.updated_at.desc()).limit(500).all()
    return {
        "ok": True,
        "count": len(rows),
        "active": sum(1 for r in rows if r.status == "active"),
        "revoked": sum(1 for r in rows if r.status == "revoked"),
        "seen": sum(1 for r in rows if r.last_seen_at),
        "licences": licences,
        "memberships": [membership_billing.membership_state(db, m) | {"holder": m.holder or "", "note": m.note or "", "org_id": m.org_id or ""} for m in memberships],
    }


@router.post("/licences")
def admin_create_licence(
    body: LicenceIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services import entitlements
    from app.services.entitlements import row_out

    # grant() normalizes and refuses a number that would entitle nobody
    row = entitlements.grant(
        db,
        phone=body.phone,
        holder=body.holder,
        plan=body.plan,
        months=body.months,
        note=body.note,
    )
    audit.record(
        db,
        "licence.issue",
        user_id=auth.user.id,
        message=f"اجازهٔ استفاده برای {_who(row)}" + (f" — «{row.holder}»" if row.holder else ""),
        meta={
            "licence_id": row.id,
            "phone": row.phone,
            "plan": row.plan,
            "expires_at": row.expires_at.isoformat(timespec="minutes") if row.expires_at else None,
        },
        commit=True,
    )
    return {"ok": True, "licence": row_out(row, db)}


@router.patch("/licences/{licence_id}")
def admin_patch_licence(
    licence_id: str,
    body: LicencePatchIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.plans import plan_exists
    from app.services import entitlements
    from app.services.entitlements import row_out

    row = db.get(Licence, licence_id)
    if not row:
        raise HTTPException(status_code=404, detail="مجوز پیدا نشد")
    data = body.model_dump(exclude_unset=True) if hasattr(body, "model_dump") else body.dict(exclude_unset=True)
    tracked = ("holder", "phone", "plan", "status", "note", "expires_at", "install_id")
    before = {name: getattr(row, name) for name in tracked}

    if data.get("holder") is not None:
        row.holder = str(data["holder"]).strip()[:120]
    if data.get("phone") is not None:
        row.phone = entitlements.stored_phone(data["phone"])
    if data.get("note") is not None:
        row.note = str(data["note"]).strip()[:400]
    if data.get("plan"):
        slug = str(data["plan"]).strip().lower()
        if not plan_exists(slug, db=db):
            raise HTTPException(status_code=400, detail=f"پلن «{slug}» تعریف نشده است")
        row.plan = slug
    if data.get("extend_days"):
        # Lifetime licence: expiry is never extended or enforced.
        _ = data["extend_days"]
    if data.get("status"):
        row.status = str(data["status"])
    if data.get("reset_device"):
        # The app re-binds it on its next check, so this only forgets which laptop it saw.
        row.install_id = ""
    row.updated_at = datetime.utcnow()
    db.add(row)
    changes = audit.diff(before, {name: getattr(row, name) for name in tracked})
    if changes:
        audit.record(
            db,
            "licence.update",
            user_id=auth.user.id,
            message=("لغو دسترسی " if row.status == "revoked" else "ویرایش دسترسی ") + _who(row),
            meta={"licence_id": row.id, "holder": row.holder, "changes": changes},
        )
    db.commit()
    db.refresh(row)
    return {"ok": True, "licence": row_out(row, db)}


@router.get("/memberships")
def admin_list_memberships(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services import membership_billing

    rows = db.query(CustomerMembership).order_by(CustomerMembership.updated_at.desc()).limit(500).all()
    out = []
    for m in rows:
        state = membership_billing.membership_state(db, m)
        periods = (
            db.query(MembershipPeriod)
            .filter(MembershipPeriod.membership_id == m.id)
            .order_by(MembershipPeriod.period_start.desc())
            .limit(12)
            .all()
        )
        out.append(
            {
                **state,
                "holder": m.holder or "",
                "org_id": m.org_id or "",
                "note": m.note or "",
                "periods": [
                    {
                        "id": p.id,
                        "period_start": p.period_start.isoformat() if p.period_start else None,
                        "period_end": p.period_end.isoformat() if p.period_end else None,
                        "status": p.status,
                        "payment_id": p.payment_id or "",
                    }
                    for p in periods
                ],
            }
        )
    return {"ok": True, "memberships": out}


@router.post("/memberships")
def admin_grant_membership(
    body: MembershipGrantIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services import membership_billing

    membership = membership_billing.grant_membership(
        db,
        phone=body.phone,
        holder=body.holder,
        org_id=(body.org_id or "").strip() or None,
        months=body.months,
        note=body.note,
    )
    audit.record(
        db,
        "membership.grant",
        user_id=auth.user.id,
        message=f"عضویت ماهانه برای {membership.phone}",
        meta={"membership_id": membership.id, "phone": membership.phone, "months": body.months},
        commit=True,
    )
    state = membership_billing.membership_state(db, membership)
    return {"ok": True, "membership": state | {"holder": membership.holder or ""}}


@router.post("/memberships/{membership_id}/extend")
def admin_extend_membership(
    membership_id: str,
    body: MembershipExtendIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services import membership_billing

    row = db.get(CustomerMembership, membership_id)
    if not row:
        raise HTTPException(status_code=404, detail="عضویت پیدا نشد")
    membership = membership_billing.grant_membership(
        db,
        phone=row.phone,
        holder=row.holder or "",
        org_id=row.org_id,
        user_id=row.user_id,
        months=body.months,
        note=body.note or "تمدید دستی توسط پشتیبانی",
    )
    audit.record(
        db,
        "membership.extend",
        user_id=auth.user.id,
        message=f"تمدید عضویت ماهانه برای {membership.phone}",
        meta={"membership_id": membership.id, "months": body.months},
        commit=True,
    )
    state = membership_billing.membership_state(db, membership)
    return {"ok": True, "membership": state | {"holder": membership.holder or ""}}


@router.patch("/memberships/{membership_id}")
def admin_patch_membership(
    membership_id: str,
    body: MembershipPatchIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    from app.services import membership_billing

    row = db.get(CustomerMembership, membership_id)
    if not row:
        raise HTTPException(status_code=404, detail="عضویت پیدا نشد")
    if body.holder is not None:
        row.holder = body.holder.strip()[:120]
    if body.note is not None:
        row.note = body.note.strip()[:400]
    if body.status == "cancelled":
        row.status = "cancelled"
        db.query(MembershipPeriod).filter(
            MembershipPeriod.membership_id == row.id,
            MembershipPeriod.status.in_(("active", "scheduled")),
        ).update({"status": "cancelled"}, synchronize_session=False)
    elif body.status == "active":
        row.status = "active"
    db.add(row)
    db.commit()
    db.refresh(row)
    if body.status == "active":
        membership_billing.refresh_membership(db, row)
    audit.record(
        db,
        "membership.update",
        user_id=auth.user.id,
        message=f"ویرایش عضویت {row.phone}",
        meta={"membership_id": row.id, "status": row.status},
        commit=True,
    )
    state = membership_billing.membership_state(db, row)
    return {"ok": True, "membership": state | {"holder": row.holder or ""}}


# ------------------------------------------------------------------ channel hosting (edge <-> server)


class EdgeHostingIn(BaseModel):
    hosting: str = Field(pattern="^(edge|server)$")


def _channel_value(acc: ChannelAccount) -> str:
    return str(getattr(acc.channel, "value", acc.channel))


def _auth_model(channel: str):
    """The table holding this channel's session, or None if the channel stores nothing.

    Imported here rather than at the top: admin.py is loaded by every worker boot and these three
    tables belong to the connectors, not to the platform admin surface.
    """
    from app.models import BaleAuthState, DivarAuthState, WaAuthState

    return {"whatsapp": WaAuthState, "divar": DivarAuthState, "bale": BaleAuthState}.get(channel)


@router.get("/edge/accounts")
def admin_list_edge_accounts(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    """Every channel line we know about, and whose machine is allowed to drive it.

    The migration board. `has_session` is the tell that matters when a line moves: each connector
    writes its pairing state back on every refresh, so a session row still sitting here after a
    move to edge is one the hosted connector had not released yet — re-issuing the move drops it.
    """
    from app.models import EdgeInstall

    rows = db.query(ChannelAccount).order_by(ChannelAccount.created_at.desc()).limit(500).all()
    orgs = {o.id: (o.name or "") for o in db.query(Organization).all()}
    installs = {}
    for i in db.query(EdgeInstall).all():
        if i.install_id:
            installs[i.install_id] = i
    accounts = []
    for acc in rows:
        channel = _channel_value(acc)
        model = _auth_model(channel)
        state = None
        if model is not None:
            state = db.query(model).filter(model.account_id == acc.id).first()
        machine = installs.get(acc.install_id or "")
        accounts.append(
            {
                "id": acc.id,
                "org": orgs.get(acc.org_id, ""),
                "channel": channel,
                "connector_type": acc.connector_type or "",
                "label": acc.label or "",
                "external_id": acc.external_id or "",
                "hosting": acc.hosting or "server",
                "install_id": acc.install_id or "",
                "machine": (machine.hostname or machine.install_id) if machine else "",
                "machine_seen_at": machine.last_seen_at.isoformat() if machine and machine.last_seen_at else None,
                "pairing_state": acc.pairing_state or "",
                "status": acc.status or "",
                "pair_error": acc.pair_error or "",
                "has_session": state is not None,
                "session_at": state.updated_at.isoformat() if state is not None and state.updated_at else None,
            }
        )
    return {
        "ok": True,
        "count": len(accounts),
        "edge": sum(1 for a in accounts if a["hosting"] == "edge"),
        "accounts": accounts,
    }


@router.post("/edge/accounts/{account_id}/hosting")
def admin_set_account_hosting(
    account_id: str,
    body: EdgeHostingIn,
    db: Session = Depends(get_db),
    auth: SuperAuthContext = Depends(get_super_auth),
):
    """Say which machine owns this line, and wipe the session on the other one.

    Deleting rather than handing over is the point. Two live Baileys sessions for one JID log each
    other out within seconds, and a Divar cookie or Bale token that leaves our database is a
    customer account handed to whoever finds the file. So the line goes dark on the side being left
    and comes back only by pairing again there.

    Flipping `hosting` is what cuts the hosted connectors off: the session lists and the job claims
    in wa_connector / bale_connector / divar_connector all filter it out, and the WhatsApp connector
    stops any session that vanished from its list. Re-sending the current value is not a no-op — it
    re-wipes a credential the connector re-saved while it was still winding down.
    """
    acc = db.get(ChannelAccount, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="کانال پیدا نشد")
    channel = _channel_value(acc)
    want = (body.hosting or "").strip().lower()
    before = acc.hosting or "server"

    deleted = 0
    model = _auth_model(channel)
    if model is not None:
        deleted = db.query(model).filter(model.account_id == acc.id).delete(synchronize_session=False)
    # qr_payload too: a QR left over from a pairing nobody will finish is worse than none, because
    # the panel would show a code that belongs to a session this server no longer holds.
    acc.qr_payload = ""
    acc.install_id = ""
    # Only when the line comes back here: an edge re-wipe leaves the mapping alone, because that
    # laptop is still pairing and pushing messages under it.
    if want == "server":
        acc.edge_client_id = ""
    acc.status = "offline"
    # Not qr_pending, even for a move to edge: the QR is drawn on the laptop's own panel now, and a
    # hosted row claiming to wait for a scan would wait for one this server can never serve. The
    # laptop reports its real state up on its next accounts/sync.
    acc.pairing_state = "disconnected"
    acc.pair_error = ""
    acc.hosting = want
    db.add(acc)
    db.commit()
    db.refresh(acc)
    audit.record(
        db,
        "channel.hosting",
        user_id=auth.user.id,
        message=(
            f"کانال {acc.external_id or acc.label or acc.id[:8]} → "
            + ("اجرا روی لپ‌تاپ مشتری" if want == "edge" else "اجرا روی سرور")
        ),
        meta={
            "account_id": acc.id,
            "channel": channel,
            "from": before,
            "to": want,
            "sessions_deleted": deleted,
        },
        commit=True,
    )
    return {
        "ok": True,
        "account_id": acc.id,
        "hosting": want,
        "changed": before != want,
        "sessions_deleted": deleted,
        "pairing_state": acc.pairing_state,
    }
