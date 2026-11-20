"""Profile serialization helpers shared by auth and team endpoints."""

from __future__ import annotations

from app.models import User


def avatar_url(user: User) -> str:
    if not user.avatar_data:
        return ""
    version = int(user.avatar_updated_at.timestamp()) if user.avatar_updated_at else 0
    return f"/avatars/{user.id}?v={version}"


def user_display_name(user: User) -> str:
    """Best human label: profile display name, then full name, then phone.

    Invited members used to be seeded with their phone number as display_name,
    so a display name that is just the phone is treated as unset.
    """
    phone = (user.phone or "").strip()
    name = (user.display_name or "").strip()
    if name and name != phone:
        return name
    combo = f"{user.first_name or ''} {user.last_name or ''}".strip()
    if combo:
        return combo
    return name or phone


def user_payload(user: User) -> dict:
    return {
        "id": user.id,
        "phone": user.phone,
        "display_name": user_display_name(user),
        "first_name": user.first_name or "",
        "last_name": user.last_name or "",
        "email": user.email or "",
        "birthdate": user.birthdate.isoformat() if user.birthdate else None,
        "job_title": user.job_title or "",
        "bio": user.bio or "",
        "avatar_url": avatar_url(user),
    }
