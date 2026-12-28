"""Internal API for the Baileys WhatsApp sidecar (service-key auth)."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import (
    ChannelAccount,
    ChannelType,
    ConnectorRole,
    ConnectorSession,
    Lead,
    LeadAccountLink,
    Message,
    OutboundJob,
    OutboundStatus,
    WaAuthState,
    WaLabel,
)
from app.schemas import (
    MessageIngestIn,
    MessageIngestOut,
    WaAuthStateIn,
    WaAuthStateOut,
    WaChatAssignmentIn,
    WaContactUsernameIn,
    WaLabelAssociationIn,
    WaLabelsIn,
    WaPairStateIn,
)
from app.services.reply_trace import job_trace_id, trace_event
from app.services.wa_crypto import decrypt_text, encrypt_text
from app.services.phone import ascii_digits, normalize_phone_for_storage, to_cc_digits
from app.services.wa_assignment import apply_wa_assignment, match_org_member

router = APIRouter(prefix="/internal/wa", tags=["wa-connector-internal"])


def _parse_job_buttons(raw: str) -> list[dict]:
    import json

    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return data if isinstance(data, list) else []


def _parse_job_product(raw: str) -> dict | None:
    import json

    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) and data.get("product_id") else None


def _parse_job_poll(raw: str) -> dict | None:
    import json

    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not (data.get("name") or "").strip():
        return None
    values = [str(v).strip() for v in (data.get("values") or []) if str(v).strip()]
    if len(values) < 2:
        return None
    return {
        "name": str(data["name"]).strip()[:255],
        "values": values[:12],
        "selectable_count": min(12, max(1, int(data.get("selectable_count") or 1))),
    }


def _parse_job_location(raw: str) -> dict | None:
    import json

    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("request"):
        return {"request": True, "lat": 0.0, "lng": 0.0, "name": "", "address": ""}
    try:
        lat = float(data.get("lat") or 0.0)
        lng = float(data.get("lng") or 0.0)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180) or (lat == 0 and lng == 0):
        return None
    return {
        "request": False,
        "lat": lat,
        "lng": lng,
        "name": str(data.get("name") or "")[:200],
        "address": str(data.get("address") or "")[:300],
    }


def require_connector_key(x_connector_key: str | None = Header(default=None, alias="X-Connector-Key")) -> None:
    settings = get_settings()
    expected = (settings.wa_connector_key or "").strip()
    if not expected or not x_connector_key or x_connector_key.strip() != expected:
        raise HTTPException(status_code=401, detail="invalid connector key")


def _baileys_account(db: Session, account_id: str) -> ChannelAccount:
    acc = db.get(ChannelAccount, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="account not found")
    if (acc.connector_type or "baileys") != "baileys":
        raise HTTPException(status_code=400, detail="account is not baileys connector")
    if acc.channel != ChannelType.whatsapp:
        raise HTTPException(status_code=400, detail="account is not whatsapp")
    return acc


@router.get("/sessions")
def list_sessions(
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(ChannelAccount)
        .filter(
            ChannelAccount.channel == ChannelType.whatsapp,
            ChannelAccount.connector_type == "baileys",
            ChannelAccount.hosting != "edge",
        )
        .order_by(ChannelAccount.created_at.asc())
        .all()
    )
    return [
        {
            "id": r.id,
            "org_id": r.org_id,
            "label": r.label,
            "external_id": r.external_id or "",
            "wa_jid": r.wa_jid or "",
            "pairing_state": r.pairing_state or "disconnected",
            "status": r.status or "disconnected",
            "phone": to_cc_digits(r.external_id or "") if (r.pairing_state or "") == "code_pending" else "",
        }
        for r in rows
    ]


@router.get("/sessions/{account_id}/auth", response_model=WaAuthStateOut)
def get_auth(
    account_id: str,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    _baileys_account(db, account_id)
    row = db.query(WaAuthState).filter(WaAuthState.account_id == account_id).first()
    if not row:
        return WaAuthStateOut(account_id=account_id, creds_json="", keys_json="")
    try:
        return WaAuthStateOut(
            account_id=account_id,
            creds_json=decrypt_text(row.creds_enc or "", strict=True),
            keys_json=decrypt_text(row.keys_enc or "", strict=True),
        )
    except ValueError as exc:
        # Do NOT return empty auth — that would make the sidecar overwrite a good session
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.put("/sessions/{account_id}/auth", response_model=WaAuthStateOut)
def put_auth(
    account_id: str,
    body: WaAuthStateIn,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    _baileys_account(db, account_id)
    row = db.query(WaAuthState).filter(WaAuthState.account_id == account_id).first()
    if not row:
        row = WaAuthState(account_id=account_id)
        db.add(row)
    else:
        # The auth blob is one whole value: rewriting identical bytes churns the toast table.
        try:
            unchanged = (
                decrypt_text(row.creds_enc or "", strict=True) == (body.creds_json or "")
                and decrypt_text(row.keys_enc or "", strict=True) == (body.keys_json or "")
            )
        except ValueError:
            unchanged = False
        if unchanged:
            return WaAuthStateOut(
                account_id=account_id,
                creds_json=body.creds_json or "",
                keys_json=body.keys_json or "",
            )
    row.creds_enc = encrypt_text(body.creds_json or "")
    row.keys_enc = encrypt_text(body.keys_json or "")
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    return WaAuthStateOut(
        account_id=account_id,
        creds_json=body.creds_json or "",
        keys_json=body.keys_json or "",
    )


@router.delete("/sessions/{account_id}/auth")
def clear_auth(
    account_id: str,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    _baileys_account(db, account_id)
    row = db.query(WaAuthState).filter(WaAuthState.account_id == account_id).first()
    if row:
        db.delete(row)
        db.commit()
    return {"ok": True}


def _digits_phone(value: str) -> str:
    digits = ascii_digits(value)
    return digits if 8 <= len(digits) <= 15 else ""


def _phone_from_pair_payload(external_id: str, wa_jid: str) -> str:
    """Accept only real WhatsApp phone numbers — never @lid local parts."""
    wa = (wa_jid or "").strip()
    if "@s.whatsapp.net" in wa or wa.endswith("@c.us"):
        local = wa.split("@")[0].split(":")[0]
        phone = _digits_phone(local)
        if phone:
            return phone
    ext = _digits_phone(external_id)
    if not ext:
        return ""
    if wa.endswith("@lid"):
        lid_local = wa.split("@")[0].split(":")[0]
        if ext == lid_local:
            return ""
    return ext


@router.put("/sessions/{account_id}/pair-state")
def put_pair_state(
    account_id: str,
    body: WaPairStateIn,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    acc = _baileys_account(db, account_id)
    if body.pairing_state:
        acc.pairing_state = body.pairing_state
    acc.qr_payload = body.qr_payload or ""
    acc.pair_error = body.pair_error or ""
    if body.wa_jid:
        acc.wa_jid = body.wa_jid
    phone = _phone_from_pair_payload(body.external_id or "", body.wa_jid or "")
    if phone:
        acc.external_id = normalize_phone_for_storage(phone) or phone
    if body.status:
        acc.status = body.status
    elif body.pairing_state == "connected":
        acc.status = "online"
        acc.qr_payload = ""
    elif body.pairing_state in ("disconnected", "qr_pending", "reconnecting", "code_pending"):
        if body.pairing_state in ("disconnected", "reconnecting"):
            acc.status = "offline"
    db.add(acc)
    from app.services.setup_tasks import maybe_complete_setup_tasks_for_account

    maybe_complete_setup_tasks_for_account(db, acc)
    db.commit()
    try:
        from app.services.sse_hub import publish_org_event

        publish_org_event(
            acc.org_id,
            "pair_update",
            {
                "account_id": acc.id,
                "channel": "whatsapp",
                "pairing_state": acc.pairing_state or "",
                "status": acc.status or "",
            },
        )
    except Exception:  # noqa: BLE001
        pass
    return {
        "ok": True,
        "account_id": acc.id,
        "pairing_state": acc.pairing_state,
        "status": acc.status,
        "external_id": acc.external_id,
        "wa_jid": acc.wa_jid,
    }


@router.post("/sessions/{account_id}/heartbeat")
def heartbeat(
    account_id: str,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    acc = _baileys_account(db, account_id)
    device_id = f"baileys-{account_id}"
    session = (
        db.query(ConnectorSession)
        .filter(
            ConnectorSession.org_id == acc.org_id,
            ConnectorSession.account_id == account_id,
            ConnectorSession.device_id == device_id,
        )
        .first()
    )
    if not session:
        session = ConnectorSession(
            org_id=acc.org_id,
            account_id=account_id,
            device_id=device_id,
            role=ConnectorRole.baileys,
            status="online",
            last_seen_at=datetime.utcnow(),
        )
        db.add(session)
    else:
        session.role = ConnectorRole.baileys
        session.status = "online"
        session.last_seen_at = datetime.utcnow()
        db.add(session)
    if (acc.pairing_state or "") == "connected":
        acc.status = "online"
        db.add(acc)
    from app.services.setup_tasks import maybe_complete_setup_tasks_for_account

    maybe_complete_setup_tasks_for_account(db, acc)
    db.commit()
    db.refresh(session)
    return {"ok": True, "session_id": session.id, "device_id": device_id}


@router.post("/sessions/{account_id}/ingest", response_model=MessageIngestOut)
def ingest(
    account_id: str,
    body: MessageIngestIn,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    acc = _baileys_account(db, account_id)
    if body.account_id and body.account_id != account_id:
        raise HTTPException(status_code=400, detail="account_id mismatch")
    body.account_id = account_id
    from app.services.ingest_service import process_message_ingest

    return process_message_ingest(
        db,
        acc.org_id,
        body,
        None,
        allow_baileys_connector=True,
    )


@router.post("/jobs/claim")
def claim_jobs(
    account_id: str = Query(...),
    limit: int = Query(default=5, ge=1, le=20),
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    acc = _baileys_account(db, account_id)
    device_id = f"baileys-{account_id}"
    if (getattr(acc, "hosting", "server") or "server").strip().lower() == "edge":
        # The customer's own laptop connector answers for this account.
        return {"jobs": []}

    # Reclaim stale claimed jobs (>5 min)
    stale_cutoff = datetime.utcnow() - timedelta(minutes=5)
    stale = (
        db.query(OutboundJob)
        .filter(
            OutboundJob.account_id == account_id,
            OutboundJob.status == OutboundStatus.claimed,
            OutboundJob.updated_at < stale_cutoff,
        )
        .all()
    )
    for job in stale:
        job.status = OutboundStatus.queued
        job.claimed_by_session_id = None
        job.updated_at = datetime.utcnow()
        db.add(job)

    session = (
        db.query(ConnectorSession)
        .filter(
            ConnectorSession.org_id == acc.org_id,
            ConnectorSession.account_id == account_id,
            ConnectorSession.device_id == device_id,
        )
        .first()
    )
    if not session:
        session = ConnectorSession(
            org_id=acc.org_id,
            account_id=account_id,
            device_id=device_id,
            role=ConnectorRole.baileys,
            status="online",
            last_seen_at=datetime.utcnow(),
        )
        db.add(session)
        db.flush()
    else:
        session.last_seen_at = datetime.utcnow()
        session.status = "online"
        session.role = ConnectorRole.baileys
        db.add(session)

    jobs = (
        db.query(OutboundJob)
        .filter(
            OutboundJob.org_id == acc.org_id,
            OutboundJob.account_id == account_id,
            OutboundJob.status == OutboundStatus.queued,
        )
        .order_by(OutboundJob.created_at.asc())
        .limit(limit)
        .all()
    )
    out = []
    for job in jobs:
        job.status = OutboundStatus.claimed
        job.claimed_by_session_id = session.id
        job.updated_at = datetime.utcnow()
        db.add(job)
        out.append(
            {
                "id": job.id,
                "account_id": job.account_id,
                "lead_id": job.lead_id,
                "target_name": job.target_name,
                "target_jid": getattr(job, "target_jid", "") or "",
                "body": job.body,
                "media_type": getattr(job, "media_type", "") or "",
                "media_url": getattr(job, "media_url", "") or "",
                "media_name": getattr(job, "media_name", "") or "",
                "buttons": _parse_job_buttons(getattr(job, "buttons_json", "") or ""),
                "product": _parse_job_product(getattr(job, "product_json", "") or ""),
                "poll": _parse_job_poll(getattr(job, "poll_json", "") or ""),
                "location": _parse_job_location(getattr(job, "location_json", "") or ""),
                "scheduled_at": int(getattr(job, "scheduled_at", 0) or 0),
                "sender_type": job.sender_type.value,
                "status": job.status.value,
                "trace_id": job_trace_id(job.id),
            }
        )
    db.commit()
    return {"jobs": out}


@router.post("/jobs/{job_id}/complete")
def complete_job(
    job_id: str,
    ok: bool = True,
    error: str = "",
    external_message_id: str = "",
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    from app.services.outbound_results import apply_job_outcome

    job = db.get(OutboundJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    acc = db.get(ChannelAccount, job.account_id)
    if not acc or (acc.connector_type or "") != "baileys":
        raise HTTPException(status_code=400, detail="not a baileys job")

    ext = (external_message_id or "").strip()
    marked = apply_job_outcome(
        db, job, ok=ok, error=error, external_message_id=ext, external_prefix="wa:"
    )
    # WhatsApp posts scheduled texts itself, later — mark it now so the panel
    # shows the ⏰ chip instead of a sent tick
    if ok and int(getattr(job, "scheduled_at", 0) or 0) and marked.get("message_id"):
        msg = db.get(Message, marked["message_id"])
        if msg is not None and msg.delivery_status in ("", "pending", "sent"):
            msg.delivery_status = "scheduled"
            db.add(msg)
    db.commit()
    trace_event(
        job_trace_id(job_id),
        "job_complete",
        job_id=job_id,
        ok=ok,
        error=error or "",
        target=job.target_name,
        connector="baileys",
        external_message_id=ext,
        message_id=marked["message_id"],
        delivery_status=marked["delivery_status"],
    )
    return {"ok": True}


@router.post("/sessions/{account_id}/message-status")
def message_status(
    account_id: str,
    body: dict,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    """Baileys messages.update → delivery_status ladder."""
    from app.services.delivery_status import merge_delivery_status, normalize_delivery_status
    from app.services.sse_hub import publish_org_event

    acc = _baileys_account(db, account_id)
    ext = str(body.get("external_message_id") or body.get("wa_message_id") or "").strip()
    if not ext:
        return {"ok": False, "reason": "missing_id"}
    if not ext.startswith("wa:"):
        ext = f"wa:{ext}"
    status = normalize_delivery_status(body.get("status"))
    if not status:
        return {"ok": False, "reason": "bad_status"}

    msg = (
        db.query(Message)
        .filter(Message.org_id == acc.org_id, Message.wa_message_id == ext)
        .order_by(Message.created_at.desc())
        .first()
    )
    if not msg:
        # try without wa: prefix variants already normalized
        return {"ok": False, "reason": "message_not_found"}

    prev = getattr(msg, "delivery_status", "") or ""
    nxt = merge_delivery_status(prev, status)
    if nxt != prev:
        msg.delivery_status = nxt
        db.add(msg)
        db.commit()
        try:
            publish_org_event(
                acc.org_id,
                "message_status",
                {
                    "message_id": msg.id,
                    "lead_id": msg.lead_id,
                    "delivery_status": nxt,
                    "wa_message_id": ext,
                },
            )
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "delivery_status": nxt, "message_id": msg.id}


@router.post("/chat-assignment")
def chat_assignment_update(
    body: WaChatAssignmentIn,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    """Baileys chat-assignment.update → mirror onto the lead (ai_meta + assignee)."""
    acc = _baileys_account(db, body.account_id)
    chat = (body.external_chat_id or "").strip()
    if not chat:
        return {"ok": False, "reason": "missing_chat"}
    # Connector sends bare phone digits for PN chats
    link = (
        db.query(LeadAccountLink)
        .filter(
            LeadAccountLink.org_id == acc.org_id,
            LeadAccountLink.account_id == acc.id,
            LeadAccountLink.external_chat_id == chat,
        )
        .first()
    )
    if not link:
        return {"ok": True, "lead_id": None}
    lead = db.get(Lead, link.lead_id)
    if not lead:
        return {"ok": True, "lead_id": None}
    member = match_org_member(db, acc.org_id, body.agent_id) if body.agent_id else None
    apply_wa_assignment(lead, body.agent_id.strip(), (body.agent_name or "").strip(), member)
    db.add(lead)
    db.commit()
    return {"ok": True, "lead_id": lead.id, "assignee_id": lead.assignee_id}


@router.post("/contact-username")
def contact_username_update(
    body: WaContactUsernameIn,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    """Baileys contacts.update username → store on the matching lead's ai_meta."""
    acc = _baileys_account(db, body.account_id)
    jid = (body.jid or "").strip()
    if not jid:
        return {"ok": False, "reason": "missing_jid"}
    uname = (body.username or "").strip().lstrip("@")
    link = (
        db.query(LeadAccountLink)
        .filter(
            LeadAccountLink.org_id == acc.org_id,
            LeadAccountLink.account_id == acc.id,
            LeadAccountLink.external_chat_id == jid,
        )
        .first()
    )
    lead = db.get(Lead, link.lead_id) if link else None
    if not lead:
        # Username updates carry the LID; leads store it as wa_lid
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == acc.org_id, Lead.wa_lid == jid)
            .first()
        )
    if not lead:
        return {"ok": True, "lead_id": None}
    meta = dict(lead.ai_meta or {})
    if uname:
        meta["wa_username"] = uname
    else:
        meta.pop("wa_username", None)
    lead.ai_meta = meta
    db.add(lead)
    db.commit()
    return {"ok": True, "lead_id": lead.id, "username": uname}


