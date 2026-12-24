"""Google Gemini generateContent client."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx
from fastapi import HTTPException

from app.services import llm_trace

logger = logging.getLogger("gemini")

DEFAULT_MODEL = "gemini-2.0-flash"
REQUEST_TIMEOUT_SECONDS = 45.0


def _redact_log_text(value: str, api_key: str) -> str:
    text = (value or "").replace(api_key, "[REDACTED]") if api_key else (value or "")
    text = re.sub(r"(?i)(bearer\s+)[^\s,;]+", r"\1[REDACTED]", text)
    text = re.sub(r"(?i)(https?://[^\s?#]+)\?[^\s#]*", r"\1?[REDACTED]", text)
    text = re.sub(r"(?i)([?&](?:key|api_key|token)=)[^&\s]+", r"\1[REDACTED]", text)
    return re.sub(
        r"""(?i)(["']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret)["']?\s*[:=]\s*["']?)[^,\s"'&}]+""",
        r"\1[REDACTED]",
        text,
    )


def list_models(*, api_key: str, timeout: float = 20.0) -> list[str]:
    """GET v1beta/models — the model ids this key can call with generateContent."""
    key = (api_key or "").strip()
    if not key:
        raise HTTPException(
            status_code=503,
            detail="کلید Gemini تنظیم نشده — از سوپر ادمین → تنظیمات AI وارد کنید",
        )
    url = "https://generativelanguage.googleapis.com/v1beta/models"
    try:
        with httpx.Client(timeout=timeout) as client:
            res = client.get(url, params={"key": key, "pageSize": 200})
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail="ارتباط با Gemini برقرار نشد") from e
    if res.status_code >= 400:
        raise HTTPException(
            status_code=502, detail="خطا از سرویس Gemini — کلید را بررسی کنید"
        )
    try:
        items = res.json().get("models") or []
    except (ValueError, AttributeError):
        raise HTTPException(status_code=502, detail="پاسخ نامعتبر از Gemini") from None
    names: list[str] = []
    for m in items:
        if not isinstance(m, dict):
            continue
        methods = m.get("supportedGenerationMethods") or []
        if methods and "generateContent" not in methods:
            continue
        name = str(m.get("name") or "").split("/", 1)[-1].strip()
        if name:
            names.append(name)
    return sorted(set(names))


def generate_text(
    *,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.4,
    max_output_tokens: int = 1024,
) -> str:
    key = (api_key or "").strip()
    if not key:
        raise HTTPException(
            status_code=503,
            detail="کلید Gemini تنظیم نشده — از سوپر ادمین → تنظیمات AI وارد کنید",
        )
    model_id = (model or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_id}:generateContent"
    )
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
        },
    }
    sys = (system_prompt or "").strip()
    if sys:
        payload["system_instruction"] = {"parts": [{"text": sys}]}

    llm_trace.emit(
        "request",
        provider="gemini",
        model=model_id,
        method="POST",
        url=url,
        timeout_s=float(REQUEST_TIMEOUT_SECONDS),
        headers={"Content-Type": "application/json", "x-goog-api-key": "[REDACTED] · ?key=[REDACTED]"},
        payload=json.dumps(payload, ensure_ascii=False, indent=2),
    )

    try:
        logger.info("gemini.client_create timeout_seconds=%s", REQUEST_TIMEOUT_SECONDS)
        with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            attempt_started = time.perf_counter()
            logger.info("gemini.attempt_started attempt=1/1")
            try:
                res = client.post(url, params={"key": key}, json=payload)
            except Exception as exc:
                llm_trace.emit(
                    "error",
                    attempt=1,
                    max_attempts=1,
                    duration_ms=round((time.perf_counter() - attempt_started) * 1000, 2),
                    error_type=type(exc).__name__,
                    message=_redact_log_text(str(exc), key),
                    hint="ارتباط با Gemini برقرار نشد",
                )
                logger.error(
                    "gemini.attempt_exception attempt=1/1 duration_ms=%.2f "
                    "exception_type=%s message=%s",
                    (time.perf_counter() - attempt_started) * 1000,
                    type(exc).__name__,
                    _redact_log_text(str(exc), key),
                )
                raise
            logger.info(
                "gemini.attempt_finished attempt=1/1 status_code=%s duration_ms=%.2f",
                res.status_code,
                (time.perf_counter() - attempt_started) * 1000,
            )
            llm_trace.emit(
                "response",
                attempt=1,
                max_attempts=1,
                status_code=res.status_code,
                duration_ms=round((time.perf_counter() - attempt_started) * 1000, 2),
                body=_redact_log_text((res.text or "")[:2000], key),
            )
    except httpx.HTTPError as e:
        llm_trace.emit(
            "error",
            error_type=type(e).__name__,
            message=_redact_log_text(str(e), key),
            hint="ارتباط با Gemini برقرار نشد",
        )
        logger.error(
            "gemini.network_error exception_type=%s message=%s",
            type(e).__name__,
            _redact_log_text(str(e), key),
        )
        raise HTTPException(status_code=502, detail="ارتباط با Gemini برقرار نشد") from e
    except Exception as e:
        llm_trace.emit(
            "error",
            error_type=type(e).__name__,
            message=_redact_log_text(str(e), key),
        )
        logger.error(
            "gemini.unexpected_exception exception_type=%s message=%s",
            type(e).__name__,
            _redact_log_text(str(e), key),
        )
        raise

    if res.status_code >= 400:
        llm_trace.emit(
            "error",
            status_code=res.status_code,
            message=_redact_log_text(res.text[:500], key),
            hint="خطا از سرویس Gemini — کلید/مدل را بررسی کنید",
        )
        logger.error(
            "gemini.provider_error status_code=%s response=%s",
            res.status_code,
            _redact_log_text(res.text[:500], key),
        )
        raise HTTPException(
            status_code=502,
            detail="خطا از سرویس Gemini — کلید/مدل را بررسی کنید",
        )

    data = res.json()
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(str(p.get("text") or "") for p in parts).strip()
    except (KeyError, IndexError, TypeError):
        llm_trace.emit(
            "error",
            status_code=res.status_code,
            message=(res.text or "")[:500],
            hint="پاسخ نامعتبر از Gemini (ساختار candidates یافت نشد)",
        )
        logger.error("gemini unexpected response status_code=%s", res.status_code)
        raise HTTPException(status_code=502, detail="پاسخ نامعتبر از Gemini")

    if not text:
        llm_trace.emit("error", status_code=res.status_code, hint="Gemini پاسخ خالی برگرداند")
        raise HTTPException(status_code=502, detail="Gemini پاسخ خالی برگرداند")
    llm_trace.emit("done", status_code=res.status_code, reply_chars=len(text))
    return text
