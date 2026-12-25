"""گفتار به متن فارسی — voice notes to text through the platform AI provider.

WhatsApp delivers inbound voice notes as `data:audio/…;base64` on `Message.media_url`, and the
message body stays the `[پیام صوتی]` placeholder, so the auto-reply guard in the worker drops the
whole conversation turn. This module turns those bytes into Persian text using the same
OpenAI-compatible endpoint the chat already uses (`POST {base_url}/audio/transcriptions`).

Nothing is billed blindly: every call is metered into `stt_events` with the audio seconds the
provider reported and the Toman cost derived from `prices` (per minute of audio), so the super
admin can compare whisper-1 against scribe_v3 on real notes.
"""

from __future__ import annotations

import logging
import re
import time

import httpx

logger = logging.getLogger("stt")

DEFAULT_MODEL = "whisper-1"
DEFAULT_LANGUAGE = "fa"
DEFAULT_MAX_SECONDS = 180
DEFAULT_TIMEOUT_SECONDS = 45.0

# Toman per minute of audio, read from the provider price list on 2026-12-25. Overridable from
# super-admin settings (`ai_defaults.stt.prices`) so a price change is not a deploy.
PRICES_TOMAN_PER_MIN = {
    "scribe_v3": 975.0,
    "whisper-1": 1754.0,
    "gpt-4o-transcribe": 1754.0,
    "gpt-4o-mini-transcribe": 2017.0,
    "gpt-transcribe": 2017.0,
}

# `scribe_v3` transcribes but is absent from GET /v1/models, so the picker is a curated list first
# and the live model list second.
MODEL_CATALOG = [
    {
        "id": "whisper-1",
        "label": "Whisper 1 (OpenAI)",
        "maker": "openai",
        "note": "روی این کلید کار می‌کند؛ در صوت مشتری یک‌بار خروجی ژاپنی داد و کنار گذاشته شد",
    },
    {
        "id": "scribe_v3",
        "label": "Scribe v3 (ElevenLabs)",
        "maker": "elevenlabs",
        "note": "دقیق‌تر در فارسی، ارزان‌تر؛ در فهرست مدل‌ها نیست اما پاسخ می‌دهد",
    },
    {
        "id": "gpt-4o-transcribe",
        "label": "GPT-4o Transcribe",
        "maker": "openai",
        "note": "طبق فهرست قیمت فعلاً با Whisper پاسخ داده می‌شود",
    },
    {
        "id": "gpt-4o-mini-transcribe",
        "label": "GPT-4o Mini Transcribe",
        "maker": "openai",
        "note": "گران‌ترین گزینهٔ فهرست",
    },
    {
        "id": "gpt-transcribe",
        "label": "GPT Transcribe",
        "maker": "openai",
        "note": "گفتار به متن نسل جدید OpenAI",
    },
]

# Baileys writes `data:audio/ogg; codecs=opus;base64,…` — a parameter sits between the mime and the
# base64 marker, so the header is split rather than matched as one fixed shape.
_DATA_PREFIX = "data:"
_BASE64_MARK = ";base64"
_AUDIO_MIMES = ("audio/", "application/ogg", "video/ogg", "video/mp4")

# Whisper answers silence with a subtitle-credit line instead of an empty string.
_HALLUCINATIONS = (
    re.compile(r"(?i)amara\.org"),
    re.compile(r"(?i)subs? by "),
    re.compile(r"(?i)^ممنون از توجه(تان)?$"),
)

# With `language=fa` ignored by the gateway, whisper answered a Persian note with Japanese
# (後悔は出しちゃう...). CJK output is a failed transcription, not content: it must never be
# mirrored into `body` or fed to the auto-reply.
_CJK = re.compile(r"[\u3005-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")


