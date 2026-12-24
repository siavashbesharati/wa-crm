"""Web-only one-time 24-hour trial endpoints."""

from __future__ import annotations

import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import AuthContext, get_auth, is_demo_org, require_roles
from app.models import MemberRole
from app.services import membership_billing, trial

router = APIRouter(prefix="/trial", tags=["trial"])

_RATE_LOCK = threading.Lock()
_RATE_HITS: dict[str, list[float]] = {}


def _client_ip(request: Request) -> str:
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "") or ""


def _guard_ip_rate(request: Request, *, limit: int = 20, window_seconds: int = 600) -> None:
    ip = _client_ip(request)
    if not ip:
        return
    now = time.monotonic()
    with _RATE_LOCK:
        hits = [t for t in _RATE_HITS.get(ip, []) if now - t < window_seconds]
        if len(hits) >= limit:
            _RATE_HITS[ip] = hits
            raise HTTPException(status_code=429, detail="درخواست‌های زیاد — کمی بعد دوباره تلاش کنید")
        hits.append(now)
        _RATE_HITS[ip] = hits


@router.get("/status")
def trial_status(
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    phone = (getattr(auth.user, "phone", None) or "").strip() or membership_billing.org_owner_phone(
        db, auth.org.id
    )
    out = trial.trial_status(
        db, phone=phone, user_id=auth.user.id, org_id=auth.org.id
    )
    return {"ok": True, **out}


@router.post("/start")
def trial_start(
    request: Request,
    auth: AuthContext = Depends(require_roles(MemberRole.owner)),
    db: Session = Depends(get_db),
):
    if get_settings().is_desktop:
        raise HTTPException(status_code=404, detail="Not found")
    if getattr(auth.user, "is_platform_admin", False) or is_demo_org(auth.org):
        raise HTTPException(
            status_code=403, detail="دوره آزمایشی برای حساب‌های نمایشی و مدیریتی فعال نیست"
        )
    _guard_ip_rate(request)
    phone = (getattr(auth.user, "phone", None) or "").strip() or membership_billing.org_owner_phone(
        db, auth.org.id
    )
    if not phone:
        raise HTTPException(
            status_code=400, detail="شماره موبایل حساب برای شروع دوره آزمایشی مشخص نیست"
        )
    existing = trial.get_trial(
        db, phone=phone, user_id=auth.user.id, org_id=auth.org.id
    )
    if existing:
        state = trial.trial_state(db, existing)
        if state.get("active"):
            return {"ok": True, "created": False, "trial": state}
        raise HTTPException(
            status_code=409, detail="دوره آزمایشی قبلاً برای این حساب استفاده شده است"
        )
    row, created = trial.start_trial(
        db,
        phone=phone,
        user_id=auth.user.id,
        org_id=auth.org.id,
        source="web",
        start_ip=_client_ip(request),
    )
    state = trial.trial_state(db, row)
    if not created and not state.get("active"):
        raise HTTPException(
            status_code=409, detail="دوره آزمایشی قبلاً برای این حساب استفاده شده است"
        )
    return {"ok": True, "created": created, "trial": state}
