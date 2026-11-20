"""Shared helpers for Azure DevOps style work items."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import Task, TaskHistory

WORK_ITEM_TYPES = {"epic", "feature", "story", "task", "bug"}
PRIORITY_MIN = 1
PRIORITY_MAX = 4


def normalize_type(value: str | None, fallback: str = "task") -> str:
    raw = (value or "").strip().lower()
    return raw if raw in WORK_ITEM_TYPES else fallback


def normalize_priority(value: int | None, fallback: int = 2) -> int:
    try:
        number = int(value if value is not None else fallback)
    except (TypeError, ValueError):
        return fallback
    return max(PRIORITY_MIN, min(PRIORITY_MAX, number))


def clean_tags(values: list[str] | None, limit: int = 12) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values or []:
        tag = " ".join(str(value).split()).strip()[:40]
        key = tag.lower()
        if not tag or key in seen:
            continue
        seen.add(key)
        out.append(tag)
        if len(out) >= limit:
            break
    return out


def log_history(
    db: Session,
    task: Task,
    *,
    actor_id: str | None,
    field: str,
    from_value: str = "",
    to_value: str = "",
) -> None:
    db.add(
        TaskHistory(
            org_id=task.org_id,
            task_id=task.id,
            actor_id=actor_id,
            field=field,
            from_value=from_value,
            to_value=to_value,
        )
    )
