"""Per-request capture of LLM provider HTTP calls, surfaced in the AI playground.

A trace is scoped to the current request context: `start()` opens a collector and
the provider clients (openai_compat / gemini) append events via `emit()`. When no
collector is active `emit()` is a no-op, so production auto-reply keeps its current
behaviour (logging only) and pays nothing.
"""

from __future__ import annotations

import time
from contextvars import ContextVar

_MAX_EVENTS = 80
_MAX_TEXT = 8000

_events: ContextVar[list[dict] | None] = ContextVar("llm_trace_events", default=None)
_started: ContextVar[float | None] = ContextVar("llm_trace_started", default=None)


def start() -> list[dict]:
    """Open a new trace for this request context and return its event list."""
    events: list[dict] = []
    _events.set(events)
    _started.set(time.perf_counter())
    return events


def active() -> bool:
    return _events.get() is not None


def _clip(value: str, limit: int = _MAX_TEXT) -> str:
    text = value or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"… [+{len(text) - limit} chars]"


def emit(stage: str, **fields: object) -> None:
    """Append one trace event. No-op when no trace is active."""
    events = _events.get()
    if events is None or len(events) >= _MAX_EVENTS:
        return
    started = _started.get()
    event: dict[str, object] = {
        "stage": stage,
        "at_ms": int((time.perf_counter() - started) * 1000) if started else 0,
    }
    for key, value in fields.items():
        if value is None:
            continue
        if isinstance(value, str):
            if not value:
                continue
            event[key] = _clip(value)
        else:
            event[key] = value
    events.append(event)


def snapshot() -> list[dict]:
    events = _events.get()
    return [dict(e) for e in events] if events else []


def reset() -> None:
    _events.set(None)
    _started.set(None)