def settings_for(platform: dict | None) -> dict:
    """Merge stored `stt` settings over the shipped defaults."""
    raw = (platform or {}).get("stt") or {}
    prices = dict(PRICES_TOMAN_PER_MIN)
    prices.update({str(k): float(v) for k, v in (raw.get("prices") or {}).items() if _is_num(v)})
    return {
        "enabled": bool(raw.get("enabled")),
        "model": str(raw.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        "language": str(raw.get("language") or DEFAULT_LANGUAGE).strip() or DEFAULT_LANGUAGE,
        "max_seconds": int(raw.get("max_seconds") or DEFAULT_MAX_SECONDS),
        "timeout_seconds": float(raw.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS),
        "prices": prices,
    }


def _is_num(value: object) -> bool:
    try:
        float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return True


def price_per_minute(cfg: dict, model: str) -> float:
    return float((cfg.get("prices") or {}).get(model, 0.0) or 0.0)


def stt_enabled_for_org(db, org_id: str, platform: dict | None = None) -> bool:
    """Platform switch, with an org override in `ai_policies.llm_settings.stt.enabled`."""
    cfg = settings_for(platform if platform is not None else _platform_settings(db))
    if not cfg["enabled"]:
        return False
    from app.models import AiPolicy

    policy = db.query(AiPolicy).filter(AiPolicy.org_id == org_id).first()
    raw = ((getattr(policy, "llm_settings", None) or {}).get("stt") or {}) if policy else {}
    flag = raw.get("enabled")
    return True if flag is None else bool(flag)


def _platform_settings(db) -> dict:
    from app.services.ai_reply import get_platform_ai_settings

    return get_platform_ai_settings(db)


def voice_note_pending(db, msg, platform: dict | None = None) -> bool:
    """An inbound voice note whose audio is on the server but has no transcript yet."""
    from app.models import MessageDirection

    if getattr(msg, "direction", None) != MessageDirection.inbound:
        return False
    if (getattr(msg, "media_type", "") or "").strip().lower() != "audio":
        return False
    if (getattr(msg, "transcription", "") or "").strip():
        return False
    if not stt_enabled_for_org(db, str(getattr(msg, "org_id", "") or ""), platform):
        return False
    return decode_audio(getattr(msg, "media_url", "") or "") is not None


def estimate_cost_toman(cfg: dict, model: str, seconds: float) -> float:
    return round(price_per_minute(cfg, model) * max(0.0, float(seconds)) / 60.0, 2)


def decode_audio(media_url: str, *, max_bytes: int = 8_000_000) -> tuple[bytes, str] | None:
    """Data-URI audio → (bytes, mime). Anything else is not ours to transcribe."""
    text = (media_url or "").strip()
    head, comma, payload = text.partition(",")
    if not comma:
        return None
    header = head.lower()
    if not header.startswith(_DATA_PREFIX) or _BASE64_MARK not in header:
        return None
    mime = (header[len(_DATA_PREFIX):].split(";")[0] or "audio/ogg").strip()
    if not mime.startswith(_AUDIO_MIMES):
        return None
    try:
        import base64

        raw = base64.b64decode(payload, validate=False)
    except Exception:  # noqa: BLE001
        return None
    if not raw or len(raw) > max_bytes:
        return None
    return raw, mime


def looks_foreign_script(text: str) -> bool:
    return bool(_CJK.search(text or ""))


def clean_transcript(text: str) -> str:
    # ZWNJ (نیم‌فاصله) is deliberately kept: replacing it would split می‌خوام into two words.
    out = re.sub(r"\s+", " ", (text or "")).strip()
    if looks_foreign_script(out):
        return ""
    for pattern in _HALLUCINATIONS:
        if pattern.search(out):
            return ""
    # A collapsed repeat loop is a transcription failure, not content.
    words = out.split(" ")
    if len(words) >= 6 and len(set(words[-3:])) == 1 and out.count(words[-1]) >= 4:
        return ""
    return out


def transcribe(
    *,
    audio: bytes,
    mime: str,
    api_key: str,
    base_url: str,
    cfg: dict,
    model: str = "",
) -> dict:
    """One metered transcription call. Raises HTTPException-shaped errors as a dict result."""
    from fastapi import HTTPException

    key = (api_key or "").strip()
    root = (base_url or "").strip().rstrip("/")
    if not key or not root:
        raise HTTPException(status_code=503, detail="کلید یا Base URL سرویس AI تنظیم نشده است")
    use_model = (model or cfg.get("model") or DEFAULT_MODEL).strip()
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=float(cfg.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS), follow_redirects=False) as client:
            res = client.post(
                f"{root}/audio/transcriptions",
                headers={"Authorization": f"Bearer {key}"},
                data={"model": use_model, "language": str(cfg.get("language") or DEFAULT_LANGUAGE)},
                files={"file": ("voice.ogg", audio, mime or "audio/ogg")},
            )
    except httpx.HTTPError as exc:
        logger.warning("stt.network_error model=%s type=%s", use_model, type(exc).__name__)
        raise HTTPException(status_code=502, detail="ارتباط با سرویس گفتار به متن برقرار نشد") from exc

    duration_ms = int((time.perf_counter() - started) * 1000)
    if res.status_code >= 400:
        logger.warning("stt.provider_error model=%s status=%s", use_model, res.status_code)
        detail = (res.text or "").strip()[:200] or "سرویس گفتار به متن خطا داد"
        raise HTTPException(status_code=502, detail=f"{detail} (مدل {use_model})")

    try:
        payload = res.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="پاسخ نامعتبر از سرویس گفتار به متن") from exc

    seconds = _audio_seconds(payload.get("usage") or {})
    spoken = str(payload.get("text") or "")
    text = clean_transcript(spoken)
    return {
        "text": text,
        "rejected": "" if text else _rejection_reason(spoken),
        "model": use_model,
        "seconds": seconds,
        "duration_ms": duration_ms,
        "cost_toman": estimate_cost_toman(cfg, use_model, seconds),
        "price_per_minute": price_per_minute(cfg, use_model),
    }


