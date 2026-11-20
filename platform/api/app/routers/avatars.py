"""Public avatar delivery.

Profile pictures are small, non-sensitive, and referenced from ``<img>`` tags,
so they are served without a Bearer token. The filename version query string
keeps browsers from showing a stale picture after an update.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User

router = APIRouter(prefix="/avatars", tags=["avatars"])


@router.get("/{user_id}")
def get_avatar(user_id: str, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user or not user.avatar_data:
        raise HTTPException(status_code=404, detail="تصویر یافت نشد")
    return Response(
        content=bytes(user.avatar_data),
        media_type=user.avatar_mime or "image/png",
        headers={
            "Cache-Control": "public, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )
