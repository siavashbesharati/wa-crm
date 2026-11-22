from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import datetime
from typing import Literal
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import SuperAuthContext, get_super_auth
from app.models import BlogAuthorProfile, BlogPost

router = APIRouter(prefix="/blog", tags=["blog"])
logger = logging.getLogger(__name__)
BLOG_AUTHOR_ID = "main"
MAX_AUTHOR_AVATAR_BYTES = 2 * 1024 * 1024
AUTHOR_AVATAR_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
MAX_COVER_IMAGE_BYTES = 5 * 1024 * 1024
COVER_IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


class BlogFAQItem(BaseModel):
    question: str = Field(min_length=1, max_length=240)
    answer: str = Field(min_length=1, max_length=2000)


class BlogPostCreate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    slug: str = Field(default="", max_length=240)
    excerpt: str = Field(default="", max_length=1200)
    content: str = ""
    status: Literal["draft", "published"] = "draft"
    seo_title: str = Field(default="", max_length=240)
    seo_description: str = Field(default="", max_length=320)
    focus_keyword: str = Field(default="", max_length=120)
    cover_image_url: str = Field(default="", max_length=1000)
    cover_image_alt: str = Field(default="", max_length=240)
    canonical_url: str = Field(default="", max_length=1000)
    is_indexable: bool = True
    faq: list[BlogFAQItem] = Field(default_factory=list)


class BlogPostPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    slug: str | None = Field(default=None, max_length=240)
    excerpt: str | None = Field(default=None, max_length=1200)
    content: str | None = None
    status: Literal["draft", "published"] | None = None
    seo_title: str | None = Field(default=None, max_length=240)
    seo_description: str | None = Field(default=None, max_length=320)
    focus_keyword: str | None = Field(default=None, max_length=120)
    cover_image_url: str | None = Field(default=None, max_length=1000)
    cover_image_alt: str | None = Field(default=None, max_length=240)
    canonical_url: str | None = Field(default=None, max_length=1000)
    is_indexable: bool | None = None
    faq: list[BlogFAQItem] | None = None


class BlogAuthorProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    job_title: str = Field(default="", max_length=160)
    bio: str = Field(default="", max_length=2000)
    website: str = Field(default="", max_length=500)
    email: str = Field(default="", max_length=200)
    same_as: list[str] = Field(default_factory=list, max_length=10)


class BlogAuthorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    job_title: str
    bio: str
    website: str
    email: str
    same_as: list[str]
    avatar_url: str


class BlogPostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    slug: str
    excerpt: str
    content: str
    status: str
    seo_title: str
    seo_description: str
    focus_keyword: str
    cover_image_url: str
    cover_image_alt: str
    canonical_url: str
    is_indexable: bool
    faq: list[BlogFAQItem]
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None


class BlogPostPublicOut(BlogPostOut):
    author: BlogAuthorOut


class BlogPostSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    slug: str
    excerpt: str
    seo_description: str
    canonical_url: str
    is_indexable: bool
    updated_at: datetime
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


def _validate_publishable(
    title: str,
    content: str,
    status: str,
    cover_image_url: str = "",
    cover_image_alt: str = "",
    has_cover_image_data: bool = False,
) -> None:
    if not title.strip():
        raise HTTPException(status_code=422, detail="عنوان مطلب لازم است")
    if status == "published" and not content.strip():
        raise HTTPException(status_code=422, detail="برای انتشار، متن مطلب را وارد کنید")
    if status == "published" and (cover_image_url or has_cover_image_data) and not cover_image_alt.strip():
        raise HTTPException(status_code=422, detail="برای تصویر شاخص، متن جایگزین وارد کنید")


def _faq_payload(items: list[BlogFAQItem]) -> list[dict[str, str]]:
    result = []
    for item in items:
        question = item.question.strip()
        answer = item.answer.strip()
        if not question or not answer:
            raise HTTPException(status_code=422, detail="پرسش‌های متداول باید پرسش و پاسخ کامل داشته باشند")
        result.append({"question": question, "answer": answer})
    return result


def _validate_url(value: str, label: str) -> str:
    value = value.strip()
    if value:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise HTTPException(status_code=422, detail=f"نشانی {label} باید با http یا https باشد")
    return value


def _get_or_create_author(db: Session) -> BlogAuthorProfile:
    profile = db.get(BlogAuthorProfile, BLOG_AUTHOR_ID)
    if profile is None:
        profile = BlogAuthorProfile(id=BLOG_AUTHOR_ID)
        db.add(profile)
        db.flush()
    return profile


