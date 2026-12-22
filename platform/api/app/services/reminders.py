"""Reminders: a task with a due time that the agent can create without a lead.

Tasks already carry due_at, but create_task_for_contact insists on a contact, and
«یادم بیار فردا به علی زنگ بزنم» is about the operator's own day, not a CRM record.
So this module owns the lead-less path, plus the bookkeeping the scheduler thread needs
to fire each due time exactly once (tasks.notified_at).

Firing claims the due time, refreshes the in-app badge and mirrors the line into the
operator's own WhatsApp chat — but only when the org's pairing *is* that operator's
number (see _self_account). Bale stays out: its outbound address is a numeric peer id
the connector never records for the session owner, so there is nothing to assert.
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
        push = dict(getattr(task, "reminder_push", None) or {})
        if push.get("job_id"):
            # The decision is stored, but whether it *arrived* belongs to the job, so
            # read that live instead of copying another stale copy of it onto the task.
            from app.models import OutboundJob

            job = db.get(OutboundJob, push["job_id"])
            if job is not None:
                push["job_status"] = getattr(job.status, "value", str(job.status or ""))
                push["job_error"] = (job.error or "")[:300]
        items.append(
            {
                "id": task.id,
                "title": task.title,
                "due_at": task.due_at.isoformat() if task.due_at else None,
                "overdue": bool(task.due_at and task.due_at < moment),
                "lead_name": lead.name if lead else "",
                "notified_at": task.notified_at.isoformat() if task.notified_at else None,
                "push": push,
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


def operator_for(db: Session, task: Task) -> Any | None:
    """Whose day this is: whoever the task was given to, else the org owner."""
    from app.models import Membership, MemberRole, User

    if task.assignee_id:
        user = db.get(User, task.assignee_id)
        if user:
            return user
    return (
        db.query(User)
        .join(Membership, Membership.user_id == User.id)
        .filter(Membership.org_id == task.org_id, Membership.role == MemberRole.owner)
        .first()
    )


def self_account(db: Session, *, org_id: str, user: Any) -> Any | None:
    """A connected WhatsApp pairing whose number belongs to this user.

    The JID comparison is the entire safety story: it is what makes the push a
    message-to-yourself rather than a message to whichever number the business line
    happens to have paired. Anything but an exact match sends nothing.
    """
    from app.models import ChannelAccount, ChannelType
    from app.services.phone import to_cc_digits

    wanted = to_cc_digits(getattr(user, "phone", "") or "")
    if not wanted:
        return None
    rows = (
        db.query(ChannelAccount)
        .filter(
            ChannelAccount.org_id == org_id,
            ChannelAccount.channel == ChannelType.whatsapp,
            ChannelAccount.pairing_state == "connected",
        )
        .all()
    )
    for acc in rows:
        local = (acc.wa_jid or "").split("@", 1)[0].lstrip("+")
        if local and local == wanted:
            return acc
    return None


def push_reminder(db: Session, *, task: Task, now: datetime | None = None) -> str:
    """Queue the fired reminder as a WhatsApp message to the operator themself.

    Returns the job id, or '' when there is no safe target — a skipped push is
    normal (desktop-only org, operator number not paired) and never an error.
    No Message row: Message.lead_id is NOT NULL and this is not a customer thread.

    Every branch writes the decision into `task.reminder_push`, because "the reminder
    never arrived" was otherwise only answerable from container logs.
    """
    from app.config import get_settings
    from app.models import OutboundJob, OutboundStatus, SenderType
    from app.services.jalali import jalali_stamp
    from app.services.wa_jid import normalize_to_jid

    moment = now or datetime.utcnow()

    def note(state: str, reason: str = "", detail: str = "", **extra) -> str:
        task.reminder_push = {
            "state": state,
            "reason": reason,
            "detail": detail,
            "at": moment.isoformat(timespec="seconds"),
            **extra,
        }
        db.add(task)
        db.commit()
        return ""

    if not get_settings().reminder_push:
        return note("disabled", "push_disabled", "ارسال یادآوری در تنظیمات سرور خاموش است")
    user = operator_for(db, task)
    if not user:
        logger.info("reminder push skipped org=%s task=%s: no operator", task.org_id, task.id)
        return note("skipped", "no_operator", "کاربری برای این کسب‌وکار پیدا نشد")
    acc = self_account(db, org_id=task.org_id, user=user)
    if not acc:
        logger.info("reminder push skipped org=%s task=%s: not self-paired", task.org_id, task.id)
        return note(
            "skipped",
            "not_self_paired",
            "شمارهٔ واتساپ این کاربر با هیچ خط متصلی مطابقت ندارد، پس پیامی به خودش نرفته",
            operator_phone=getattr(user, "phone", "") or "",
        )

    when = task.due_at or moment
    job = OutboundJob(
        org_id=task.org_id,
        account_id=acc.id,
        lead_id=None,
        target_name=getattr(user, "display_name", "") or "خودم",
        target_jid=normalize_to_jid(acc.wa_jid),
        body=f"یادآوری · {jalali_stamp(when)}\n{task.title}",
        sender_type=SenderType.system,
        created_by_id=user.id,
        status=OutboundStatus.queued,
    )
    db.add(job)
    db.flush()  # job.id is generated at flush, and the decision below stores it
    task.reminder_push = {
        "state": "queued",
        "reason": "",
        "detail": "",
        "at": moment.isoformat(timespec="seconds"),
        "job_id": job.id or "",
        "account_id": acc.id,
    }
    db.add(task)
    db.commit()
    try:
        from app.services.sse_hub import publish_job_ready

        publish_job_ready(acc.id, job_id=job.id, reason="reminder", org_id=task.org_id)
    except Exception:  # noqa: BLE001
        pass
    logger.info("reminder pushed org=%s task=%s job=%s", task.org_id, task.id, job.id)
    return job.id


def fire_due(db: Session, *, now: datetime | None = None) -> int:
    """One scheduler tick. Returns how many reminders this process actually took."""
    fired = 0
    for task in collect_due(db, now=now):
        if not claim(db, task.id, at=now):
            continue
        job_id = push_reminder(db, task=task, now=now)
        logger.info(
            "reminder fired org=%s task=%s due=%s push=%s",
            task.org_id,
            task.id,
            task.due_at,
            job_id or "-",
        )
        fired += 1
    return fired
