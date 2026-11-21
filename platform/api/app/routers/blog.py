from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import SuperAuthContext, get_super_auth
from app.models import BlogPost

router = APIRouter(prefix="/blog", tags=["blog"])


class BlogPostCreate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    slug: str = Field(default="", max_length=240)
    excerpt: str = Field(default="", max_length=1200)
    content: str = ""
    status: Literal["draft", "published"] = "draft"


class BlogPostPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    slug: str | None = Field(default=None, max_length=240)
    excerpt: str | None = Field(default=None, max_length=1200)
    content: str | None = None
    status: Literal["draft", "published"] | None = None


class BlogPostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    slug: str
    excerpt: str
    content: str
    status: str
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None


class BlogPostSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    slug: str
    excerpt: str
    published_at: datetime | None


def _slugify(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).strip().lower()
    value = re.sub(r"[^\w-]+", "-", value, flags=re.UNICODE)
    return re.sub(r"[-_]+", "-", value).strip("-")[:240]


def _post_slug(title: str, requested_slug: str) -> str:
    slug = _slugify(requested_slug or title)
    if not slug:
        raise HTTPException(status_code=422, detail="عنوان یا نشانی مطلب معتبر نیست")
    return slug


def _ensure_unique_slug(db: Session, slug: str, exclude_id: str | None = None) -> None:
    query = db.query(BlogPost).filter(BlogPost.slug == slug)
    if exclude_id:
        query = query.filter(BlogPost.id != exclude_id)
    if query.first():
        raise HTTPException(status_code=409, detail="این نشانی قبلاً استفاده شده است")


def _validate_publishable(title: str, content: str, status: str) -> None:
    if not title.strip():
        raise HTTPException(status_code=422, detail="عنوان مطلب لازم است")
    if status == "published" and not content.strip():
        raise HTTPException(status_code=422, detail="برای انتشار، متن مطلب را وارد کنید")


@router.get("", response_model=list[BlogPostSummary])
def list_public_posts(
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    return (
        db.query(BlogPost)
        .filter(BlogPost.status == "published")
        .order_by(BlogPost.published_at.desc(), BlogPost.created_at.desc())
        .limit(limit)
        .all()
    )


@router.get("/admin/posts", response_model=list[BlogPostOut])
def list_admin_posts(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    return db.query(BlogPost).order_by(BlogPost.updated_at.desc()).all()


@router.post("/admin/posts", response_model=BlogPostOut, status_code=201)
def create_post(
    body: BlogPostCreate,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    title = body.title.strip()
    content = body.content
    _validate_publishable(title, content, body.status)
    slug = _post_slug(title, body.slug)
    _ensure_unique_slug(db, slug)

    post = BlogPost(
        title=title,
        slug=slug,
        excerpt=body.excerpt.strip(),
        content=content,
        status=body.status,
        published_at=datetime.utcnow() if body.status == "published" else None,
    )
    db.add(post)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="این نشانی قبلاً استفاده شده است") from exc
    db.refresh(post)
    return post


@router.patch("/admin/posts/{post_id}", response_model=BlogPostOut)
def patch_post(
    post_id: str,
    body: BlogPostPatch,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    post = db.get(BlogPost, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="مطلب پیدا نشد")

    data = body.model_dump(exclude_unset=True)
    title = data.get("title") or post.title
    content = data.get("content")
    if content is None:
        content = post.content
    status = data.get("status") or post.status
    title = (title or "").strip()
    _validate_publishable(title, content or "", status or "draft")

    if "slug" in data or "title" in data:
        slug = _post_slug(title, data.get("slug") or post.slug)
        _ensure_unique_slug(db, slug, exclude_id=post.id)
        post.slug = slug
    if "title" in data:
        post.title = title
    if "excerpt" in data and data["excerpt"] is not None:
        post.excerpt = data["excerpt"].strip()
    if "content" in data and data["content"] is not None:
        post.content = data["content"]
    if "status" in data and data["status"] is not None:
        if data["status"] == "published" and post.status != "published":
            post.published_at = datetime.utcnow()
        elif data["status"] == "draft":
            post.published_at = None
        post.status = data["status"]

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="این نشانی قبلاً استفاده شده است") from exc
    db.refresh(post)
    return post


@router.delete("/admin/posts/{post_id}")
def delete_post(
    post_id: str,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    post = db.get(BlogPost, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="مطلب پیدا نشد")
    db.delete(post)
    db.commit()
    return {"ok": True}


@router.get("/{slug}", response_model=BlogPostOut)
def get_public_post(slug: str, db: Session = Depends(get_db)):
    post = (
        db.query(BlogPost)
        .filter(BlogPost.slug == slug, BlogPost.status == "published")
        .first()
    )
    if not post:
        raise HTTPException(status_code=404, detail="مطلب پیدا نشد")
    return post
