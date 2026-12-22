from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, get_auth, require_roles
from app.models import (
    Lead,
    MemberRole,
    Sprint,
    Task,
    TaskAttachment,
    TaskComment,
    TaskHistory,
    TaskStatus,
)
from app.schemas import (
    TaskAttachmentOut,
    TaskBoardReorderIn,
    TaskCommentIn,
    TaskCommentOut,
    TaskDetailOut,
    TaskHistoryOut,
    TaskIn,
    TaskOut,
    TaskPatchIn,
)
from app.services import task_files
from app.services.contact_tasks import (
    create_task_for_contact,
    next_board_order,
    parse_task_status,
    task_to_out,
)
from app.services.task_work_items import (
    clean_tags,
    log_history,
    normalize_priority,
)

router = APIRouter(prefix="/tasks", tags=["tasks"])

TASK_STATUSES = [s.value for s in TaskStatus]
STATUS_RANK = {s: i for i, s in enumerate(TASK_STATUSES)}


TASK_ADMIN_ROLES = {MemberRole.owner, MemberRole.admin}


def _validate_task_dates_in_sprint(
    sprint: Sprint | None,
    start_at: datetime | None,
    due_at: datetime | None,
) -> None:
    if not sprint:
        return
    for label, value in (("شروع", start_at), ("سررسید", due_at)):
        if not value:
            continue
        task_date = value.date()
        if (
            (sprint.starts_on and task_date < sprint.starts_on)
            or (sprint.ends_on and task_date > sprint.ends_on)
        ):
            raise HTTPException(
                status_code=422,
                detail=f"تاریخ {label} باید در بازه اسپرینت «{sprint.title}» باشد",
            )


def _sees_all_tasks(auth: AuthContext) -> bool:
    return auth.role in TASK_ADMIN_ROLES


def _can_view_task(auth: AuthContext, task: Task) -> bool:
    if _sees_all_tasks(auth):
        return True
    return task.assignee_id == auth.user.id or task.created_by_id == auth.user.id


def _visible_task_filter(auth: AuthContext):
    return or_(Task.assignee_id == auth.user.id, Task.created_by_id == auth.user.id)


def _task_query(db: Session, auth: AuthContext):
    q = db.query(Task).filter(Task.org_id == auth.org.id)
    if not _sees_all_tasks(auth):
        q = q.filter(_visible_task_filter(auth))
    return q


def _get_task(db: Session, auth: AuthContext, task_id: str) -> Task:
    task = _task_query(db, auth).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="وظیفه یافت نشد")
    return task


def _attachment_out(item: TaskAttachment) -> TaskAttachmentOut:
    return TaskAttachmentOut(
        id=item.id,
        task_id=item.task_id,
        name=item.name,
        mime=item.mime,
        size=item.size,
        uploaded_by_id=item.uploaded_by_id,
        created_at=item.created_at,
        url=f"/tasks/{item.task_id}/attachments/{item.id}",
    )


def _comment_out(item: TaskComment) -> TaskCommentOut:
    return TaskCommentOut(
        id=item.id,
        task_id=item.task_id,
        author_id=item.author_id,
        body=item.body,
        created_at=item.created_at,
    )


def _history_out(item: TaskHistory) -> TaskHistoryOut:
    return TaskHistoryOut(
        id=item.id,
        task_id=item.task_id,
        actor_id=item.actor_id,
        field=item.field,
        from_value=item.from_value,
        to_value=item.to_value,
        created_at=item.created_at,
    )


def _counts(
    db: Session,
    org_id: str,
    task_ids: list[str],
    auth: AuthContext | None = None,
) -> dict[str, dict[str, int]]:
    result = {tid: {"comments": 0, "attachments": 0, "children": 0} for tid in task_ids}
    if not task_ids:
        return result
    for model, key in (
        (TaskComment, "comments"),
        (TaskAttachment, "attachments"),
    ):
        rows = (
            db.query(model.task_id, func.count(model.id))
            .filter(model.org_id == org_id, model.task_id.in_(task_ids))
            .group_by(model.task_id)
            .all()
        )
        for task_id, count in rows:
            if task_id in result:
                result[task_id][key] = int(count or 0)
    child_q = db.query(Task.parent_id, func.count(Task.id)).filter(
        Task.org_id == org_id, Task.parent_id.in_(task_ids)
    )
    if auth is not None and not _sees_all_tasks(auth):
        child_q = child_q.filter(_visible_task_filter(auth))
    for parent_id, count in child_q.group_by(Task.parent_id).all():
        if parent_id in result:
            result[parent_id]["children"] = int(count or 0)
    return result


