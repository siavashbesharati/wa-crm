"""Hosted router for desktop clients — SMS OTP and metered LLM pass-through.

Every request a packaged desktop app cannot serve locally (SMS, AI, ...) goes through
this module on bidar-app.ir, so provider keys stay on the server and never ship in the
exe. Authentication is the bearer token issued after a successful phone OTP; tokens are
stored as SHA-256 hashes and can be revoked. The endpoints are disabled in the desktop
edition (there the router is reached over HTTPS, not served).
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import RouterToken
from app.services import entitlements, licensing
from app.services.otp import consume_otp, issue_otp
from app.services.phone import normalize_phone_for_storage

router = APIRouter(prefix="/router", tags=["router"])

_IP_LOCK = threading.Lock()
_IP_HITS: dict[str, list[float]] = {}
_IP_WINDOW_SEC = 600
_IP_MAX_REQUESTS = 10


class RouterOtpRequestIn(BaseModel):
    phone: str = Field(min_length=3, max_length=32)


class RouterOtpVerifyIn(BaseModel):
    phone: str = Field(min_length=3, max_length=32)
    code: str = Field(min_length=4, max_length=12)


class RouterLlmChatIn(BaseModel):
    system_prompt: str = Field(default="", max_length=12000)
    user_prompt: str = Field(min_length=1, max_length=30000)
    temperature: float | None = Field(default=None, ge=0.0, le=1.5)


class RouterSessionCheckIn(BaseModel):
    install_id: str = Field(default="", max_length=64)


def _hosted_only() -> None:
    if get_settings().is_desktop:
        raise HTTPException(status_code=404, detail="در دسترس نیست")


def _normalize_phone(raw: str) -> str:
    phone = normalize_phone_for_storage(raw)
    if not phone:
        phone = "".join(ch for ch in (raw or "") if ch.isdigit() or ch == "+")
    if len(phone) < 8:
        raise HTTPException(status_code=400, detail="شماره موبایل نامعتبر است")
    return phone


def _client_ip(request: Request) -> str:
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


def _rate_limit_ip(request: Request) -> None:
    ip = _client_ip(request)
    now = time.time()
    with _IP_LOCK:
        hits = [t for t in _IP_HITS.get(ip, []) if now - t < _IP_WINDOW_SEC]
        if len(hits) >= _IP_MAX_REQUESTS:
            _IP_HITS[ip] = hits
            raise HTTPException(
                status_code=429,
                detail="تعداد درخواست‌های کد تأیید زیاد است — کمی بعد دوباره تلاش کنید",
            )
        hits.append(now)
        _IP_HITS[ip] = hits


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_router_auth(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> RouterToken:
    _hosted_only()
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="احراز هویت لازم است")
    raw = authorization.split(" ", 1)[1].strip()
    if len(raw) < 16:
        raise HTTPException(status_code=401, detail="توکن نامعتبر است")
    row = (
        db.query(RouterToken)
        .filter(
            RouterToken.token_hash == _hash_token(raw),
            RouterToken.revoked.is_(False),
            RouterToken.expires_at > datetime.utcnow(),
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=401, detail="نشست منقضی شده — دوباره با پیامک وارد شوید")
    row.last_seen_at = datetime.utcnow()
    db.add(row)
    db.commit()
    return row


@router.post("/otp/request")
def router_otp_request(body: RouterOtpRequestIn, request: Request, db: Session = Depends(get_db)):
    _hosted_only()
    _rate_limit_ip(request)
    phone = _normalize_phone(body.phone)
    issue_otp(db, phone)
    return {"ok": True, "message": "کد تأیید پیامک شد"}


@router.post("/otp/verify")
def router_otp_verify(body: RouterOtpVerifyIn, request: Request, db: Session = Depends(get_db)):
    _hosted_only()
    _rate_limit_ip(request)
    phone = _normalize_phone(body.phone)
    consume_otp(db, phone, body.code)
    raw = secrets.token_urlsafe(32)
    days = max(1, int(get_settings().router_token_days or 365))
    db.add(
        RouterToken(
            phone=phone,
            token_hash=_hash_token(raw),
            expires_at=datetime.utcnow() + timedelta(days=days),
        )
    )
    db.commit()
    return {"ok": True, "router_token": raw, "phone": phone}


@router.get("/me")
def router_me(auth: RouterToken = Depends(get_router_auth)):
    return {
        "ok": True,
        "phone": auth.phone,
        "expires_at": auth.expires_at.isoformat() if auth.expires_at else None,
    }


@router.post("/logout")
def router_logout(auth: RouterToken = Depends(get_router_auth), db: Session = Depends(get_db)):
    auth.revoked = True
    db.add(auth)
    db.commit()
    return {"ok": True}


@router.post("/session/check")
def router_session_check(
    body: RouterSessionCheckIn,
    auth: RouterToken = Depends(get_router_auth),
    db: Session = Depends(get_db),
):
    """Ask the hosted router, on the exe's 30-minute timer, whether this number is still allowed.

    The phone comes from the bearer token the OTP issued, never from the body — an unauthenticated
    `{phone}` oracle would answer "is this number a Bidar customer?". That is also why there is no
    per-IP limiter here: several installs behind one office NAT poll this every 30 minutes, and
    `get_router_auth` has already rejected anyone without a verified session. A revoked number is a
    200 with `valid:false`; only a dead session is a 401, which is the desktop's signal to log in.
    """
    _hosted_only()
    return entitlements.check(db, auth.phone, body.install_id)


@router.post("/llm/chat")
def router_llm_chat(
    body: RouterLlmChatIn,
    auth: RouterToken = Depends(get_router_auth),
    db: Session = Depends(get_db),
):
    from app.services.ai_reply import generate_llm_text, get_platform_ai_settings, llm_is_configured

    settings = get_settings()
    entitlements.guard_llm(db, auth.phone)
    today = datetime.now().strftime("%Y-%m-%d")
    if auth.usage_day != today:
        auth.usage_day = today
        auth.llm_calls = 0
    limit = int(settings.router_llm_daily_limit or 0)
    if limit > 0 and int(auth.llm_calls or 0) >= limit:
        raise HTTPException(status_code=402, detail="سهمیه روزانه هوش مصنوعی تمام شده است")
    auth.llm_calls = int(auth.llm_calls or 0) + 1
    db.add(auth)
    db.commit()

    platform = get_platform_ai_settings(db)
    if not llm_is_configured(platform):
        raise HTTPException(status_code=503, detail="سرویس هوش مصنوعی روی سرور پیکربندی نشده است")
    try:
        out = generate_llm_text(
            platform,
            system_prompt=body.system_prompt,
            user_prompt=body.user_prompt,
            temperature=body.temperature,
        )
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "ok": True,
        "reply": str(out.get("reply") or ""),
        "provider": str(out.get("provider") or "router"),
        "model": str(out.get("model") or ""),
    }


# ── desktop licences ──────────────────────────────────────────────────────────
# The phone a licence binds to is always auth.phone — the number the OTP actually proved.
# Taking it from the request body would let anyone bind a key they guessed to any owner.


class LicenceActivateIn(BaseModel):
    key: str = Field(min_length=6, max_length=40)
    install_id: str = Field(min_length=4, max_length=64)
    app_version: str = Field(default="", max_length=24)


class LicenceTicketIn(BaseModel):
    ticket: str = Field(min_length=16, max_length=4000)
    install_id: str = Field(default="", max_length=64)


@router.get("/licence/public-key")
def router_licence_public_key():
    """Public half of the signing pair, for bundling into the desktop payload."""
    _hosted_only()
    return {"ok": True, "alg": "RS256", "pem": licensing.public_pem()}


@router.post("/licence/activate")
def router_licence_activate(
    body: LicenceActivateIn,
    request: Request,
    auth: RouterToken = Depends(get_router_auth),
    db: Session = Depends(get_db),
):
    _rate_limit_ip(request)
    return licensing.activate(db, key=body.key, phone=auth.phone, install_id=body.install_id)


@router.post("/licence/validate")
def router_licence_validate(
    body: LicenceTicketIn,
    request: Request,
    auth: RouterToken = Depends(get_router_auth),
    db: Session = Depends(get_db),
):
    """Re-issue a ticket, so a revoked or reassigned licence stops working once online."""
    _rate_limit_ip(request)
    return licensing.validate(db, ticket=body.ticket, install_id=body.install_id)


@router.post("/licence/deactivate")
def router_licence_deactivate(
    body: LicenceTicketIn,
    request: Request,
    auth: RouterToken = Depends(get_router_auth),
    db: Session = Depends(get_db),
):
    """Release this machine's slot; the licence stays bound to the same phone."""
    _rate_limit_ip(request)
    return licensing.deactivate(db, ticket=body.ticket, phone=auth.phone)
