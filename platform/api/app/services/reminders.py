"""Reminders: a task with a due time that the agent can create without a lead.

Tasks already carry due_at, but create_task_for_contact insists on a contact, and
«یادم بیار فردا به علی زنگ بزنم» is about the operator's own day, not a CRM record.
So this module owns the lead-less path, plus the bookkeeping the scheduler thread needs
to fire each due time exactly once (tasks.notified_at).

Firing means the in-app badge only. A WhatsApp/Bale push needs a verified recipient —
an off-by-one there messages a real customer — so it stays out of this module until the
target number can be asserted against the connector.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models import Lead, Task, TaskStatus

logger = logging.getLogger("reminders")

REMINDER_TAG = "یادآوری"
# A reminder said without a time lands here rather than being dropped.
DEFAULT_HOUR_TEHRAN = 9


def clean_title(text: str) -> str:
    from app.services.jalali import normalize

    body = normalize(text or "")
    for noise in ("یادم بنداز", "یادم بیانداز", "یادم بیار", "یادآوری کن", "یاد اوری کن", "یادآوری"):
        if body.startswith(noise):
            body = body[len(noise) :].strip(" :،,-")
    return (body or "یادآوری").strip()[:200]


def create_reminder(
    db: Session,
    *,
    org_id: str,
    text: str,
    due_at: datetime | None,
    user_id: str | None = None,
    lead_id: str | None = None,
    source: str = "ai",
    commit: bool = True,
) -> Task:
    """One open task with a due time. lead_id is optional and org-checked when present."""
    from app.services.contact_tasks import next_board_order

    lead = (
        db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == org_id).first() if lead_id else None
    )
    title = clean_title(text)
    if lead and lead.name.lower() not in title.lower():
        title = f"{title} — {lead.name}"[:200]
    status = TaskStatus.open
    task = Task(
        org_id=org_id,
        lead_id=lead.id if lead else None,
        title=title,
        message=(text or "").strip(),
        assignee_id=user_id,
        created_by_id=user_id,
        due_at=due_at,
        status=status,
        board_order=next_board_order(db, org_id, status),
        source=source,
        tags=[REMINDER_TAG],
        priority=2,
    )
    db.add(task)
    db.flush()
    if commit:
        db.commit()
        db.refresh(task)
    logger.info("reminder created org=%s task=%s due=%s lead=%s", org_id, task.id, due_at, lead.id if lead else None)
    return task


def collect_due(db: Session, *, org_id: str | None = None, now: datetime | None = None, limit: int = 200) -> list[Task]:
    """Open tasks whose due time has passed and which have not fired yet."""
    moment = now or datetime.utcnow()
    query = db.query(Task).filter(
        Task.due_at.isnot(None),
        Task.due_at <= moment,
        Task.notified_at.is_(None),
        or_(Task.status == TaskStatus.open, Task.status == TaskStatus.in_progress),
    )
    if org_id:
        query = query.filter(Task.org_id == org_id)
    return query.order_by(Task.due_at.asc()).limit(limit).all()


def pending_count(db: Session, *, org_id: str, now: datetime | None = None) -> int:
    """Badge number: everything due (including reminders already fired but still open)."""
    moment = now or datetime.utcnow()
    return int(
        db.query(Task)
        .filter(
            Task.org_id == org_id,
            Task.due_at.isnot(None),
            Task.due_at <= moment,
            or_(Task.status == TaskStatus.open, Task.status == TaskStatus.in_progress),
        )
        .count()
    )


def summary(db: Session, *, org_id: str, now: datetime | None = None, limit: int = 20) -> dict[str, Any]:
    moment = now or datetime.utcnow()
    rows = (
        db.query(Task)
        .filter(
            Task.org_id == org_id,
            Task.due_at.isnot(None),
            Task.due_at <= moment + timedelta(days=7),
            or_(Task.status == TaskStatus.open, Task.status == TaskStatus.in_progress),
        )
        .order_by(Task.due_at.asc())
        .limit(limit)
        .all()
    )
    items = []
    for task in rows:
        lead = db.get(Lead, task.lead_id) if task.lead_id else None
        items.append(
            {
                "id": task.id,
                "title": task.title,
                "due_at": task.due_at.isoformat() if task.due_at else None,
                "overdue": bool(task.due_at and task.due_at < moment),
                "lead_name": lead.name if lead else "",
                "notified_at": task.notified_at.isoformat() if task.notified_at else None,
            }
        )
    return {"ok": True, "count": pending_count(db, org_id=org_id, now=moment), "items": items}


def claim(db: Session, task_id: str, *, at: datetime | None = None) -> bool:
    """Take one due time. The WHERE clause is the lock: uvicorn runs two workers, and a
    read-then-write would let both fire the same reminder."""
    from sqlalchemy import update

    moment = at or datetime.utcnow()
    result = db.execute(
        update(Task)
        .where(Task.id == task_id, Task.notified_at.is_(None))
        .values(notified_at=moment)
    )
    db.commit()
    return bool(result.rowcount)


def fire_due(db: Session, *, now: datetime | None = None) -> int:
    """One scheduler tick. Returns how many reminders this process actually took."""
    fired = 0
    for task in collect_due(db, now=now):
        if not claim(db, task.id, at=now):
            continue
        logger.info("reminder fired org=%s task=%s due=%s", task.org_id, task.id, task.due_at)
        fired += 1
    return fired