def _lead_by_id(db: Session, task: Task) -> Lead | None:
    if not task.lead_id:
        return None
    return db.query(Lead).filter(Lead.id == task.lead_id).first()


def _task_out(db: Session, task: Task, lead: Lead | None = None) -> TaskOut:
    counts = _counts(db, task.org_id, [task.id]).get(task.id, {})
    if lead is None:
        lead = _lead_by_id(db, task)
    return task_to_out(
        task,
        comment_count=counts.get("comments", 0),
        attachment_count=counts.get("attachments", 0),
        child_count=counts.get("children", 0),
        lead_name=lead.name if lead else "",
        lead_tags=list(lead.tags or []) if lead else [],
    )


def _touch_task(db: Session, auth: AuthContext, task: Task) -> None:
    """Commit and refresh CRM indexes for a changed work item."""
    task.updated_at = datetime.utcnow()
    db.add(task)
    db.commit()
    db.refresh(task)
    try:
        from app.services.crm_index import ENTITY_TASK, enqueue_crm_index, enqueue_lead_refresh

        enqueue_crm_index(org_id=auth.org.id, entity_type=ENTITY_TASK, entity_id=task.id)
        if task.lead_id:
            enqueue_lead_refresh(auth.org.id, task.lead_id)
    except Exception:  # noqa: BLE001
        pass


def _validate_parent(db: Session, auth: AuthContext, task_id: str | None, parent_id: str | None) -> Task | None:
    if not parent_id:
        return None
    if task_id and parent_id == task_id:
        raise HTTPException(status_code=400, detail="وظیفه نمی‌تواند والد خودش باشد")
    parent = _task_query(db, auth).filter(Task.id == parent_id).first()
    if not parent:
        raise HTTPException(status_code=404, detail="وظیفه والد یافت نشد")
    # Prevent simple parent cycles
    seen: set[str] = set()
    cursor = parent
    while cursor and cursor.parent_id and cursor.parent_id not in seen:
        seen.add(cursor.parent_id)
        if task_id and cursor.parent_id == task_id:
            raise HTTPException(status_code=400, detail="چرخه در سلسله‌مراتب وظایف")
        cursor = _task_query(db, auth).filter(Task.id == cursor.parent_id).first()
    return parent


