from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any, Callable

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AuthContext, get_auth, require_roles
from app.models import (
    AiEvent,
    CampaignSend,
    ChannelAccount,
    ChannelType,
    CrmIndexChunk,
    Lead,
    LeadAccountLink,
    MemberRole,
    Message,
    OutboundJob,
    Task,
)
from app.schemas import ContactTaskIn, LeadBoardReorderIn, LeadIn, LeadOut, LeadPatchIn, TaskOut
from app.services.phone import normalize_phone_for_storage

router = APIRouter(prefix="/leads", tags=["leads"])

STAGES = ["جدید", "پیگیری", "پیشنهاد", "خرید", "بسته"]
_PHONE_RE = re.compile(r"^\+?\d{8,15}$")
LEAD_AVATAR_MIMES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
MAX_LEAD_AVATAR_BYTES = 2 * 1024 * 1024


def _lead_avatar_url(lead: Lead) -> str:
    if not getattr(lead, "avatar_data", None):
        return ""
    version = (
        int(lead.avatar_updated_at.timestamp()) if lead.avatar_updated_at else 0
    )
    return f"/leads/{lead.id}/avatar?v={version}"


def _sanitize_phone(value: str | None, *, chat_type: str = "pv") -> str:
    """Keep only real phone digits — never WhatsApp @lid / chat JIDs."""
    if (chat_type or "").strip().lower() == "group":
        return ""
    t = re.sub(r"[\s\-()]", "", str(value or "").strip())
    if not t:
        return ""
    low = t.lower()
    # Contact id / chat jid must not live in phone
    if (
        "@lid" in low
        or "@c.us" in low
        or "@s.whatsapp.net" in low
        or "@g.us" in low
        or low.endswith("@lid")
    ):
        return ""
    if _PHONE_RE.match(t):
        return normalize_phone_for_storage(t) or t
    # Allow opaque Divar ids; reject WA display names (letters / Persian, no digit-only)
    if re.search(r"[\u0600-\u06FF]", t) or (re.search(r"[A-Za-z]", t) and not re.search(r"\d", t)):
        return ""
    if not any(ch.isdigit() for ch in t) and len(t) < 20:
        return ""
    # Reject anything that still looks like a jid local-part dump
    if "@" in t:
        return ""
    return normalize_phone_for_storage(t) or t


def _heal_lead_phone_vs_contact_id(lead: Lead) -> bool:
    """If phone holds a @lid/jid, move it to wa_lid and clear phone. Returns True if changed."""
    changed = False
    phone = (lead.phone or "").strip()
    low = phone.lower()
    if phone and (
        "@lid" in low
        or "@c.us" in low
        or "@s.whatsapp.net" in low
        or low.endswith("@lid")
    ):
        from app.services.lead_identity import is_lid_jid, normalize_lid

        if is_lid_jid(phone) or phone.endswith("@lid") or "@lid" in low:
            lid = normalize_lid(phone) or phone
            if lid and not (getattr(lead, "wa_lid", None) or "").strip():
                lead.wa_lid = lid
            if not (lead.external_chat_id or "").strip():
                lead.external_chat_id = lid
        lead.phone = ""
        changed = True
    return changed


def _lead_channel_links(db: Session, org_id: str, lead_id: str) -> list[dict]:
    rows = (
        db.query(LeadAccountLink, ChannelAccount)
        .join(ChannelAccount, ChannelAccount.id == LeadAccountLink.account_id)
        .filter(LeadAccountLink.org_id == org_id, LeadAccountLink.lead_id == lead_id)
        .all()
    )
    out: list[dict] = []
    for link, acc in rows:
        ch = acc.channel.value if isinstance(acc.channel, ChannelType) else str(acc.channel or "")
        out.append(
            {
                "account_id": link.account_id,
                "channel": (ch or "").strip().lower(),
                "external_chat_id": link.external_chat_id,
                "account_label": (acc.label or "").strip(),
            }
        )
    return out


def _to_out(lead: Lead, db: Session | None = None, org_id: str | None = None) -> LeadOut:
    _heal_lead_phone_vs_contact_id(lead)
    from app.services.bale_identity import heal_bale_lead
    from app.services.lead_identity import heal_lead_row_external_id, sync_lead_contact_channels

    heal_bale_lead(lead)
    if db is not None and org_id:
        sync_lead_contact_channels(db, org_id, lead)
        heal_lead_row_external_id(lead)
    meta = dict(getattr(lead, "ai_meta", None) or {})
    contact_channels = list(meta.get("contact_channels") or [])
    if not contact_channels and lead.source_channel:
        contact_channels = [str(lead.source_channel).strip().lower()]
    links = _lead_channel_links(db, org_id, lead.id) if db is not None and org_id else []
    return LeadOut(
        id=lead.id,
        name=lead.name,
        phone=lead.phone or "",
        first_name=getattr(lead, "first_name", "") or "",
        last_name=getattr(lead, "last_name", "") or "",
        email=getattr(lead, "email", "") or "",
        birthdate=getattr(lead, "birthdate", None),
        avatar_url=_lead_avatar_url(lead),
        city=getattr(lead, "city", "") or "",
        address=getattr(lead, "address", "") or "",
        group_id=lead.group_id or "",
        external_chat_id=lead.external_chat_id,
        wa_lid=getattr(lead, "wa_lid", None) or "",
        post_token=lead.post_token or "",
        source_channel=lead.source_channel or "",
        contact_channels=contact_channels,
        channel_links=links,
        chat_type=lead.chat_type,
        stage=lead.stage,
        board_order=int(getattr(lead, "board_order", 0) or 0),
        tags=lead.tags or [],
        notes=lead.notes or "",
        lead_score=float(getattr(lead, "lead_score", 0) or 0),
        ai_meta=dict(getattr(lead, "ai_meta", None) or {}),
        assignee_id=lead.assignee_id,
        bot_paused=lead.bot_paused,
        last_message_at=lead.last_message_at,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
    )


def _delete_lead_related(db: Session, *, org_id: str, lead_id: str) -> None:
    """Clear every dependency before the lead row goes away.

    Non-nullable FKs (messages / account links / campaign sends) have to be
    deleted. Nullable FKs (tasks / outbound queue / AI events) are detached so
    the surrounding records survive. Derived semantic-index rows are stale once
    the lead is gone, so they are dropped.
    """
    db.query(CampaignSend).filter(
        CampaignSend.org_id == org_id, CampaignSend.lead_id == lead_id
    ).delete(synchronize_session=False)
    db.query(Message).filter(Message.org_id == org_id, Message.lead_id == lead_id).delete(
        synchronize_session=False
    )
    db.query(LeadAccountLink).filter(
        LeadAccountLink.org_id == org_id, LeadAccountLink.lead_id == lead_id
    ).delete(synchronize_session=False)
    db.query(OutboundJob).filter(
        OutboundJob.org_id == org_id, OutboundJob.lead_id == lead_id
    ).update({OutboundJob.lead_id: None}, synchronize_session=False)
    db.query(AiEvent).filter(AiEvent.org_id == org_id, AiEvent.lead_id == lead_id).update(
        {AiEvent.lead_id: None}, synchronize_session=False
    )
    db.query(Task).filter(Task.org_id == org_id, Task.lead_id == lead_id).update(
        {Task.lead_id: None}, synchronize_session=False
    )
    db.query(CrmIndexChunk).filter(
        CrmIndexChunk.org_id == org_id,
        or_(
            CrmIndexChunk.lead_id == lead_id,
            (CrmIndexChunk.entity_type == "lead")
            & (CrmIndexChunk.entity_id == lead_id),
        ),
    ).delete(synchronize_session=False)