@router.post("/labels")
def labels_upsert(
    body: WaLabelsIn,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    """Baileys labels.edit (and first app-state sync) → mirror label definitions."""
    acc = _baileys_account(db, body.account_id)
    seen = 0
    for item in body.labels:
        lid = (item.id or "").strip()
        if not lid:
            continue
        row = (
            db.query(WaLabel)
            .filter(WaLabel.account_id == acc.id, WaLabel.wa_label_id == lid)
            .first()
        )
        if not row:
            row = WaLabel(
                account_id=acc.id,
                org_id=acc.org_id,
                wa_label_id=lid,
            )
        row.name = (item.name or "").strip()[:200]
        row.color = (item.color or "").strip()[:20]
        row.predefined_id = (item.predefined_id or "").strip()[:64]
        row.deleted = bool(item.deleted)
        db.add(row)
        seen += 1
    db.commit()
    return {"ok": True, "count": seen}


@router.post("/label-association")
def label_association(
    body: WaLabelAssociationIn,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    """Baileys labels.association (chat type only) → add/remove the label name on lead.tags."""
    acc = _baileys_account(db, body.account_id)
    chat = (body.chat_id or "").strip()
    label_id = (body.label_id or "").strip()
    action = (body.action or "add").strip().lower()
    if not chat or not label_id or action not in ("add", "remove"):
        return {"ok": False, "reason": "bad_request"}
    if chat.endswith("@g.us") or "broadcast" in chat:
        return {"ok": True, "lead_id": None, "reason": "group_or_broadcast"}

    # Same resolution chain as presence_update: link → external_chat_id → wa_lid → phone
    link = (
        db.query(LeadAccountLink)
        .filter(
            LeadAccountLink.org_id == acc.org_id,
            LeadAccountLink.account_id == acc.id,
            LeadAccountLink.external_chat_id == chat,
        )
        .first()
    )
    lead = db.get(Lead, link.lead_id) if link else None
    if not lead:
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == acc.org_id, Lead.external_chat_id == chat)
            .first()
        )
    if not lead and chat.endswith("@lid"):
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == acc.org_id, Lead.wa_lid == chat)
            .first()
        )
    if not lead:
        bare = chat.split("@")[0].split(":")[0]
        if bare:
            lead = (
                db.query(Lead)
                .filter(Lead.org_id == acc.org_id, Lead.phone == bare)
                .first()
            )
            if not lead and chat.endswith("@lid"):
                lead = (
                    db.query(Lead)
                    .filter(Lead.org_id == acc.org_id, Lead.wa_lid == f"{bare}@lid")
                    .first()
                )
    if not lead:
        # History-sync associations often arrive before the lead exists; the
        # tag is lost for those (documented v1 gap).
        return {"ok": True, "lead_id": None, "reason": "lead_not_found"}

    label_row = (
        db.query(WaLabel)
        .filter(WaLabel.account_id == acc.id, WaLabel.wa_label_id == label_id)
        .first()
    )
    tag = ((label_row.name if label_row else "") or label_id).strip()
    if not tag:
        return {"ok": True, "lead_id": lead.id, "tags": lead.tags or []}

    tags = [t for t in (lead.tags or []) if isinstance(t, str)]
    if action == "add":
        if tag not in tags:
            tags.append(tag)
    else:
        tags = [t for t in tags if t != tag]
    lead.tags = tags
    db.add(lead)
    db.commit()
    return {"ok": True, "lead_id": lead.id, "tags": tags}