def _rejection_reason(spoken: str) -> str:
    """Why an otherwise successful call produced nothing usable — for the ledger, not the chat."""
    if not spoken.strip():
        return "empty_provider_reply"
    if looks_foreign_script(spoken):
        return "non_persian_script"
    return "filtered_hallucination"


def _audio_seconds(usage: dict) -> float:
    for key in ("seconds", "audio_seconds", "duration_seconds"):
        value = usage.get(key)
        if _is_num(value):
            return max(0.0, float(value))  # type: ignore[arg-type]
    return 0.0


def list_transcription_models(*, api_key: str, base_url: str, timeout: float = 25.0) -> list[dict]:
    """Live `GET /v1/models` filtered to speech-to-text, merged over the curated catalog.

    `scribe_v3` answers `/audio/transcriptions` but is missing from the model list, so the catalog
    is the baseline and the provider only adds what it advertises.
    """
    import httpx

    root = (base_url or "").strip().rstrip("/")
    found: dict[str, dict] = {
        item["id"]: dict(item, listed=False) for item in MODEL_CATALOG
    }
    if not api_key or not root:
        return sorted(found.values(), key=lambda x: str(x.get("id") or ""))
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            res = client.get(f"{root}/models", headers={"Authorization": f"Bearer {api_key}"})
        if res.status_code < 400:
            for m in (res.json() or {}).get("data") or []:
                mid = str(m.get("id") or "").strip()
                if not mid:
                    continue
                if m.get("type") == "transcription" or mid in found:
                    found[mid] = {
                        "id": mid,
                        "label": str(m.get("label") or mid),
                        "maker": str(m.get("owned_by") or ""),
                        "note": "از فهرست ارائه‌دهنده",
                        "listed": True,
                    }
    except httpx.HTTPError:
        logger.warning("stt model list unavailable — using the curated catalog")
    return sorted(found.values(), key=lambda x: str(x.get("id") or ""))


def record_event(
    *,
    org_id: str,
    lead_id: str = "",
    message_id: str = "",
    model: str,
    seconds: float,
    bytes_in: int,
    cost_toman: float,
    duration_ms: int,
    success: bool,
    error: str = "",
) -> None:
    """Voice-note ledger row; never breaks the pipeline if the insert fails."""
    from app.database import SessionLocal
    from app.models import SttEvent

    try:
        db = SessionLocal()
        try:
            db.add(
                SttEvent(
                    org_id=org_id,
                    lead_id=lead_id or "",
                    message_id=message_id or "",
                    model=(model or "")[:80],
                    seconds=max(0.0, float(seconds)),
                    bytes_in=max(0, int(bytes_in)),
                    cost_toman=max(0.0, float(cost_toman)),
                    duration_ms=max(0, int(duration_ms)),
                    success=bool(success),
                    error=(error or "")[:300],
                )
            )
            db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        logger.warning("stt event could not be recorded", exc_info=True)


def transcribe_message_bytes(db, org_id: str, msg, cfg: dict | None = None) -> dict:
    """Transcribe one inbound voice message. Returns the `transcribe` result dict."""
    from fastapi import HTTPException

    from app.services.ai_reply import get_platform_ai_settings

    platform = get_platform_ai_settings(db)
    stt_cfg = cfg or settings_for(platform)
    audio = decode_audio(getattr(msg, "media_url", "") or "")
    if not audio:
        return {"text": "", "reason": "no_audio"}
    raw, mime = audio
    try:
        out = transcribe(
            audio=raw,
            mime=mime,
            api_key=str(platform.get("api_key") or ""),
            base_url=str(platform.get("base_url") or ""),
            cfg=stt_cfg,
        )
    except HTTPException as exc:
        record_event(
            org_id=org_id,
            lead_id=getattr(msg, "lead_id", "") or "",
            message_id=msg.id,
            model=str(stt_cfg.get("model") or ""),
            seconds=0.0,
            bytes_in=len(raw),
            cost_toman=0.0,
            duration_ms=0,
            success=False,
            error=str(exc.detail)[:300],
        )
        raise
    out["bytes_in"] = len(raw)
    return out
