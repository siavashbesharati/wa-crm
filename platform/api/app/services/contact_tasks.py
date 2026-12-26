from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Lead, Sprint, Task, TaskStatus, User
from app.schemas import TaskOut
from app.services.crm_taxonomy import normalize_stage
from app.services.task_work_items import clean_tags, log_history, normalize_priority

TASK_STATUSES = {s.value for s in TaskStatus}
TASK_SOURCES = {"manual", "ai", "system"}


def parse_task_status(value: str | None, fallback: TaskStatus = TaskStatus.open) -> TaskStatus:
    if not value:
        return fallback
    raw = value.strip().lower()
    if raw not in TASK_STATUSES:
        raise HTTPException(status_code=400, detail="وضعیت نامعتبر است")
    return TaskStatus(raw)


def next_board_order(db: Session, org_id: str, status: TaskStatus) -> int:
    current = (
        db.query(func.max(Task.board_order))
        .filter(Task.org_id == org_id, Task.status == status)
        .scalar()
    )
    return int(current or -1) + 1


def get_org_lead(db: Session, org_id: str, lead_id: str) -> Lead:
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == org_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="مخاطب یافت نشد")
    return lead


def create_task_for_contact(
    db: Session,
    *,
    org_id: str,
    lead_id: str,
    sprint_id: str | None = None,
    title: str = "",
    message: str = "",
    assignee_id: str | None = None,
    created_by_id: str | None = None,
    due_at: datetime | None = None,
    status: str | None = None,
    source: str = "manual",
    source_message_id: str = "",
    stage: str | None = None,
    conversation_excerpt: str = "",
    priority: int = 2,
    story_points: float | None = None,
    remaining_work: float | None = None,
    tags: list[str] | None = None,
    acceptance: str = "",
    start_at: datetime | None = None,
    parent_id: str | None = None,
    commit: bool = True,
) -> Task:
    """Create a follow-up task attached to a contact. Used by UI and AI agent.

    Always scoped to org_id — lead must belong to the same organization.
    """
    if not (org_id or "").strip():
        raise HTTPException(status_code=400, detail="org_id لازم است")
    lead = get_org_lead(db, org_id, lead_id)
    if sprint_id and not db.query(Sprint).filter(
        Sprint.id == sprint_id, Sprint.org_id == org_id
    ).first():
        raise HTTPException(status_code=404, detail="اسپرینت یافت نشد")
    src = (source or "manual").strip().lower() or "manual"
    if src not in TASK_SOURCES:
        raise HTTPException(status_code=400, detail="منبع وظیفه نامعتبر است")

    body = (message or "").strip()
    excerpt = (conversation_excerpt or "").strip()
    if excerpt and excerpt not in body:
        body = f"{body}\n\n--- گفتگو ---\n{excerpt}".strip() if body else excerpt

    heading = (title or "").strip() or (body[:80] if body else f"پیگیری {lead.name}".strip())
    task_status = parse_task_status(status)

    if assignee_id:
        user = db.get(User, assignee_id)
        if not user:
            assignee_id = lead.assignee_id
    else:
        assignee_id = lead.assignee_id

    parent = None
    if parent_id:
        parent = db.query(Task).filter(Task.id == parent_id, Task.org_id == org_id).first()
        if not parent:
            parent_id = None
    # Human tasks are never deduped; stage only drives board grouping.
    task_stage = (stage or "").strip() or (normalize_stage(lead.stage) or "")

    task = Task(
        org_id=org_id,
        lead_id=lead.id,
        sprint_id=sprint_id,
        title=heading,
        message=body,
        assignee_id=assignee_id,
        created_by_id=created_by_id,
        due_at=due_at,
        status=task_status,
        board_order=next_board_order(db, org_id, task_status),
        source=src,
        source_message_id=(source_message_id or "").strip(),
        stage=task_stage,
        priority=normalize_priority(priority),
        story_points=story_points,
        remaining_work=remaining_work,
        tags=clean_tags(tags),
        acceptance=(acceptance or "").strip(),
        start_at=start_at,
        parent_id=parent.id if parent else None,
    )
    db.add(task)
    db.flush()
    log_history(
        db,
        task,
        actor_id=created_by_id,
        field="created",
        to_value=task.title or "",
    )
    if parent:
        log_history(db, task, actor_id=created_by_id, field="parent", to_value=parent.id)
    if commit:
        db.commit()
        db.refresh(task)
        try:
            from app.services.crm_index import enqueue_crm_index, ENTITY_TASK

            enqueue_crm_index(org_id=org_id, entity_type=ENTITY_TASK, entity_id=task.id)
            if task.lead_id:
                from app.services.crm_index import enqueue_lead_refresh

                enqueue_lead_refresh(org_id, task.lead_id)
        except Exception:  # noqa: BLE001
            pass
    else:
        db.flush()
    return task


def task_to_out(
    t: Task,
    *,
    comment_count: int = 0,
    attachment_count: int = 0,
    child_count: int = 0,
    lead_name: str = "",
    lead_tags: list[str] | None = None,
) -> TaskOut:
    return TaskOut(
        id=t.id,
        title=t.title,
        message=t.message,
        lead_id=t.lead_id,
        lead_name=lead_name,
        lead_tags=list(lead_tags or []),
        sprint_id=t.sprint_id,
        assignee_id=t.assignee_id,
        created_by_id=t.created_by_id,
        due_at=t.due_at,
        status=t.status.value,
        board_order=int(getattr(t, "board_order", 0) or 0),
        source=getattr(t, "source", None) or "manual",
        source_message_id=getattr(t, "source_message_id", None) or "",
        stage=getattr(t, "stage", None) or "",
        reminder_push=getattr(t, "reminder_push", None) or None,
        created_at=t.created_at,
        updated_at=getattr(t, "updated_at", None),
        priority=int(getattr(t, "priority", 2) or 2),
        story_points=getattr(t, "story_points", None),
        remaining_work=getattr(t, "remaining_work", None),
        tags=list(getattr(t, "tags", None) or []),
        acceptance=getattr(t, "acceptance", None) or "",
        start_at=getattr(t, "start_at", None),
        parent_id=getattr(t, "parent_id", None),
        comment_count=comment_count,
        attachment_count=attachment_count,
        child_count=child_count,
    )
