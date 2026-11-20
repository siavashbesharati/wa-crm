"""Business support ticketing API."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.deps import AuthContext, get_auth, require_roles
from app.models import MemberRole, SupportMessage, SupportTicket, User
from app.services.support_files import (
    MAX_ATTACHMENT_BYTES,
    clean_filename,
    download_media_type,
    remove_attachment,
    resolve_attachment,
    save_attachment,
)

router = APIRouter(prefix="/support", tags=["support"])

CATEGORIES = {"general", "billing", "technical", "ai"}
STATUSES = {"open", "in_progress", "resolved", "closed"}
PRIORITIES = {"low", "normal", "high"}


class TicketCreateIn(BaseModel):
    subject: str = Field(min_length=3, max_length=240)
    body: str = Field(min_length=5)
    category: str = "general"
    priority: str = "normal"


class TicketMessageIn(BaseModel):
    body: str = Field(min_length=1)


def _user_name(db: Session, user_id: str | None) -> str:
    if not user_id:
        return "—"
    u = db.get(User, user_id)
    if not u:
        return "—"
    return u.display_name or u.phone or "—"


def _attachment_out(m: SupportMessage, ticket_id: str) -> dict | None:
    if not m.attachment_path:
        return None
    return {
        "name": m.attachment_name or "attachment",
        "mime": m.attachment_mime or "application/octet-stream",
        "size": int(m.attachment_size or 0),
        "url": f"/support/tickets/{ticket_id}/messages/{m.id}/attachment",
    }


def _ticket_out(db: Session, t: SupportTicket, *, with_messages: bool = False) -> dict:
    out = {
        "id": t.id,
        "org_id": t.org_id,
        "subject": t.subject,
        "category": t.category,
        "status": t.status,
        "priority": t.priority,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        "user_name": _user_name(db, t.user_id),
        "message_count": len(t.messages or []),
    }
    if with_messages:
        out["messages"] = [
            {
                "id": m.id,
                "sender_side": m.sender_side,
                "body": m.body,
                "user_name": _user_name(db, m.user_id),
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "attachment": _attachment_out(m, t.id),
            }
            for m in (t.messages or [])
        ]
    return out


@router.get("/tickets")
def list_tickets(auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    rows = (
        db.query(SupportTicket)
        .options(joinedload(SupportTicket.messages))
        .filter(SupportTicket.org_id == auth.org.id)
        .order_by(SupportTicket.updated_at.desc())
        .all()
    )
    return {"tickets": [_ticket_out(db, t) for t in rows]}


@router.post("/tickets")
def create_ticket(
    body: TicketCreateIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    cat = (body.category or "general").strip().lower()
    if cat not in CATEGORIES:
        cat = "general"
    pri = (body.priority or "normal").strip().lower()
    if pri not in PRIORITIES:
        pri = "normal"

    ticket = SupportTicket(
        org_id=auth.org.id,
        user_id=auth.user.id,
        subject=body.subject.strip(),
        category=cat,
        priority=pri,
        status="open",
    )
    db.add(ticket)
    db.flush()
    message = SupportMessage(
        ticket_id=ticket.id,
        user_id=auth.user.id,
        sender_side="business",
        body=body.body.strip(),
    )
    db.add(message)
    ticket.updated_at = datetime.utcnow()
    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    message_id = message.id
    ticket = (
        db.query(SupportTicket)
        .options(joinedload(SupportTicket.messages))
        .filter(SupportTicket.id == ticket.id)
        .first()
    )
    return {"ok": True, "ticket": _ticket_out(db, ticket, with_messages=True), "message_id": message_id}


@router.get("/tickets/{ticket_id}")
def get_ticket(
    ticket_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    ticket = (
        db.query(SupportTicket)
        .options(joinedload(SupportTicket.messages))
        .filter(SupportTicket.id == ticket_id, SupportTicket.org_id == auth.org.id)
        .first()
    )
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد")
    return _ticket_out(db, ticket, with_messages=True)


@router.post("/tickets/{ticket_id}/messages")
def reply_ticket(
    ticket_id: str,
    body: TicketMessageIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    ticket = (
        db.query(SupportTicket)
        .filter(SupportTicket.id == ticket_id, SupportTicket.org_id == auth.org.id)
        .first()
    )
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد")
    if ticket.status == "closed":
        raise HTTPException(status_code=400, detail="تیکت بسته شده است")

    message = SupportMessage(
        ticket_id=ticket.id,
        user_id=auth.user.id,
        sender_side="business",
        body=body.body.strip(),
    )
    db.add(message)
    if ticket.status in ("resolved",):
        ticket.status = "open"
    ticket.updated_at = datetime.utcnow()
    db.add(ticket)
    db.commit()
    message_id = message.id
    ticket = (
        db.query(SupportTicket)
        .options(joinedload(SupportTicket.messages))
        .filter(SupportTicket.id == ticket.id)
        .first()
    )
    return {"ok": True, "ticket": _ticket_out(db, ticket, with_messages=True), "message_id": message_id}


@router.post("/tickets/{ticket_id}/messages/{message_id}/attachment")
async def upload_attachment(
    ticket_id: str,
    message_id: str,
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    ticket = (
        db.query(SupportTicket)
        .filter(SupportTicket.id == ticket_id, SupportTicket.org_id == auth.org.id)
        .first()
    )
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد")
    message = db.get(SupportMessage, message_id)
    if not message or message.ticket_id != ticket.id:
        raise HTTPException(status_code=404, detail="پیام یافت نشد")
    if message.sender_side != "business":
        raise HTTPException(status_code=403, detail="فقط پیام‌های کسب‌وکار پیوست می‌پذیرند")
    if message.user_id and message.user_id != auth.user.id:
        raise HTTPException(status_code=403, detail="دسترسی ندارید")

    try:
        content = await file.read(MAX_ATTACHMENT_BYTES + 1)
    except OSError:
        raise HTTPException(status_code=400, detail="خواندن فایل ناموفق بود")
    finally:
        await file.close()
    if not content:
        raise HTTPException(status_code=400, detail="فایل خالی است")
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(status_code=413, detail="حجم فایل بیش از ۸ مگابایت است")

    display_name = clean_filename(file.filename)
    try:
        relative_path = save_attachment(
            org_id=ticket.org_id,
            ticket_id=ticket.id,
            filename=display_name,
            content=content,
        )
    except OSError:
        raise HTTPException(status_code=500, detail="ذخیره فایل ناموفق بود")

    previous_path = message.attachment_path
    message.attachment_name = display_name
    message.attachment_mime = (file.content_type or "application/octet-stream")[:120]
    message.attachment_size = len(content)
    message.attachment_path = relative_path
    ticket.updated_at = datetime.utcnow()
    db.add(message)
    db.add(ticket)
    try:
        db.commit()
    except Exception:
        db.rollback()
        remove_attachment(relative_path)
        raise HTTPException(status_code=500, detail="ثبت پیوست ناموفق بود")
    if previous_path:
        remove_attachment(previous_path)
    db.refresh(message)
    return {"ok": True, "attachment": _attachment_out(message, ticket.id)}


@router.get("/tickets/{ticket_id}/messages/{message_id}/attachment")
def download_attachment(
    ticket_id: str,
    message_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    ticket = (
        db.query(SupportTicket)
        .filter(SupportTicket.id == ticket_id, SupportTicket.org_id == auth.org.id)
        .first()
    )
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد")
    message = db.get(SupportMessage, message_id)
    if not message or message.ticket_id != ticket.id:
        raise HTTPException(status_code=404, detail="پیام یافت نشد")
    path = resolve_attachment(message.attachment_path)
    if not path:
        raise HTTPException(status_code=404, detail="پیوست یافت نشد")
    return FileResponse(
        path,
        media_type=download_media_type(message.attachment_mime),
        filename=message.attachment_name or path.name,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=300",
        },
    )
