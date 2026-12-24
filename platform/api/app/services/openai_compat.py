"""OpenAI-compatible chat completions (OpenAI, Groq, xAI, Together, …)."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx
from fastapi import HTTPException

from app.services import llm_trace

logger = logging.getLogger("openai_compat")

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
RATE_LIMIT_RETRIES = 4

# Common presets for the admin UI / docs
PROVIDER_PRESETS = {
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
    },
    "xai": {
        "label": "xAI Grok",
        "base_url": "https://api.x.ai/v1",
        "model": "grok-2-latest",
    },
}


def _normalize_base_url(base_url: str) -> str:
    url = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    if not url:
        url = DEFAULT_BASE_URL
    # Accept either …/v1 or full host; chat path is /chat/completions
    return url


def _parse_retry_seconds(body: str) -> float:
    """Groq/OpenAI rate-limit bodies often say 'try again in 1.02s'."""
    m = re.search(r"try again in\s+([\d.]+)\s*s", body or "", re.I)
    if not m:
        return 0.0
    try:
        return max(0.5, float(m.group(1)))
    except ValueError:
        return 0.0


def _provider_error_detail(status: int, body: str) -> str:
    text = (body or "").strip()
    if status == 429 or "rate_limit" in text.lower():
        wait = _parse_retry_seconds(text)
        if wait:
            return f"محدودیت نرخ Groq/API — دوباره بعد از {wait:.1f} ثانیه"
        return "محدودیت نرخ Groq/API (rate limit)"
    if status == 401:
        return "کلید API نامعتبر است"
    if status == 404 and "model" in text.lower():
        return "مدل AI یافت نشد — نام مدل را در سوپرادمین بررسی کنید"
    if text:
        return text[:240]
    return "خطا از سرویس AI — کلید، Base URL یا مدل را بررسی کنید"


def _redact_log_text(value: str, api_key: str) -> str:
    text = (value or "").replace(api_key, "[REDACTED]") if api_key else (value or "")
    text = re.sub(r"(?i)(bearer\s+)[^\s,;]+", r"\1[REDACTED]", text)
    text = re.sub(r"(?i)(https?://[^\s?#]+)\?[^\s#]*", r"\1?[REDACTED]", text)
    return re.sub(
        r"""(?i)(["']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret)["']?\s*[:=]\s*["']?)[^,\s"'&}]+""",
        r"\1[REDACTED]",
        text,
    )


def list_models(*, api_key: str, base_url: str, timeout: float = 20.0) -> list[str]:
    """GET {base_url}/models — the ids the key is allowed to use."""
    key = (api_key or "").strip()
    if not key:
        raise HTTPException(status_code=503, detail="کلید API تنظیم نشده است")
    root = _normalize_base_url(base_url)
    url = f"{root}/models"
    try:
        with httpx.Client(timeout=timeout) as client:
            res = client.get(url, headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail="ارتباط با سرویس AI برقرار نشد") from e
    if res.status_code >= 400:
        raise HTTPException(
            status_code=502, detail=_provider_error_detail(res.status_code, res.text or "")
        )
    try:
        items = res.json().get("data") or []
    except (ValueError, AttributeError):
        raise HTTPException(status_code=502, detail="پاسخ نامعتبر از سرویس AI") from None
    ids = [
        str(m.get("id")).strip()
        for m in items
        if isinstance(m, dict) and str(m.get("id") or "").strip()
    ]
    return sorted(set(ids))


def chat_completion(
    *,
    api_key: str,
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.4,
    max_tokens: int = 2048,
    top_p: float = 1.0,
    reasoning_effort: str | None = None,
    timeout: float = 60.0,
) -> str:
    key = (api_key or "").strip()
    if not key:
        raise HTTPException(
            status_code=503,
            detail="کلید API تنظیم نشده — از سوپر ادمین → تنظیمات AI وارد کنید",
        )
    model_id = (model or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    root = _normalize_base_url(base_url)
    url = f"{root}/chat/completions"

    messages: list[dict[str, str]] = []
    sys = (system_prompt or "").strip()
    if sys:
        messages.append({"role": "system", "content": sys})
    messages.append({"role": "user", "content": (user_prompt or "").strip()})

    payload: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
        "top_p": float(top_p),
        "stream": False,
    }
    effort = (reasoning_effort or "").strip()
    if effort:
        # Supported by some Groq / reasoning models; ignored by others if rejected we strip below
        payload["reasoning_effort"] = effort

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    llm_trace.emit(
        "request",
        provider="openai_compatible",
        model=model_id,
        method="POST",
        url=url,
        timeout_s=float(timeout),
        headers={"Authorization": "Bearer [REDACTED]", "Content-Type": "application/json"},
        payload=json.dumps(payload, ensure_ascii=False, indent=2),
    )

    try:
        logger.info("openai_compat.client_create timeout_seconds=%s", timeout)
        with httpx.Client(timeout=timeout) as client:
            res = None
            for attempt in range(RATE_LIMIT_RETRIES):
                attempt_number = attempt + 1
                attempt_started = time.perf_counter()
                logger.info(
                    "openai_compat.attempt_started attempt=%s/%s phase=chat_completion",
                    attempt_number,
                    RATE_LIMIT_RETRIES,
                )
                try:
                    res = client.post(url, headers=headers, json=payload)
                except Exception as exc:
                    llm_trace.emit(
                        "error",
                        attempt=attempt_number,
                        max_attempts=RATE_LIMIT_RETRIES,
                        phase="chat_completion",
                        duration_ms=round((time.perf_counter() - attempt_started) * 1000, 2),
                        error_type=type(exc).__name__,
                        message=_redact_log_text(str(exc), key),
                        hint="ارتباط با سرویس LLM برقرار نشد",
                    )
                    logger.error(
                        "openai_compat.attempt_exception attempt=%s/%s duration_ms=%.2f "
                        "exception_type=%s message=%s",
                        attempt_number,
                        RATE_LIMIT_RETRIES,
                        (time.perf_counter() - attempt_started) * 1000,
                        type(exc).__name__,
                        _redact_log_text(str(exc), key),
                    )
                    raise
                logger.info(
                    "openai_compat.attempt_finished attempt=%s/%s status_code=%s duration_ms=%.2f",
                    attempt_number,
                    RATE_LIMIT_RETRIES,
                    res.status_code,
                    (time.perf_counter() - attempt_started) * 1000,
                )
                llm_trace.emit(
                    "response",
                    attempt=attempt_number,
                    max_attempts=RATE_LIMIT_RETRIES,
                    phase="chat_completion",
                    status_code=res.status_code,
                    duration_ms=round((time.perf_counter() - attempt_started) * 1000, 2),
                    body=_redact_log_text((res.text or "")[:2000], key),
                )
                # Some gateways reject unknown fields — retry without reasoning_effort
                if res.status_code >= 400 and effort and "reasoning" in (res.text or "").lower():
                    logger.warning(
                        "openai_compat.retry_scheduled attempt=%s/%s reason=unsupported_reasoning_effort",
                        attempt_number,
                        RATE_LIMIT_RETRIES,
                    )
                    payload.pop("reasoning_effort", None)
                    fallback_started = time.perf_counter()
                    llm_trace.emit(
                        "retry",
                        attempt=attempt_number,
                        reason="unsupported_reasoning_effort",
                        hint="حذف reasoning_effort و تلاش دوباره",
                    )
                    logger.info(
                        "openai_compat.attempt_started attempt=%s/%s phase=without_reasoning_effort",
                        attempt_number,
                        RATE_LIMIT_RETRIES,
                    )
                    try:
                        res = client.post(url, headers=headers, json=payload)
                    except Exception as exc:
                        llm_trace.emit(
                            "error",
                            attempt=attempt_number,
                            phase="without_reasoning_effort",
                            duration_ms=round((time.perf_counter() - fallback_started) * 1000, 2),
                            error_type=type(exc).__name__,
                            message=_redact_log_text(str(exc), key),
                            hint="ارتباط با سرویس LLM برقرار نشد",
                        )
                        logger.error(
                            "openai_compat.attempt_exception attempt=%s/%s "
                            "duration_ms=%.2f exception_type=%s message=%s",
                            attempt_number,
                            RATE_LIMIT_RETRIES,
                            (time.perf_counter() - fallback_started) * 1000,
                            type(exc).__name__,
                            _redact_log_text(str(exc), key),
                        )
                        raise
                    logger.info(
                        "openai_compat.attempt_finished attempt=%s/%s phase=without_reasoning_effort "
                        "status_code=%s duration_ms=%.2f",
                        attempt_number,
                        RATE_LIMIT_RETRIES,
                        res.status_code,
                        (time.perf_counter() - fallback_started) * 1000,
                    )
                    llm_trace.emit(
                        "response",
                        attempt=attempt_number,
                        phase="without_reasoning_effort",
                        status_code=res.status_code,
                        duration_ms=round((time.perf_counter() - fallback_started) * 1000, 2),
                        body=_redact_log_text((res.text or "")[:2000], key),
                    )
                if res.status_code == 429 and attempt < RATE_LIMIT_RETRIES - 1:
                    wait = _parse_retry_seconds(res.text or "")
                    if not wait:
                        wait = min(8.0, 1.5 * (attempt + 1))
                    llm_trace.emit(
                        "retry",
                        attempt=attempt_number,
                        max_attempts=RATE_LIMIT_RETRIES,
                        reason="rate_limit",
                        wait_s=round(wait, 2),
                    )
                    logger.warning(
                        "openai_compat.retry_scheduled attempt=%s/%s reason=rate_limit sleep_seconds=%.1f",
                        attempt_number,
                        RATE_LIMIT_RETRIES,
                        wait,
                    )
                    sleep_started = time.perf_counter()
                    time.sleep(wait)
                    logger.info(
                        "openai_compat.retry_sleep_finished attempt=%s/%s "
                        "duration_ms=%.2f requested_seconds=%.2f",
                        attempt_number,
                        RATE_LIMIT_RETRIES,
                        (time.perf_counter() - sleep_started) * 1000,
                        wait,
                    )
                    continue
                break
    except httpx.HTTPError as e:
        llm_trace.emit(
            "error",
            error_type=type(e).__name__,
            message=_redact_log_text(str(e), key),
            hint="ارتباط با سرویس AI برقرار نشد",
        )
        logger.error(
            "openai_compat.network_error exception_type=%s message=%s",
            type(e).__name__,
            _redact_log_text(str(e), key),
        )
        raise HTTPException(status_code=502, detail="ارتباط با سرویس AI برقرار نشد") from e
    except Exception as e:
        llm_trace.emit(
            "error",
            error_type=type(e).__name__,
            message=_redact_log_text(str(e), key),
        )
        logger.error(
            "openai_compat.unexpected_exception exception_type=%s message=%s",
            type(e).__name__,
            _redact_log_text(str(e), key),
        )
        raise

    assert res is not None
    if res.status_code >= 400:
        detail = _provider_error_detail(res.status_code, res.text or "")
        llm_trace.emit(
            "error",
            status_code=res.status_code,
            message=_redact_log_text(res.text[:500], key),
            hint=detail,
        )
        logger.error(
            "openai_compat.provider_error status_code=%s response=%s",
            res.status_code,
            _redact_log_text(res.text[:500], key),
        )
        raise HTTPException(status_code=502, detail=detail)

    data = res.json()
    try:
        choice = data["choices"][0]
        msg = choice.get("message") or {}
        text = (msg.get("content") or "").strip()
        if not text:
            # rare: some models put text in refusal / reasoning fields
            text = (msg.get("reasoning") or choice.get("text") or "").strip()
    except (KeyError, IndexError, TypeError):
        llm_trace.emit(
            "error",
            status_code=res.status_code,
            message=(res.text or "")[:500],
            hint="پاسخ نامعتبر از سرویس AI (ساختار choices یافت نشد)",
        )
        logger.error("openai-compat unexpected response status_code=%s", res.status_code)
        raise HTTPException(status_code=502, detail="پاسخ نامعتبر از سرویس AI")

    if not text:
        llm_trace.emit("error", status_code=res.status_code, hint="سرویس AI پاسخ خالی برگرداند")
        raise HTTPException(status_code=502, detail="سرویس AI پاسخ خالی برگرداند")
    llm_trace.emit("done", status_code=res.status_code, reply_chars=len(text))
    return text