@router.get("", response_model=list[TaskOut])
def list_tasks(
    status: str | None = None,
    lead_id: str | None = None,
    sprint_id: str | None = None,
    parent_id: str | None = None,
    tag: str | None = None,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    q = _task_query(db, auth)
    if status:
        q = q.filter(Task.status == parse_task_status(status))
    if lead_id:
        q = q.filter(Task.lead_id == lead_id)
    if sprint_id:
        sprint = db.query(Sprint).filter(
            Sprint.id == sprint_id, Sprint.org_id == auth.org.id
        ).first()
        if not sprint:
            raise HTTPException(status_code=404, detail="اسپرینت یافت نشد")
        q = q.filter(Task.sprint_id == sprint_id)
    if parent_id:
        q = q.filter(Task.parent_id == parent_id)
    rows = q.limit(500).all()
    if tag:
        wanted = tag.strip().lower()
        rows = [r for r in rows if wanted in [str(t).lower() for t in (r.tags or [])]]
    rows.sort(
        key=lambda t: (
            STATUS_RANK.get(t.status.value, 99),
            int(getattr(t, "board_order", 0) or 0),
            t.created_at or datetime.min,
        )
    )
    counts = _counts(db, auth.org.id, [r.id for r in rows], auth)
    lead_ids = {r.lead_id for r in rows if r.lead_id}
    leads_by_id = (
        {
            lead.id: lead
            for lead in db.query(Lead)
            .filter(Lead.org_id == auth.org.id, Lead.id.in_(lead_ids))
            .all()
        }
        if lead_ids
        else {}
    )
    return [
        task_to_out(
            r,
            comment_count=counts[r.id]["comments"],
            attachment_count=counts[r.id]["attachments"],
            child_count=counts[r.id]["children"],
            lead_name=leads_by_id[r.lead_id].name if r.lead_id in leads_by_id else "",
            lead_tags=list(leads_by_id[r.lead_id].tags or []) if r.lead_id in leads_by_id else [],
        )
        for r in rows
    ]


@router.post("", response_model=TaskOut)
def create_task(body: TaskIn, auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    sprint = None
    if body.sprint_id:
        sprint = db.query(Sprint).filter(
            Sprint.id == body.sprint_id, Sprint.org_id == auth.org.id
        ).first()
        if not sprint:
            raise HTTPException(status_code=404, detail="اسپرینت یافت نشد")
    _validate_task_dates_in_sprint(sprint, body.start_at, body.due_at)
    parent = _validate_parent(db, auth, None, body.parent_id)
    if body.lead_id:
        task = create_task_for_contact(
            db,
            org_id=auth.org.id,
            lead_id=body.lead_id,
            sprint_id=body.sprint_id,
            title=body.title,
            message=body.message,
            assignee_id=body.assignee_id,
            created_by_id=auth.user.id,
            due_at=body.due_at,
            status=body.status,
            source=body.source or "manual",
            source_message_id=body.source_message_id,
            conversation_excerpt=body.conversation_excerpt,
            priority=body.priority,
            story_points=body.story_points,
            remaining_work=body.remaining_work,
            tags=body.tags,
            acceptance=body.acceptance,
            start_at=body.start_at,
            parent_id=parent.id if parent else None,
        )
        return _task_out(db, task)

    status = parse_task_status(body.status)
    task = Task(
        org_id=auth.org.id,
        sprint_id=body.sprint_id,
        title=body.title or (body.message[:80] if body.message else "وظیفه"),
        message=body.message,
        assignee_id=body.assignee_id or auth.user.id,
        created_by_id=auth.user.id,
        due_at=body.due_at,
        status=status,
        board_order=next_board_order(db, auth.org.id, status),
        source=(body.source or "manual").strip().lower() or "manual",
        source_message_id=(body.source_message_id or "").strip(),
        priority=normalize_priority(body.priority),
        story_points=body.story_points,
        remaining_work=body.remaining_work,
        tags=clean_tags(body.tags),
        acceptance=(body.acceptance or "").strip(),
        start_at=body.start_at,
        parent_id=parent.id if parent else None,
    )
    db.add(task)
    db.flush()
    log_history(db, task, actor_id=auth.user.id, field="created", to_value=task.title or "")
    if parent:
        log_history(db, task, actor_id=auth.user.id, field="parent", to_value=parent.id)
    db.commit()
    db.refresh(task)
    try:
        from app.services.crm_index import ENTITY_TASK, enqueue_crm_index

        enqueue_crm_index(org_id=auth.org.id, entity_type=ENTITY_TASK, entity_id=task.id)
    except Exception:  # noqa: BLE001
        pass
    return _task_out(db, task)


@router.post("/board-order")
def update_board_order(
    body: TaskBoardReorderIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    if not body.updates:
        return {"ok": True}
    ids = [u.id for u in body.updates]
    rows = _task_query(db, auth).filter(Task.id.in_(ids)).all()
    by_id = {r.id: r for r in rows}
    now = datetime.utcnow()
    for item in body.updates:
        task = by_id.get(item.id)
        if not task:
            continue
        status = parse_task_status(item.status, task.status)
        if status != task.status:
            log_history(
                db,
                task,
                actor_id=auth.user.id,
                field="status",
                from_value=task.status.value,
                to_value=status.value,
            )
        task.status = status
        task.board_order = int(item.board_order)
        task.updated_at = now
        db.add(task)
    db.commit()
    try:
        from app.services.crm_index import ENTITY_TASK, enqueue_crm_index

        for item in body.updates:
            enqueue_crm_index(org_id=auth.org.id, entity_type=ENTITY_TASK, entity_id=item.id)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "updated": len(body.updates)}


def _set_status(db: Session, auth: AuthContext, task_id: str, status: TaskStatus) -> Task:
    task = _get_task(db, auth, task_id)
    if task.status != status:
        task.board_order = next_board_order(db, auth.org.id, status)
        log_history(
            db,
            task,
            actor_id=auth.user.id,
            field="status",
            from_value=task.status.value,
            to_value=status.value,
        )
        task.status = status
    task.updated_at = datetime.utcnow()
    db.add(task)
    db.commit()
    db.refresh(task)
    try:
        from app.services.crm_index import ENTITY_TASK, enqueue_crm_index, enqueue_lead_refresh

        enqueue_crm_index(org_id=auth.org.id, entity_type=ENTITY_TASK, entity_id=task.id)
        if task.lead_id:
            enqueue_lead_refresh(auth.org.id, task.lead_id)
    except Exception:  # noqa: BLE001
        pass
    return task


@router.get("/reminders/due")
def reminders_due(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    """Badge feed: what is due now, plus the rest of the week."""
    from app.services.reminders import summary

    return summary(db, org_id=auth.org.id)


@router.get("/{task_id}", response_model=TaskDetailOut)
def get_task(task_id: str, auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    task = _get_task(db, auth, task_id)
    comments = (
        db.query(TaskComment)
        .filter(TaskComment.org_id == auth.org.id, TaskComment.task_id == task.id)
        .order_by(TaskComment.created_at.asc())
        .all()
    )
    attachments = (
        db.query(TaskAttachment)
        .filter(TaskAttachment.org_id == auth.org.id, TaskAttachment.task_id == task.id)
        .order_by(TaskAttachment.created_at.asc())
        .all()
    )
    history = (
        db.query(TaskHistory)
        .filter(TaskHistory.org_id == auth.org.id, TaskHistory.task_id == task.id)
        .order_by(TaskHistory.created_at.desc())
        .limit(200)
        .all()
    )
    children = [
        child
        for child in db.query(Task)
        .filter(Task.org_id == auth.org.id, Task.parent_id == task.id)
        .order_by(Task.created_at.asc())
        .all()
        if _can_view_task(auth, child)
    ]
    child_counts = _counts(db, auth.org.id, [c.id for c in children], auth)
    counts = _counts(db, auth.org.id, [task.id], auth).get(task.id, {})
    current_lead = _lead_by_id(db, task)
    child_lead_ids = {c.lead_id for c in children if c.lead_id}
    child_leads = (
        {
            lead.id: lead
            for lead in db.query(Lead)
            .filter(Lead.org_id == auth.org.id, Lead.id.in_(child_lead_ids))
            .all()
        }
        if child_lead_ids
        else {}
    )
    base = task_to_out(
        task,
        comment_count=counts.get("comments", 0),
        attachment_count=counts.get("attachments", 0),
        child_count=counts.get("children", 0),
        lead_name=current_lead.name if current_lead else "",
        lead_tags=list(current_lead.tags or []) if current_lead else [],
    )
    parent_title = ""
    if task.parent_id:
        parent = _task_query(db, auth).filter(Task.id == task.parent_id).first()
        parent_title = parent.title if parent else ""
    return TaskDetailOut(
        **base.model_dump(),
        comments=[_comment_out(c) for c in comments],
        attachments=[_attachment_out(a) for a in attachments],
        history=[_history_out(h) for h in history],
        children=[
            task_to_out(
                c,
                comment_count=child_counts[c.id]["comments"],
                attachment_count=child_counts[c.id]["attachments"],
                child_count=child_counts[c.id]["children"],
                lead_name=child_leads[c.lead_id].name if c.lead_id in child_leads else "",
                lead_tags=(
                    list(child_leads[c.lead_id].tags or []) if c.lead_id in child_leads else []
                ),
            )
            for c in children
        ],
        parent_title=parent_title,
    )


@router.patch("/{task_id}", response_model=TaskOut)
def patch_task(
    task_id: str,
    body: TaskPatchIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    task = _get_task(db, auth, task_id)
    data = body.model_dump(exclude_unset=True)

    def tracked(field: str, old: object, new: object) -> None:
        if str(old or "") != str(new or ""):
            log_history(
                db,
                task,
                actor_id=auth.user.id,
                field=field,
                from_value=str(old or ""),
                to_value=str(new or ""),
            )

    if "title" in data and data["title"] is not None:
        title = str(data["title"]).strip()
        if title:
            tracked("title", task.title, title[:200])
            task.title = title[:200]
    if "message" in data and data["message"] is not None:
        if str(data["message"]) != (task.message or ""):
            log_history(db, task, actor_id=auth.user.id, field="description", to_value="")
        task.message = str(data["message"])
    if "assignee_id" in data:
        tracked("assignee", task.assignee_id, data["assignee_id"] or None)
        task.assignee_id = data["assignee_id"] or None
    if "lead_id" in data:
        task.lead_id = data["lead_id"] or None
    if "sprint_id" in data:
        sprint_id = data["sprint_id"]
        if sprint_id and not db.query(Sprint).filter(
            Sprint.id == sprint_id, Sprint.org_id == auth.org.id
        ).first():
            raise HTTPException(status_code=404, detail="اسپرینت یافت نشد")
        tracked("sprint", task.sprint_id, sprint_id)
        task.sprint_id = sprint_id or None
    if "due_at" in data:
        tracked("due_at", task.due_at, data["due_at"])
        task.due_at = data["due_at"]
    if "start_at" in data:
        tracked("start_at", task.start_at, data["start_at"])
        task.start_at = data["start_at"]
    if "status" in data and data["status"] is not None:
        new_status = parse_task_status(str(data["status"]), task.status)
        if new_status != task.status:
            task.board_order = next_board_order(db, auth.org.id, new_status)
            log_history(
                db,
                task,
                actor_id=auth.user.id,
                field="status",
                from_value=task.status.value,
                to_value=new_status.value,
            )
            task.status = new_status
    if "priority" in data and data["priority"] is not None:
        new_priority = normalize_priority(int(data["priority"]), task.priority or 2)
        tracked("priority", task.priority, new_priority)
        task.priority = new_priority
    if "story_points" in data:
        task.story_points = data["story_points"]
    if "remaining_work" in data:
        task.remaining_work = data["remaining_work"]
    if "tags" in data:
        new_tags = clean_tags(data["tags"])
        tracked("tags", ",".join(task.tags or []), ",".join(new_tags))
        task.tags = new_tags
    if "acceptance" in data and data["acceptance"] is not None:
        task.acceptance = str(data["acceptance"])
    if "parent_id" in data:
        parent = _validate_parent(db, auth, task.id, data["parent_id"])
        new_parent = parent.id if parent else None
        tracked("parent", task.parent_id, new_parent)
        task.parent_id = new_parent

    _touch_task(db, auth, task)
    return _task_out(db, task)


@router.delete("/{task_id}")
def delete_task(
    task_id: str,
    auth: AuthContext = Depends(require_roles(MemberRole.admin)),
    db: Session = Depends(get_db),
):
    task = _get_task(db, auth, task_id)
    db.query(TaskComment).filter(
        TaskComment.org_id == auth.org.id, TaskComment.task_id == task.id
    ).delete(synchronize_session=False)
    db.query(TaskAttachment).filter(
        TaskAttachment.org_id == auth.org.id, TaskAttachment.task_id == task.id
    ).delete(synchronize_session=False)
    db.query(TaskHistory).filter(
        TaskHistory.org_id == auth.org.id, TaskHistory.task_id == task.id
    ).delete(synchronize_session=False)
    # Orphan children rather than deleting a whole subtree.
    db.query(Task).filter(
        Task.org_id == auth.org.id, Task.parent_id == task.id
    ).update({Task.parent_id: None}, synchronize_session=False)
    db.delete(task)
    db.commit()
    task_files.remove_task_dir(auth.org.id, task_id)
    return {"ok": True, "id": task_id}


@router.post("/{task_id}/comments", response_model=TaskCommentOut)
def add_comment(
    task_id: str,
    body: TaskCommentIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    task = _get_task(db, auth, task_id)
    text = body.body.strip()
    if not text:
        raise HTTPException(status_code=400, detail="متن نظر خالی است")
    comment = TaskComment(
        org_id=auth.org.id,
        task_id=task.id,
        author_id=auth.user.id,
        body=text,
    )
    db.add(comment)
    log_history(db, task, actor_id=auth.user.id, field="comment", to_value=text[:160])
    task.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(comment)
    return _comment_out(comment)


@router.delete("/{task_id}/comments/{comment_id}")
def delete_comment(
    task_id: str,
    comment_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    task = _get_task(db, auth, task_id)
    comment = (
        db.query(TaskComment)
        .filter(
            TaskComment.id == comment_id,
            TaskComment.org_id == auth.org.id,
            TaskComment.task_id == task.id,
        )
        .first()
    )
    if not comment:
        raise HTTPException(status_code=404, detail="نظر یافت نشد")
    db.delete(comment)
    db.commit()
    return {"ok": True, "id": comment_id}


@router.post("/{task_id}/attachments", response_model=TaskAttachmentOut)
async def upload_attachment(
    task_id: str,
    file: UploadFile = File(...),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    task = _get_task(db, auth, task_id)
    content = await file.read(task_files.MAX_ATTACHMENT_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="فایل خالی است")
    if len(content) > task_files.MAX_ATTACHMENT_BYTES:
        raise HTTPException(status_code=413, detail="حجم فایل بیش از ۱۰ مگابایت است")
    name = task_files.clean_filename(file.filename)
    try:
        stored = task_files.save_attachment(
            org_id=auth.org.id, task_id=task.id, filename=name, content=content
        )
    except ValueError:
        raise HTTPException(status_code=400, detail="مسیر ذخیره‌سازی نامعتبر است")
    item = TaskAttachment(
        org_id=auth.org.id,
        task_id=task.id,
        uploaded_by_id=auth.user.id,
        name=name,
        mime=(file.content_type or "")[:120],
        size=len(content),
        path=stored,
    )
    db.add(item)
    log_history(db, task, actor_id=auth.user.id, field="attachment", to_value=name)
    task.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(item)
    return _attachment_out(item)


@router.get("/{task_id}/attachments/{attachment_id}")
def download_attachment(
    task_id: str,
    attachment_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    task = _get_task(db, auth, task_id)
    item = (
        db.query(TaskAttachment)
        .filter(
            TaskAttachment.id == attachment_id,
            TaskAttachment.org_id == auth.org.id,
            TaskAttachment.task_id == task.id,
        )
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="پیوست یافت نشد")
    path = task_files.resolve_attachment(item.path)
    if not path:
        raise HTTPException(status_code=404, detail="فایل پیوست یافت نشد")
    return FileResponse(
        path,
        media_type=task_files.download_media_type(item.mime),
        filename=item.name or path.name,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.delete("/{task_id}/attachments/{attachment_id}")
def delete_attachment(
    task_id: str,
    attachment_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    task = _get_task(db, auth, task_id)
    item = (
        db.query(TaskAttachment)
        .filter(
            TaskAttachment.id == attachment_id,
            TaskAttachment.org_id == auth.org.id,
            TaskAttachment.task_id == task.id,
        )
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="پیوست یافت نشد")
    task_files.remove_attachment(item.path)
    db.delete(item)
    log_history(db, task, actor_id=auth.user.id, field="attachment_removed", to_value=item.name)
    task.updated_at = datetime.utcnow()
    db.commit()
    return {"ok": True, "id": attachment_id}


@router.post("/{task_id}/done", response_model=TaskOut)
def complete_task(task_id: str, auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    return _task_out(db, _set_status(db, auth, task_id, TaskStatus.done))


@router.post("/{task_id}/cancel", response_model=TaskOut)
def cancel_task(task_id: str, auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    return _task_out(db, _set_status(db, auth, task_id, TaskStatus.cancelled))
