from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, get_auth
from app.models import Sprint, Task
from app.schemas import SprintIn, SprintOut, SprintPatchIn

router = APIRouter(prefix="/sprints", tags=["sprints"])


def ensure_sprint_dates_available(
    db: Session,
    org_id: str,
    starts_on: date | None,
    ends_on: date | None,
    exclude_sprint_id: str | None = None,
) -> None:
    if bool(starts_on) != bool(ends_on):
        raise HTTPException(
            status_code=422,
            detail="برای تعیین بازه اسپرینت، تاریخ شروع و پایان را هر دو انتخاب کنید",
        )
    if not starts_on:
        return

    query = db.query(Sprint).filter(
        Sprint.org_id == org_id,
        Sprint.starts_on.is_not(None),
        Sprint.ends_on.is_not(None),
        Sprint.starts_on <= ends_on,
        Sprint.ends_on >= starts_on,
    )
    if exclude_sprint_id:
        query = query.filter(Sprint.id != exclude_sprint_id)
    collision = query.first()
    if collision:
        raise HTTPException(
            status_code=409,
            detail=f"بازه زمانی با اسپرینت «{collision.title}» هم‌پوشانی دارد",
        )


def sprint_to_out(sprint: Sprint) -> SprintOut:
    return SprintOut(
        id=sprint.id,
        title=sprint.title,
        goal=sprint.goal or "",
        starts_on=sprint.starts_on,
        ends_on=sprint.ends_on,
        created_at=sprint.created_at,
    )


@router.get("", response_model=list[SprintOut])
def list_sprints(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    sprints = (
        db.query(Sprint)
        .filter(Sprint.org_id == auth.org.id)
        .order_by(Sprint.created_at.desc())
        .all()
    )
    return [sprint_to_out(sprint) for sprint in sprints]


@router.post("", response_model=SprintOut, status_code=201)
def create_sprint(
    body: SprintIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="عنوان اسپرینت الزامی است")
    if body.starts_on and body.ends_on and body.ends_on < body.starts_on:
        raise HTTPException(status_code=422, detail="تاریخ پایان نمی‌تواند قبل از تاریخ شروع باشد")
    ensure_sprint_dates_available(db, auth.org.id, body.starts_on, body.ends_on)

    sprint = Sprint(
        org_id=auth.org.id,
        title=title,
        goal=body.goal.strip(),
        starts_on=body.starts_on,
        ends_on=body.ends_on,
    )
    db.add(sprint)
    db.commit()
    db.refresh(sprint)
    return sprint_to_out(sprint)


@router.get("/{sprint_id}", response_model=SprintOut)
def get_sprint(
    sprint_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    sprint = (
        db.query(Sprint)
        .filter(Sprint.id == sprint_id, Sprint.org_id == auth.org.id)
        .first()
    )
    if not sprint:
        raise HTTPException(status_code=404, detail="اسپرینت یافت نشد")
    return sprint_to_out(sprint)


@router.patch("/{sprint_id}", response_model=SprintOut)
def patch_sprint(
    sprint_id: str,
    body: SprintPatchIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    sprint = (
        db.query(Sprint)
        .filter(Sprint.id == sprint_id, Sprint.org_id == auth.org.id)
        .first()
    )
    if not sprint:
        raise HTTPException(status_code=404, detail="اسپرینت یافت نشد")

    data = body.model_dump(exclude_unset=True)
    starts_on = data.get("starts_on", sprint.starts_on)
    ends_on = data.get("ends_on", sprint.ends_on)
    if starts_on and ends_on and ends_on < starts_on:
        raise HTTPException(status_code=422, detail="تاریخ پایان نمی‌تواند قبل از تاریخ شروع باشد")
    ensure_sprint_dates_available(
        db,
        auth.org.id,
        starts_on,
        ends_on,
        exclude_sprint_id=sprint.id,
    )

    if "title" in data and data["title"] is not None:
        title = data["title"].strip()
        if not title:
            raise HTTPException(status_code=422, detail="عنوان اسپرینت الزامی است")
        sprint.title = title
    if "goal" in data and data["goal"] is not None:
        sprint.goal = data["goal"].strip()
    if "starts_on" in data:
        sprint.starts_on = starts_on
    if "ends_on" in data:
        sprint.ends_on = ends_on

    db.commit()
    db.refresh(sprint)
    return sprint_to_out(sprint)


@router.delete("/{sprint_id}")
def delete_sprint(
    sprint_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    sprint = (
        db.query(Sprint)
        .filter(Sprint.id == sprint_id, Sprint.org_id == auth.org.id)
        .first()
    )
    if not sprint:
        raise HTTPException(status_code=404, detail="اسپرینت یافت نشد")

    db.query(Task).filter(
        Task.sprint_id == sprint.id,
        Task.org_id == auth.org.id,
    ).update(
        {Task.sprint_id: None},
        synchronize_session=False,
    )
    db.delete(sprint)
    db.commit()
    return {"ok": True}
