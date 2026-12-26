"""Deterministic de-duplication for AI-created follow-up tasks."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.models import Task, TaskStatus
from app.services.task_work_items import log_history, normalize_priority

MAX_OPEN_AI_TASKS_PER_STAGE = 3

_WS = re.compile(r"\s+")
# «ارسال» is the action verb and must stay significant.
_STOPWORDS = {
    "به", "برای", "از", "با", "را", "که", "و", "یا", "در", "بر", "این", "آن",
    "خود", "یک", "جهت", "مشتری", "مشتریان", "لطفا", "کرده", "نماید", "کنید",
}


def _fold(text: str) -> str:
    t = (text or "").strip().lower()
    t = t.replace("ي", "ی").replace("ك", "ک").replace("ة", "ه")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.replace("‌", " ").replace("­", " ")
    return _WS.sub(" ", t).strip()


def _keywords(folded: str) -> set[str]:
    return {w for w in folded.split(" ") if len(w) > 1 and w not in _STOPWORDS}


def _same_matter(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if len(a) >= 4 and (a in b or b in a):
        return True
    return len(_keywords(a) & _keywords(b)) >= 2


def find_merge_candidate(
    db: Session,
    *,
    org_id: str,
    lead_id: str,
    stage: str,
    title: str,
    reuse: str | None = None,
) -> Task | None:
    """Return the open AI task this new title should fold into, or None.

    Callers own the transaction; nothing here commits.
    """
    query = db.query(Task).filter(
        Task.org_id == org_id,
        Task.lead_id == lead_id,
        Task.source == "ai",
        Task.status.in_([TaskStatus.open, TaskStatus.in_progress]),
    )
    want_stage = (stage or "").strip()
    if want_stage:
        query = query.filter(Task.stage == want_stage)
    rows = query.order_by(Task.created_at.desc()).all()

    wanted = _fold(reuse or "")
    if wanted:
        for t in rows:
            if _fold(t.title or "") == wanted:
                return t
    probe = _fold(title or reuse or "")
    if probe:
        for t in rows:
            if _same_matter(probe, _fold(t.title or "")):
                return t
    if len(rows) >= MAX_OPEN_AI_TASKS_PER_STAGE:
        return rows[0]
    return None


def apply_merge(
    db: Session, task: Task, *, message: str, due_hours: int, priority: int
) -> Task:
    """Fold a new AI request into an existing task; caller commits."""
    now = datetime.utcnow()
    text = (message or "").strip()
    if text:
        line = f"[AI {now.strftime('%Y-%m-%d %H:%M')}] {text}"
        existing = (task.message or "").rstrip()
        task.message = f"{existing}\n{line}".strip() if existing else line
    wanted_due = now + timedelta(hours=max(float(due_hours or 0), 0.0))
    task.due_at = max(task.due_at or wanted_due, wanted_due)
    task.priority = min(
        normalize_priority(getattr(task, "priority", None), fallback=priority),
        normalize_priority(priority),
    )
    log_history(
        db,
        task,
        actor_id=None,
        field="merged",
        to_value=(task.title or "")[:200],
    )
    db.add(task)
    db.flush()
    return task
