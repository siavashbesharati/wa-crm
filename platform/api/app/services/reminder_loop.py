"""Reminder ticker: one daemon thread inside the API process.

Chosen over a separate worker because the desktop edition must stay a single process the
user can kill, and because SQLite has no job queue to hand off to. On the hosted side
uvicorn runs two workers, so both tick — claim() in app.services.reminders is what keeps
that from firing a reminder twice.

The thread only stamps tasks.notified_at today. Nothing leaves the process from here.
"""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger("reminder_loop")

_STOP = threading.Event()
_THREAD: threading.Thread | None = None


def _tick() -> None:
    from app.database import SessionLocal
    from app.services import reminders

    db = SessionLocal()
    try:
        fired = reminders.fire_due(db)
        if fired:
            logger.info("reminder tick fired %s", fired)
    except Exception:  # noqa: BLE001 - a bad tick must not kill the thread
        logger.exception("reminder tick failed")
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
    finally:
        db.close()


def run(stop: threading.Event, interval: int) -> None:
    logger.info("reminder ticker started every %ss", interval)
    while not stop.wait(interval):
        _tick()
    logger.info("reminder ticker stopped")


def start() -> None:
    global _THREAD
    if _THREAD is not None and _THREAD.is_alive():
        return
    from app.config import get_settings

    settings = get_settings()
    if not settings.reminders_enabled:
        logger.info("reminder ticker disabled by config")
        return
    interval = max(5, int(settings.reminder_tick_seconds or 30))
    _STOP.clear()
    _THREAD = threading.Thread(target=run, args=(_STOP, interval), name="bidar-reminders", daemon=True)
    _THREAD.start()


def stop(timeout: float = 2.0) -> None:
    _STOP.set()
    if _THREAD is not None:
        _THREAD.join(timeout=timeout)
