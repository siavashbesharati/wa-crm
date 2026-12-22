"""Embedding keep-warm: one daemon thread inside the API process.

Same shape as app.services.reminder_loop on purpose — the desktop edition must stay one
process the user can kill, so these loops are threads here rather than a worker the hosted
side has to deploy. Two uvicorn workers each run one; that costs a duplicate probe and
breaks nothing, unlike a duplicated reminder.

Without this, the first chat reply after every cooldown window spends up to
EMBED_TIMEOUT_SECONDS (6s) discovering that the configured key still does not work, and the
answer the operator reads is the fallback anyway.
"""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger("embed_keeper")

_STOP = threading.Event()
_THREAD: threading.Thread | None = None


def _tick(*, first: bool = False) -> dict:
    from app.database import SessionLocal
    from app.services import embeddings

    due = embeddings.pending_cooldowns()
    if not first and not due:
        return {"skipped": "nothing pending"}
    db = SessionLocal()
    try:
        out = embeddings.warm(db)
    except Exception:  # noqa: BLE001 - a probe failure is never a reason to stop the loop
        logger.exception("embedding probe failed")
        out = {"provider": "error", "ms": 0.0}
    finally:
        db.close()
    out["pending"] = len(due)
    logger.info("embedding probe %s", out)
    return out


def run(stop: threading.Event, interval: int) -> None:
    logger.info("embedding keeper started every %ss", interval)
    _tick(first=True)
    while not stop.wait(interval):
        _tick()
    logger.info("embedding keeper stopped")


def start() -> None:
    global _THREAD
    if _THREAD is not None and _THREAD.is_alive():
        return
    from app.config import get_settings

    interval = int(get_settings().embedding_probe_seconds or 0)
    if interval <= 0:
        logger.info("embedding keeper disabled by config")
        return
    _STOP.clear()
    _THREAD = threading.Thread(
        target=run, args=(_STOP, max(30, interval)), name="bidar-embed-keeper", daemon=True
    )
    _THREAD.start()


def stop(timeout: float = 2.0) -> None:
    _STOP.set()
    if _THREAD is not None:
        _THREAD.join(timeout=timeout)