def _wipe_org_leads(db: Session, *, org_id: str) -> int:
    """Bulk-delete every lead in the org and clear rows that point at them."""
    db.query(CampaignSend).filter(CampaignSend.org_id == org_id).delete(synchronize_session=False)
    db.query(Message).filter(Message.org_id == org_id).delete(synchronize_session=False)
    db.query(LeadAccountLink).filter(LeadAccountLink.org_id == org_id).delete(
        synchronize_session=False
    )
    db.query(OutboundJob).filter(
        OutboundJob.org_id == org_id, OutboundJob.lead_id.isnot(None)
    ).update({OutboundJob.lead_id: None}, synchronize_session=False)
    db.query(AiEvent).filter(
        AiEvent.org_id == org_id, AiEvent.lead_id.isnot(None)
    ).update({AiEvent.lead_id: None}, synchronize_session=False)
    db.query(Task).filter(Task.org_id == org_id, Task.lead_id.isnot(None)).update(
        {Task.lead_id: None}, synchronize_session=False
    )
    db.query(CrmIndexChunk).filter(
        CrmIndexChunk.org_id == org_id,
        or_(
            CrmIndexChunk.lead_id.isnot(None),
            CrmIndexChunk.entity_type == "lead",
        ),
    ).delete(synchronize_session=False)
    return db.query(Lead).filter(Lead.org_id == org_id).delete(synchronize_session=False)


def _run_transaction(db: Session, action: Callable[[], Any], *, attempts: int = 3) -> Any:
    """Run ``action`` and commit, retrying the whole transaction on a transient
    SQLite write lock. Integrity errors are not retried — they are real
    dependency problems the caller should surface."""
    for attempt in range(attempts):
        try:
            result = action()
            db.commit()
            return result
        except OperationalError:
            db.rollback()
            if attempt == attempts - 1:
                raise
            time.sleep(0.2 * (attempt + 1))
    raise RuntimeError("unreachable")


@router.get("/stages")
def stages():
    return {"stages": STAGES}


