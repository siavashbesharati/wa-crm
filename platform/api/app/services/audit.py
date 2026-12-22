"""Who changed what on the platform — the reason `audit_events` exists.

`record()` only queues the row; callers add it *before* their own commit so the action
and its trail land in one transaction (a revoke that cannot be logged should not look
like it succeeded). `diff()` keeps the payload honest: a field that did not change is
not recorded, and a value that did is clipped, so an accidental 200-line prompt edit
does not paste the whole prompt into every listing.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditEvent

EVENT_MAX = 80
MESSAGE_MAX = 500
VALUE_MAX = 160


def _clip(value: Any) -> Any:
    if isinstance(value, date):  # datetime too: JSON columns cannot hold either
        return value.isoformat(sep=" ", timespec="minutes")
    if isinstance(value, str) and len(value) > VALUE_MAX:
        return value[:VALUE_MAX] + "…"
    return value


def record(
    db: Session,
    event_type: str,
    *,
    org_id: str | None = None,
    user_id: str | None = None,
    message: str = "",
    meta: dict[str, Any] | None = None,
    commit: bool = False,
) -> AuditEvent:
    row = AuditEvent(
        org_id=org_id or None,
        user_id=user_id or None,
        event_type=(event_type or "").strip()[:EVENT_MAX] or "unknown",
        message=str(message or "").strip()[:MESSAGE_MAX],
        meta=meta or {},
    )
    db.add(row)
    if commit:
        db.commit()
        db.refresh(row)
    return row


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{field: {from, to}} for the fields that actually changed."""
    changed: dict[str, dict[str, Any]] = {}
    for key, to in after.items():
        frm = before.get(key)
        if frm != to:
            changed[key] = {"from": _clip(frm), "to": _clip(to)}
    return changed