@router.post("/sessions/{account_id}/presence")
def presence_update(
    account_id: str,
    body: dict,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    """Baileys presence.update → typing indicator for matching lead."""
    from app.models import Lead, LeadAccountLink
    from app.services.chat_presence import set_presence
    from app.services.sse_hub import publish_org_event

    acc = _baileys_account(db, account_id)
    chat_jid = str(body.get("chat_jid") or body.get("external_chat_id") or "").strip()
    state = str(body.get("state") or "").strip().lower()
    if not chat_jid:
        return {"ok": False, "reason": "missing_chat"}

    # Match lead by external_chat_id / wa_lid / phone
    link = (
        db.query(LeadAccountLink)
        .filter(
            LeadAccountLink.org_id == acc.org_id,
            LeadAccountLink.account_id == acc.id,
            LeadAccountLink.external_chat_id == chat_jid,
        )
        .first()
    )
    lead = None
    if link:
        lead = db.get(Lead, link.lead_id)
    if not lead:
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == acc.org_id, Lead.external_chat_id == chat_jid)
            .first()
        )
    if not lead and chat_jid.endswith("@lid"):
        lead = (
            db.query(Lead)
            .filter(Lead.org_id == acc.org_id, Lead.wa_lid == chat_jid)
            .first()
        )
    if not lead:
        # try phone-form jid without device / suffix variants
        bare = chat_jid.split("@")[0].split(":")[0]
        if bare:
            lead = (
                db.query(Lead)
                .filter(Lead.org_id == acc.org_id, Lead.phone == bare)
                .first()
            )
            if not lead and chat_jid.endswith("@lid"):
                lead = (
                    db.query(Lead)
                    .filter(Lead.org_id == acc.org_id, Lead.wa_lid == f"{bare}@lid")
                    .first()
                )
    if not lead:
        return {"ok": False, "reason": "lead_not_found"}

    last_seen_raw = body.get("last_seen")
    last_seen: int | None = None
    if last_seen_raw is not None:
        try:
            last_seen = int(last_seen_raw)
        except (TypeError, ValueError):
            last_seen = None

    row = set_presence(
        org_id=acc.org_id,
        lead_id=lead.id,
        state=state,
        account_id=acc.id,
        external_chat_id=chat_jid,
        ttl_sec=float(body.get("ttl_sec") or 6),
        last_seen=last_seen,
    )
    try:
        publish_org_event(
            acc.org_id,
            "presence",
            {
                "lead_id": lead.id,
                "state": row.get("state"),
                "typing": bool(row.get("typing")),
                "account_id": acc.id,
            },
        )
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **row}


@router.get("/sessions/{account_id}/pair-command")
def get_pair_command(
    account_id: str,
    _: None = Depends(require_connector_key),
    db: Session = Depends(get_db),
):
    """Sidecar polls this to learn when the panel requested QR / code pairing / logout."""
    acc = _baileys_account(db, account_id)
    state = acc.pairing_state or "disconnected"
    phone = to_cc_digits(acc.external_id or "") if state == "code_pending" else ""
    return {
        "account_id": acc.id,
        "pairing_state": state,
        "status": acc.status or "disconnected",
        "wa_jid": acc.wa_jid or "",
        "phone": phone,
        "pair_mode": "code" if state == "code_pending" else "qr",
    }