@router.get("", response_model=list[LeadOut])
def list_leads(
    stage: str | None = None,
    q: str | None = None,
    assignee_id: str | None = None,
    chat_type: str | None = None,
    source_channel: str | None = None,
    unassigned: bool | None = None,
    limit: int = Query(default=500, ge=1, le=500),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    query = db.query(Lead).filter(Lead.org_id == auth.org.id)
    if stage:
        query = query.filter(Lead.stage == stage)
    if unassigned:
        query = query.filter(Lead.assignee_id.is_(None))
    elif assignee_id:
        query = query.filter(Lead.assignee_id == assignee_id)
    if chat_type:
        ct = chat_type.strip().lower()
        if ct == "group":
            query = query.filter(Lead.chat_type == "group")
        elif ct in ("pv", "contact"):
            query = query.filter(Lead.chat_type != "group")
    if source_channel:
        sc = source_channel.strip().lower()
        if sc == "__none__":
            query = query.filter((Lead.source_channel.is_(None)) | (Lead.source_channel == ""))
        else:
            query = query.filter(Lead.source_channel == sc)
    if q:
        like = f"%{q}%"
        query = query.filter(
            (Lead.name.ilike(like))
            | (Lead.phone.ilike(like))
            | (Lead.first_name.ilike(like))
            | (Lead.last_name.ilike(like))
            | (Lead.email.ilike(like))
            | (Lead.city.ilike(like))
            | (Lead.notes.ilike(like))
            | (Lead.external_chat_id.ilike(like))
            | (Lead.wa_lid.ilike(like))
        )
    rows = query.limit(limit).all()
    stage_rank = {s: i for i, s in enumerate(STAGES)}

    def sort_key(lead: Lead) -> tuple:
        return (
            stage_rank.get(lead.stage, len(STAGES)),
            int(getattr(lead, "board_order", 0) or 0),
            -(lead.updated_at.timestamp() if lead.updated_at else 0),
        )

    rows.sort(key=sort_key)
    healed = False
    for r in rows:
        from app.services.bale_identity import heal_bale_lead

        if _heal_lead_phone_vs_contact_id(r) or heal_bale_lead(r):
            db.add(r)
            healed = True
    if healed:
        db.commit()
    return [_to_out(r, db, auth.org.id) for r in rows]


@router.post("/merge-wa-duplicates")
def merge_wa_duplicates(
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """One-shot: merge WhatsApp LID/PN duplicate PV leads in this org."""
    from app.services.lead_identity import merge_org_wa_duplicates

    merged = merge_org_wa_duplicates(db, auth.org.id)
    db.commit()
    return {"ok": True, "merged": merged}


@router.post("", response_model=LeadOut)
def create_lead(body: LeadIn, auth: AuthContext = Depends(get_auth), db: Session = Depends(get_db)):
    first_name = (body.first_name or "").strip()[:80]
    last_name = (body.last_name or "").strip()[:80]
    name = body.name.strip()[:200] or f"{first_name} {last_name}".strip()[:200]
    external_chat_id = (body.external_chat_id or "").strip() or None
    chat_type = (body.chat_type or "pv").strip().lower() or "pv"
    if chat_type not in ("group", "bot"):
        # Bale bots (username ends with 'bot') keep their type; everything else is pv
        chat_type = "pv"
    phone = _sanitize_phone(body.phone, chat_type=chat_type)
    from app.services.lead_identity import normalize_lid

    wa_lid = normalize_lid(body.wa_lid or "") or (body.wa_lid or "").strip()
    if not wa_lid and external_chat_id and "@lid" in (external_chat_id or "").lower():
        wa_lid = normalize_lid(external_chat_id) or external_chat_id
    lead = None
    if external_chat_id:
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == auth.org.id, Lead.external_chat_id == external_chat_id)
            .first()
        )
    if not lead and wa_lid:
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == auth.org.id, Lead.wa_lid == wa_lid)
            .first()
        )
    if not lead and phone:
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == auth.org.id, Lead.phone == phone)
            .first()
        )
    if not lead and body.group_id:
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == auth.org.id, Lead.group_id == body.group_id)
            .first()
        )
    if not lead and name:
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == auth.org.id, Lead.name == name)
            .first()
        )

    if lead:
        lead.name = name or lead.name
        if first_name:
            lead.first_name = first_name
        if last_name:
            lead.last_name = last_name
        for attr, limit in (
            ("email", 200),
            ("city", 80),
        ):
            value = str(getattr(body, attr, "") or "").strip()
            if value:
                setattr(lead, attr, value[:limit])
        address = str(body.address or "").strip()
        if address:
            lead.address = address[:1000]
        if body.birthdate is not None:
            lead.birthdate = body.birthdate
        if phone:
            lead.phone = phone
        elif chat_type == "group":
            lead.phone = ""
        if body.group_id:
            lead.group_id = body.group_id
        if external_chat_id:
            lead.external_chat_id = external_chat_id
        if wa_lid:
            lead.wa_lid = wa_lid
        if body.post_token:
            lead.post_token = body.post_token
        if body.source_channel and (
            body.source_channel != "manual" or not lead.source_channel
        ):
            lead.source_channel = body.source_channel
        lead.chat_type = chat_type or lead.chat_type
        if body.stage:
            lead.stage = body.stage
        if body.tags is not None:
            lead.tags = body.tags
        if body.notes:
            lead.notes = body.notes
        if body.assignee_id is not None:
            lead.assignee_id = body.assignee_id
        if body.bot_paused is not None:
            lead.bot_paused = body.bot_paused
        lead.last_message_at = datetime.utcnow()
        lead.updated_at = datetime.utcnow()
        db.add(lead)
    else:
        lead = Lead(
            org_id=auth.org.id,
            name=name,
            phone=phone,
            first_name=first_name,
            last_name=last_name,
            email=(body.email or "").strip()[:200],
            birthdate=body.birthdate,
            city=(body.city or "").strip()[:80],
            address=(body.address or "").strip()[:1000],
            group_id=body.group_id,
            external_chat_id=external_chat_id,
            wa_lid=wa_lid or "",
            post_token=body.post_token or "",
            source_channel=body.source_channel or "",
            chat_type=chat_type,
            stage=body.stage or STAGES[0],
            tags=body.tags,
            notes=body.notes,
            assignee_id=body.assignee_id,
            bot_paused=bool(body.bot_paused) if body.bot_paused is not None else False,
            last_message_at=datetime.utcnow(),
        )
        db.add(lead)
        db.flush()

    if body.account_id:
        chat_name = body.chat_name or body.name
        exists = None
        if external_chat_id:
            exists = (
                db.query(LeadAccountLink)
                .filter(
                    LeadAccountLink.org_id == auth.org.id,
                    LeadAccountLink.account_id == body.account_id,
                    LeadAccountLink.external_chat_id == external_chat_id,
                )
                .first()
            )
        if not exists:
            exists = (
                db.query(LeadAccountLink)
                .filter(
                    LeadAccountLink.org_id == auth.org.id,
                    LeadAccountLink.account_id == body.account_id,
                    LeadAccountLink.chat_name == chat_name,
                )
                .first()
            )
        if not exists:
            safe_ext = external_chat_id
            safe_name = chat_name or ""
            if safe_ext:
                clash = (
                    db.query(LeadAccountLink)
                    .filter(
                        LeadAccountLink.org_id == auth.org.id,
                        LeadAccountLink.account_id == body.account_id,
                        LeadAccountLink.external_chat_id == safe_ext,
                    )
                    .first()
                )
                if clash:
                    clash.lead_id = lead.id
                    if safe_name and not clash.chat_name:
                        clash.chat_name = safe_name
                    db.add(clash)
                    safe_ext = None
                    exists = clash
            if not exists:
                name_clash = (
                    db.query(LeadAccountLink)
                    .filter(
                        LeadAccountLink.org_id == auth.org.id,
                        LeadAccountLink.account_id == body.account_id,
                        LeadAccountLink.chat_name == safe_name,
                    )
                    .first()
                    if safe_name
                    else None
                )
                if name_clash:
                    name_clash.lead_id = lead.id
                    if safe_ext and not name_clash.external_chat_id:
                        name_clash.external_chat_id = safe_ext
                    db.add(name_clash)
                else:
                    db.add(
                        LeadAccountLink(
                            org_id=auth.org.id,
                            lead_id=lead.id,
                            account_id=body.account_id,
                            chat_name=safe_name,
                            external_chat_id=safe_ext,
                        )
                    )
    db.commit()
    db.refresh(lead)
    try:
        from app.services.crm_index import enqueue_lead_refresh

        enqueue_lead_refresh(auth.org.id, lead.id)
    except Exception:  # noqa: BLE001
        pass
    return _to_out(lead, db, auth.org.id)