def _author_payload(profile: BlogAuthorProfile | None) -> dict:
    if profile is None:
        return {
            "name": "تیم بیدار",
            "job_title": "",
            "bio": "",
            "website": "",
            "email": "",
            "same_as": [],
            "avatar_url": "",
        }
    avatar_url = ""
    if profile.avatar_data:
        version = int(profile.updated_at.timestamp() * 1_000_000) if profile.updated_at else 0
        avatar_url = f"/blog/author/avatar?v={version}"
    return {
        "name": profile.name,
        "job_title": profile.job_title,
        "bio": profile.bio,
        "website": profile.website,
        "email": profile.email,
        "same_as": profile.same_as or [],
        "avatar_url": avatar_url,
    }


def _cover_image_url(post: BlogPost) -> str:
    version = int(post.updated_at.timestamp() * 1_000_000) if post.updated_at else 0
    return f"/blog/image/{quote(post.slug, safe='')}?v={version}"


def _post_payload(post: BlogPost) -> dict:
    result = BlogPostOut.model_validate(post).model_dump()
    if post.cover_image_data:
        result["cover_image_url"] = _cover_image_url(post)
    return result


@router.get("", response_model=list[BlogPostSummary])
def list_public_posts(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return (
        db.query(BlogPost)
        .filter(BlogPost.status == "published")
        .order_by(BlogPost.published_at.desc(), BlogPost.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.get("/author", response_model=BlogAuthorOut)
def get_public_author(db: Session = Depends(get_db)):
    return _author_payload(db.get(BlogAuthorProfile, BLOG_AUTHOR_ID))


@router.get("/author/avatar")
def get_public_author_avatar(db: Session = Depends(get_db)):
    profile = db.get(BlogAuthorProfile, BLOG_AUTHOR_ID)
    if not profile or not profile.avatar_data:
        raise HTTPException(status_code=404, detail="تصویر نویسنده یافت نشد")
    return Response(
        content=bytes(profile.avatar_data),
        media_type=profile.avatar_mime or "image/png",
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/admin/posts", response_model=list[BlogPostOut])
def list_admin_posts(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    posts = db.query(BlogPost).order_by(BlogPost.updated_at.desc()).all()
    return [_post_payload(post) for post in posts]


@router.get("/admin/author", response_model=BlogAuthorOut)
def get_admin_author(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    return _author_payload(db.get(BlogAuthorProfile, BLOG_AUTHOR_ID))


@router.put("/admin/author", response_model=BlogAuthorOut)
def update_admin_author(
    body: BlogAuthorProfileIn,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    website = _validate_url(body.website, "وب‌سایت")
    same_as = [_validate_url(url, "شبکه اجتماعی") for url in body.same_as]
    profile = _get_or_create_author(db)
    profile.name = body.name.strip()
    profile.job_title = body.job_title.strip()
    profile.bio = body.bio.strip()
    profile.website = website
    profile.email = body.email.strip()
    profile.same_as = [url for url in same_as if url]
    profile.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(profile)
    return _author_payload(profile)


@router.post("/admin/author/avatar")
async def upload_author_avatar(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    mime = (file.content_type or "").split(";")[0].strip().lower()
    if mime not in AUTHOR_AVATAR_MIMES:
        raise HTTPException(status_code=400, detail="فقط تصویر PNG، JPG، WebP یا GIF مجاز است")
    content = await file.read(MAX_AUTHOR_AVATAR_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="فایل خالی است")
    if len(content) > MAX_AUTHOR_AVATAR_BYTES:
        raise HTTPException(status_code=413, detail="حجم تصویر بیش از ۲ مگابایت است")
    profile = _get_or_create_author(db)
    profile.avatar_data = content
    profile.avatar_mime = mime
    profile.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(profile)
    return {"avatar_url": _author_payload(profile)["avatar_url"]}


@router.delete("/admin/author/avatar")
def delete_author_avatar(
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    profile = db.get(BlogAuthorProfile, BLOG_AUTHOR_ID)
    if profile and profile.avatar_data:
        profile.avatar_data = None
        profile.avatar_mime = ""
        profile.updated_at = datetime.utcnow()
        db.commit()
    return {"ok": True}


@router.post("/admin/posts", response_model=BlogPostOut, status_code=201)
def create_post(
    body: BlogPostCreate,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    title = body.title.strip()
    content = body.content
    slug = _post_slug(title, body.slug)
    cover_image_url = _validate_url(body.cover_image_url, "تصویر شاخص")
    canonical_url = _validate_url(body.canonical_url, "نشانی canonical")
    _validate_publishable(
        title,
        content,
        body.status,
        cover_image_url,
        body.cover_image_alt,
    )
    faq = _faq_payload(body.faq)
    _ensure_unique_slug(db, slug)

    post = BlogPost(
        title=title,
        slug=slug,
        excerpt=body.excerpt.strip(),
        content=content,
        status=body.status,
        seo_title=body.seo_title.strip(),
        seo_description=body.seo_description.strip(),
        focus_keyword=body.focus_keyword.strip(),
        cover_image_url=cover_image_url,
        cover_image_alt=body.cover_image_alt.strip(),
        canonical_url=canonical_url,
        is_indexable=body.is_indexable,
        faq=faq,
        published_at=datetime.utcnow() if body.status == "published" else None,
    )
    db.add(post)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="این نشانی قبلاً استفاده شده است") from exc
    db.refresh(post)
    return _post_payload(post)


@router.post("/admin/posts/{post_id}/cover")
async def upload_cover_image(
    post_id: str,
    file: UploadFile = File(...),
    cover_image_alt: str = Form(default=""),
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    post = db.get(BlogPost, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="مطلب پیدا نشد")
    mime = (file.content_type or "").split(";")[0].strip().lower()
    if mime not in COVER_IMAGE_MIMES:
        raise HTTPException(status_code=400, detail="فقط تصویر PNG، JPG، WebP یا GIF مجاز است")
    cover_image_alt = cover_image_alt.strip() or post.cover_image_alt
    if post.status == "published" and not cover_image_alt.strip():
        raise HTTPException(status_code=422, detail="قبل از بارگذاری، متن جایگزین تصویر را وارد کنید")
    content = await file.read(MAX_COVER_IMAGE_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="فایل خالی است")
    if len(content) > MAX_COVER_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="حجم تصویر بیش از ۵ مگابایت است")
    post.cover_image_data = content
    post.cover_image_mime = mime
    post.cover_image_url = ""
    post.cover_image_alt = cover_image_alt[:240]
    post.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(post)
    return {"cover_image_url": _cover_image_url(post)}


@router.delete("/admin/posts/{post_id}/cover")
def delete_cover_image(
    post_id: str,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    post = db.get(BlogPost, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="مطلب پیدا نشد")
    post.cover_image_data = None
    post.cover_image_mime = ""
    post.cover_image_url = ""
    post.updated_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


@router.get("/admin/posts/{post_id}/cover")
def get_admin_cover_image(
    post_id: str,
    db: Session = Depends(get_db),
    _auth: SuperAuthContext = Depends(get_super_auth),
):
    post = db.get(BlogPost, post_id)
    if not post or not post.cover_image_data:
        raise HTTPException(status_code=404, detail="تصویر مطلب یافت نشد")
    return Response(
        content=bytes(post.cover_image_data),
        media_type=post.cover_image_mime or "image/jpeg",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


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
    title = title.strip()
    cover_image_url = data.get("cover_image_url")
    if cover_image_url is None:
        cover_image_url = post.cover_image_url
    else:
        cover_image_url = _validate_url(cover_image_url, "تصویر شاخص")
    cover_image_alt = data.get("cover_image_alt")
    if cover_image_alt is None:
        cover_image_alt = post.cover_image_alt
    cover_image_data = post.cover_image_data
    if "cover_image_url" in data and data["cover_image_url"] is not None:
        if cover_image_url != post.cover_image_url:
            cover_image_data = None
    _validate_publishable(
        title,
        content or "",
        status,
        cover_image_url,
        cover_image_alt,
        bool(cover_image_data),
    )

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

    for field in (
        "seo_title",
        "seo_description",
        "focus_keyword",
        "cover_image_alt",
    ):
        if field in data and data[field] is not None:
            setattr(post, field, data[field].strip())
    if "cover_image_url" in data and data["cover_image_url"] is not None:
        if cover_image_url != post.cover_image_url or not cover_image_url:
            post.cover_image_data = None
            post.cover_image_mime = ""
        post.cover_image_url = cover_image_url
    if "canonical_url" in data and data["canonical_url"] is not None:
        post.canonical_url = _validate_url(data["canonical_url"], "نشانی canonical")
    if "is_indexable" in data and data["is_indexable"] is not None:
        post.is_indexable = data["is_indexable"]
    if "faq" in data and data["faq"] is not None:
        post.faq = _faq_payload(body.faq or [])

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="این نشانی قبلاً استفاده شده است") from exc
    db.refresh(post)
    return _post_payload(post)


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


@router.get("/{slug}", response_model=BlogPostPublicOut)
def get_public_post(slug: str, db: Session = Depends(get_db)):
    post = (
        db.query(BlogPost)
        .filter(BlogPost.slug == slug, BlogPost.status == "published")
        .first()
    )
    if not post:
        raise HTTPException(status_code=404, detail="مطلب پیدا نشد")
    result = _post_payload(post)
    result["author"] = _author_payload(db.get(BlogAuthorProfile, BLOG_AUTHOR_ID))
    return result


@router.get("/image/{slug}")
def get_public_cover_image(slug: str, db: Session = Depends(get_db)):
    post = (
        db.query(BlogPost)
        .filter(BlogPost.slug == slug, BlogPost.status == "published")
        .first()
    )
    if not post or not post.cover_image_data:
        raise HTTPException(status_code=404, detail="تصویر مطلب یافت نشد")
    return Response(
        content=bytes(post.cover_image_data),
        media_type=post.cover_image_mime or "image/jpeg",
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )
