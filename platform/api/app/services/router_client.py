"""Desktop client for the hosted Bidar router (bidar-app.ir/api/router).

The packaged Windows app holds no sms.ir or LLM API keys. Login OTP and AI calls are
sent to the hosted router; the bearer token issued after a successful OTP is stored
encrypted in the local database and attached to every router request.
"""

from __future__ import annotations

import logging
import time

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import PlatformSetting
from app.services.wa_crypto import decrypt_text, encrypt_text

logger = logging.getLogger("router_client")

ROUTER_SESSION_KEY = "router_session"


def _base() -> str:
    base = (get_settings().router_base_url or "").strip().rstrip("/")
    if not base:
        raise HTTPException(status_code=503, detail="آدرس روتر بیدار تنظیم نشده است")
    return base


def _post(
    path: str,
    payload: dict,
    *,
    token: str | None = None,
    timeout: float = 20.0,
) -> dict:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{_base()}{path}"
    try:
        with httpx.Client(timeout=timeout) as client:
            res = client.post(url, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        logger.warning("router request failed path=%s error=%s", path, type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="ارتباط با روتر بیدار برقرار نشد — اتصال اینترنت را بررسی کنید",
        ) from exc

    if res.status_code >= 400:
        detail = ""
        try:
            body = res.json()
            if isinstance(body, dict) and isinstance(body.get("detail"), str):
                detail = body["detail"].strip()
        except ValueError:
            pass
        if not detail:
            detail = "خطا از روتر بیدار"
        status = res.status_code if 400 <= res.status_code < 600 else 502
        raise HTTPException(status_code=status, detail=detail[:300])

    try:
        data = res.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="پاسخ نامعتبر از روتر بیدار") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=502, detail="پاسخ نامعتبر از روتر بیدار")
    return data


def save_router_session(db: Session, *, token: str, phone: str) -> None:
    value = {
        "phone": phone,
        "token_enc": encrypt_text(token),
        "saved_at": int(time.time()),
    }
    row = db.get(PlatformSetting, ROUTER_SESSION_KEY)
    if row is None:
        db.add(PlatformSetting(key=ROUTER_SESSION_KEY, value=value))
    else:
        row.value = value
        db.add(row)
    db.commit()


def get_router_session(db: Session) -> dict | None:
    row = db.get(PlatformSetting, ROUTER_SESSION_KEY)
    if row is None or not isinstance(row.value, dict):
        return None
    token = decrypt_text(str(row.value.get("token_enc") or ""))
    if not token:
        return None
    return {"token": token, "phone": str(row.value.get("phone") or "")}


def current_router_session(db: Session | None = None) -> dict | None:
    if db is not None:
        return get_router_session(db)
    from app.database import SessionLocal

    local = SessionLocal()
    try:
        return get_router_session(local)
    finally:
        local.close()


def clear_router_session(db: Session) -> str | None:
    row = db.get(PlatformSetting, ROUTER_SESSION_KEY)
    if row is None:
        return None
    old = decrypt_text(str((row.value or {}).get("token_enc") or "")) if isinstance(row.value, dict) else ""
    db.delete(row)
    db.commit()
    return old or None


def otp_request(phone: str) -> dict:
    return _post("/router/otp/request", {"phone": phone}, timeout=20.0)


def otp_verify(phone: str, code: str) -> dict:
    data = _post("/router/otp/verify", {"phone": phone, "code": code}, timeout=20.0)
    if not str(data.get("router_token") or ""):
        raise HTTPException(status_code=502, detail="پاسخ نامعتبر از روتر بیدار")
    return data


def llm_chat(
    *,
    token: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float | None = None,
) -> dict:
    payload: dict = {
        "system_prompt": (system_prompt or "")[:12000],
        "user_prompt": (user_prompt or "")[:30000],
    }
    if temperature is not None:
        payload["temperature"] = max(0.0, min(1.5, float(temperature)))
    return _post("/router/llm/chat", payload, token=token, timeout=120.0)


def session_check(*, token: str, install_id: str) -> dict:
    """Ask the router whether this number is still on the allowlist (see entitlement_keeper)."""
    return _post("/router/session/check", {"install_id": install_id[:64]}, token=token, timeout=15.0)


def logout(token: str) -> None:
    try:
        _post("/router/logout", {}, token=token, timeout=10.0)
    except HTTPException:
        pass