@router.patch("/{lead_id}", response_model=LeadOut)
def patch_lead(
    lead_id: str,
    body: LeadPatchIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == auth.org.id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="لید یافت نشد")
    data = body.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is not None:
        data["name"] = str(data["name"]).strip() or lead.name
    # Standard profile fields — trim, and keep the display name in sync.
    for key, limit in (
        ("first_name", 80),
        ("last_name", 80),
        ("email", 200),
        ("city", 80),
    ):
        if key in data and data[key] is not None:
            data[key] = str(data[key]).strip()[:limit]
    if "address" in data and data["address"] is not None:
        data["address"] = str(data["address"]).strip()[:1000]
    if ("first_name" in data or "last_name" in data) and "name" not in data:
        combo = " ".join(
            str(data.get(key, getattr(lead, key)) or "").strip()
            for key in ("first_name", "last_name")
        ).strip()
        if combo:
            data["name"] = combo[:200]
    if "chat_type" in data and data["chat_type"] is not None:
        ct = str(data["chat_type"]).strip().lower() or "pv"
        data["chat_type"] = ct if ct in ("group", "bot") else "pv"
    if "phone" in data and data["phone"] is not None:
        ct = data.get("chat_type") or lead.chat_type or "pv"
        data["phone"] = _sanitize_phone(str(data["phone"]).strip(), chat_type=str(ct))
    if "wa_lid" in data and data["wa_lid"] is not None:
        from app.services.lead_identity import normalize_lid

        raw_lid = str(data["wa_lid"] or "").strip()
        data["wa_lid"] = normalize_lid(raw_lid) or raw_lid
    if "external_chat_id" in data:
        ext = data["external_chat_id"]
        if ext is not None:
            data["external_chat_id"] = str(ext).strip() or None
    if "notes" in data and data["notes"] is not None:
        data["notes"] = str(data["notes"])
    for key, value in data.items():
        setattr(lead, key, value)
    _heal_lead_phone_vs_contact_id(lead)
    lead.updated_at = datetime.utcnow()
    db.add(lead)
    db.commit()
    db.refresh(lead)
    try:
        from app.services.crm_index import enqueue_lead_refresh

        enqueue_lead_refresh(auth.org.id, lead.id)
    except Exception:  # noqa: BLE001
        pass
    return _to_out(lead, db, auth.org.id)


