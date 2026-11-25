"""Persist recent HTTP/API exceptions for super-admin review."""

from __future__ import annotations

import re
from datetime import datetime

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import ExceptionLog, uid

_MAX_ROWS = 500
_KEEP_AFTER_PRUNE = 450
_TRACEBACK_MAX = 12000
_MESSAGE_MAX = 2000


def _redact(text: str) -> str:
    t = text or ""
    t = re.sub(r"(Bearer\s+)[^\s]+", r"\1[redacted]", t, flags=re.I)
    t = re.sub(
        r"(password|token|secret|api_key)(\s*[=:]\s*)[^\s,&]+",
        r"\1\2[redacted]",
        t,
        flags=re.I,
    )
    return t


def record_exception(
    *,
    method: str,
    path: str,
    exception_type: str = "",
    message: str = "",
    traceback_text: str = "",
    status_code: int = 500,
    db: Session | None = None,
) -> str | None:
    """Insert one row; prune oldest when over cap. Returns new row id."""
    own = db is None
    session = db or SessionLocal()
    try:
        row = ExceptionLog(
            id=uid(),
            method=(method or "")[:12],
            path=(path or "")[:500],
            status_code=int(status_code or 500),
            exception_type=(exception_type or "")[:120],
            message=_redact((message or "")[:_MESSAGE_MAX]),
            traceback=_redact((traceback_text or "")[:_TRACEBACK_MAX]),
            created_at=datetime.utcnow(),
        )
        session.add(row)
        session.flush()
        count = session.query(ExceptionLog).count()
        if count > _MAX_ROWS:
            stale = (
                session.query(ExceptionLog)
                .order_by(ExceptionLog.created_at.asc())
                .limit(max(0, count - _KEEP_AFTER_PRUNE))
                .all()
            )
            for old in stale:
                session.delete(old)
        if own:
            session.commit()
        return row.id
    except Exception:
        if own:
            session.rollback()
        return None
    finally:
        if own:
            session.close()


def list_exceptions(
    db: Session,
    *,
    limit: int = 80,
    offset: int = 0,
) -> tuple[list[ExceptionLog], int]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    q = db.query(ExceptionLog).order_by(ExceptionLog.created_at.desc())
    total = q.count()
    rows = q.offset(offset).limit(limit).all()
    return rows, total


def clear_exceptions(db: Session) -> int:
    n = db.query(ExceptionLog).delete(synchronize_session=False)
    db.commit()
    return int(n or 0)