@router.post("/board-order")
def update_board_order(
    body: LeadBoardReorderIn,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    if not body.updates:
        return {"ok": True}
    ids = [u.id for u in body.updates]
    rows = db.query(Lead).filter(Lead.org_id == auth.org.id, Lead.id.in_(ids)).all()
    by_id = {r.id: r for r in rows}
    now = datetime.utcnow()
    for item in body.updates:
        lead = by_id.get(item.id)
        if not lead:
            continue
        if item.stage in STAGES:
            lead.stage = item.stage
        lead.board_order = int(item.board_order)
        lead.updated_at = now
        db.add(lead)
    db.commit()
    return {"ok": True, "updated": len(body.updates)}


@router.delete("/clear-all")
def clear_all_leads(
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin)),
    db: Session = Depends(get_db),
):
    """Delete every lead in the org (detach related records)."""
    try:
        deleted = _run_transaction(
            db, lambda: _wipe_org_leads(db, org_id=auth.org.id)
        )
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="پاک‌سازی مخاطبین به خاطر قفل دیتابیس یا وابستگی‌ها ناموفق بود. چند ثانیه بعد دوباره تلاش کنید.",
        ) from exc
    return {"ok": True, "deleted": deleted}


@router.delete("/{lead_id}")
def delete_lead(
    lead_id: str,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == auth.org.id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="لید یافت نشد")

    def purge() -> None:
        # Re-query inside the transaction so a retry starts from a clean state.
        row = (
            db.query(Lead)
            .filter(Lead.id == lead_id, Lead.org_id == auth.org.id)
            .first()
        )
        if row is None:
            return
        _delete_lead_related(db, org_id=auth.org.id, lead_id=row.id)
        db.delete(row)

    try:
        _run_transaction(db, purge)
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="حذف این مخاطب ممکن نشد. چند ثانیه بعد دوباره تلاش کنید.",
        ) from exc
    return {"ok": True, "id": lead_id}


@router.get("/{lead_id}", response_model=LeadOut)
def get_lead(
    lead_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Single contact — used by lazy contact pickers to resolve a stored id."""
    lead = (
        db.query(Lead)
        .filter(Lead.id == lead_id, Lead.org_id == auth.org.id)
        .first()
    )
    if not lead:
        raise HTTPException(status_code=404, detail="مخاطب یافت نشد")
    return _to_out(lead, db, auth.org.id)


@router.get("/{lead_id}/avatar")
def get_lead_avatar(lead_id: str, db: Session = Depends(get_db)):
    """Public like user avatars — safe to use directly in ``<img>`` tags."""
    lead = db.get(Lead, lead_id)
    if not lead or not lead.avatar_data:
        raise HTTPException(status_code=404, detail="تصویر یافت نشد")
    return Response(
        content=bytes(lead.avatar_data),
        media_type=lead.avatar_mime or "image/png",
        headers={
            "Cache-Control": "public, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{lead_id}/avatar", response_model=LeadOut)
async def upload_lead_avatar(
    lead_id: str,
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == auth.org.id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="لید یافت نشد")
    mime = (file.content_type or "").split(";")[0].strip().lower()
    if mime not in LEAD_AVATAR_MIMES:
        raise HTTPException(status_code=400, detail="فقط تصویر PNG، JPG، WebP یا GIF مجاز است")
    content = await file.read(MAX_LEAD_AVATAR_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="فایل خالی است")
    if len(content) > MAX_LEAD_AVATAR_BYTES:
        raise HTTPException(status_code=413, detail="حجم تصویر بیش از ۲ مگابایت است")
    lead.avatar_data = content
    lead.avatar_mime = mime
    lead.avatar_updated_at = datetime.utcnow()
    lead.updated_at = datetime.utcnow()
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return _to_out(lead, db, auth.org.id)


@router.delete("/{lead_id}/avatar", response_model=LeadOut)
def delete_lead_avatar(
    lead_id: str,
    auth: AuthContext = Depends(require_roles(MemberRole.owner, MemberRole.admin, MemberRole.agent)),
    db: Session = Depends(get_db),
):
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == auth.org.id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="لید یافت نشد")
    lead.avatar_data = None
    lead.avatar_mime = ""
    lead.avatar_updated_at = None
    lead.updated_at = datetime.utcnow()
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return _to_out(lead, db, auth.org.id)


@router.post("/{lead_id}/assign", response_model=LeadOut)
def assign_lead(
    lead_id: str,
    assignee_id: str | None = Query(default=None),
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    if auth.role == MemberRole.viewer:
        raise HTTPException(status_code=403, detail="دسترسی کافی نیست")
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.org_id == auth.org.id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="لید یافت نشد")
    lead.assignee_id = assignee_id
    lead.updated_at = datetime.utcnow()
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return _to_out(lead, db, auth.org.id)


@router.get("/{lead_id}/tasks", response_model=list[TaskOut])
def list_contact_tasks(
    lead_id: str,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    from app.services.contact_tasks import get_org_lead, task_to_out

    lead = get_org_lead(db, auth.org.id, lead_id)
    rows = (
        db.query(Task)
        .filter(Task.org_id == auth.org.id, Task.lead_id == lead_id)
        .all()
    )
    rows.sort(key=lambda t: (int(getattr(t, "board_order", 0) or 0), t.created_at or datetime.min))
    return [
        task_to_out(r, lead_name=lead.name, lead_tags=list(lead.tags or []))
        for r in rows
    ]


@router.post("/{lead_id}/tasks", response_model=TaskOut)
def create_contact_task(
    lead_id: str,
    body: ContactTaskIn,
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """Create a follow-up task for this contact. UI and AI agent both use this."""
    if auth.role == MemberRole.viewer:
        raise HTTPException(status_code=403, detail="دسترسی کافی نیست")
    from app.services.contact_tasks import create_task_for_contact, get_org_lead, task_to_out

    task = create_task_for_contact(
        db,
        org_id=auth.org.id,
        lead_id=lead_id,
        title=body.title,
        message=body.message,
        assignee_id=body.assignee_id,
        created_by_id=auth.user.id,
        due_at=body.due_at,
        status=body.status,
        source=body.source or "manual",
        source_message_id=body.source_message_id,
        conversation_excerpt=body.conversation_excerpt,
    )
    lead = get_org_lead(db, auth.org.id, lead_id)
    return task_to_out(task, lead_name=lead.name, lead_tags=list(lead.tags or []))
