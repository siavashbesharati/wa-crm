"""Internal API for the Divar HTTP sidecar (service-key auth)."""

from __future__ import annotations

import json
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
    DivarAuthState,
    DivarAd,
    DivarAdStatus,
    OutboundJob,
    OutboundStatus,
)
from app.schemas import (
    DivarAdClaimOut,
    DivarAdResultIn,
    DivarAuthStateIn,
    DivarAuthStateOut,
    MessageIngestIn,
)
from app.services.reply_trace import job_trace_id, trace_event
from app.services.wa_crypto import decrypt_text, encrypt_text

router = APIRouter(prefix="/internal/divar", tags=["divar-connector-internal"])


def require_divar_connector_key(
    x_connector_key: str | None = Header(default=None, alias="X-Connector-Key"),
) -> None:
    settings = get_settings()
    expected = (settings.divar_connector_key or "").strip()
    if not expected or not x_connector_key or x_connector_key.strip() != expected:
        raise HTTPException(status_code=401, detail="invalid connector key")


def _divar_account(db: Session, account_id: str) -> ChannelAccount:
    acc = db.get(ChannelAccount, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="account not found")
    if (acc.connector_type or "") != "divar_api":
        raise HTTPException(status_code=400, detail="account is not divar_api connector")
    if acc.channel != ChannelType.divar:
        raise HTTPException(status_code=400, detail="account is not divar")
    return acc


@router.get("/sessions")
def list_sessions(
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(ChannelAccount)
        .filter(
            ChannelAccount.channel == ChannelType.divar,
            ChannelAccount.connector_type == "divar_api",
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
            "pairing_state": r.pairing_state or "disconnected",
            "status": r.status or "disconnected",
        }
        for r in rows
    ]


@router.get("/sessions/{account_id}/auth", response_model=DivarAuthStateOut)
def get_auth(
    account_id: str,
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    _divar_account(db, account_id)
    row = db.query(DivarAuthState).filter(DivarAuthState.account_id == account_id).first()
    if not row:
        return DivarAuthStateOut(account_id=account_id)
    return DivarAuthStateOut(
        account_id=account_id,
        cookies_json=decrypt_text(row.cookies_enc or ""),
        pending_json=decrypt_text(row.pending_enc or ""),
        cursors_json=row.cursors_json or "",
    )


@router.put("/sessions/{account_id}/auth", response_model=DivarAuthStateOut)
def put_auth(
    account_id: str,
    body: DivarAuthStateIn,
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    _divar_account(db, account_id)
    row = db.query(DivarAuthState).filter(DivarAuthState.account_id == account_id).first()
    if not row:
        row = DivarAuthState(account_id=account_id)
        db.add(row)
    if body.cookies_json is not None and body.cookies_json != "":
        row.cookies_enc = encrypt_text(body.cookies_json)
    if body.pending_json is not None:
        row.pending_enc = encrypt_text(body.pending_json) if body.pending_json else ""
    if body.cursors_json is not None:
        row.cursors_json = body.cursors_json
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    return DivarAuthStateOut(
        account_id=account_id,
        cookies_json=decrypt_text(row.cookies_enc or ""),
        pending_json=decrypt_text(row.pending_enc or ""),
        cursors_json=row.cursors_json or "",
    )


@router.put("/sessions/{account_id}/cursors")
def put_cursors(
    account_id: str,
    cursors: dict,
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    _divar_account(db, account_id)
    row = db.query(DivarAuthState).filter(DivarAuthState.account_id == account_id).first()
    if not row:
        row = DivarAuthState(account_id=account_id)
        db.add(row)
    row.cursors_json = json.dumps(cursors or {}, ensure_ascii=False)
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    return {"ok": True}


@router.delete("/sessions/{account_id}/auth")
def clear_auth(
    account_id: str,
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    _divar_account(db, account_id)
    row = db.query(DivarAuthState).filter(DivarAuthState.account_id == account_id).first()
    if row:
        db.delete(row)
        db.commit()
    return {"ok": True}


@router.put("/sessions/{account_id}/pair-state")
def put_pair_state(
    account_id: str,
    pairing_state: str = "",
    status: str = "",
    external_id: str = "",
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    acc = _divar_account(db, account_id)
    if pairing_state:
        acc.pairing_state = pairing_state
    if status:
        acc.status = status
    if external_id:
        acc.external_id = external_id
    db.add(acc)
    from app.services.setup_tasks import maybe_complete_setup_tasks_for_account

    maybe_complete_setup_tasks_for_account(db, acc)
    db.commit()
    return {
        "account_id": acc.id,
        "pairing_state": acc.pairing_state,
        "status": acc.status,
        "external_id": acc.external_id or "",
    }


@router.post("/sessions/{account_id}/heartbeat")
def heartbeat(
    account_id: str,
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    acc = _divar_account(db, account_id)
    device_id = f"divar-{account_id}"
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
            role=ConnectorRole.divar,
            status="online",
            last_seen_at=datetime.utcnow(),
        )
        db.add(session)
    else:
        session.last_seen_at = datetime.utcnow()
        session.status = "online"
        session.role = ConnectorRole.divar
        db.add(session)
    acc.status = "online"
    if (acc.pairing_state or "") == "connected":
        pass
    elif acc.pairing_state not in ("otp_pending",):
        acc.pairing_state = "connected"
    db.add(acc)
    from app.services.setup_tasks import maybe_complete_setup_tasks_for_account

    maybe_complete_setup_tasks_for_account(db, acc)
    db.commit()
    return {"ok": True, "session_id": session.id}


@router.post("/sessions/{account_id}/ingest")
def ingest(
    account_id: str,
    body: MessageIngestIn,
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    acc = _divar_account(db, account_id)
    if body.account_id and body.account_id != account_id:
        raise HTTPException(status_code=400, detail="account_id mismatch")
    body.account_id = account_id
    from app.services.ingest_service import process_message_ingest

    return process_message_ingest(
        db,
        acc.org_id,
        body,
        None,
        allow_divar_api=True,
    )


@router.post("/jobs/claim")
def claim_jobs(
    account_id: str = Query(...),
    limit: int = Query(default=5, ge=1, le=20),
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    acc = _divar_account(db, account_id)
    device_id = f"divar-{account_id}"
    if (getattr(acc, "hosting", "server") or "server").strip().lower() == "edge":
        # The customer's own laptop connector answers for this account.
        return {"jobs": []}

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
            role=ConnectorRole.divar,
            status="online",
            last_seen_at=datetime.utcnow(),
        )
        db.add(session)
        db.flush()
    else:
        session.last_seen_at = datetime.utcnow()
        session.status = "online"
        session.role = ConnectorRole.divar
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
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    job = db.get(OutboundJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    acc = db.get(ChannelAccount, job.account_id)
    if not acc or (acc.connector_type or "") != "divar_api":
        raise HTTPException(status_code=400, detail="not a divar_api job")
    from app.services.outbound_results import apply_job_outcome

    # Divar never touched the Message row at all, so its bubbles stayed pending forever.
    apply_job_outcome(db, job, ok=ok, error=error)
    db.commit()
    trace_event(
        job_trace_id(job_id),
        "job_complete",
        job_id=job_id,
        ok=ok,
        error=error or "",
        target=job.target_name,
        connector="divar_api",
    )
    return {"ok": True}


# --------------------------------------------------------------------------- ads

def _ad_payload(row: DivarAd, action: str) -> DivarAdClaimOut:
    """What the connector needs to either walk the wizard or finish it."""

    def load(raw, fallback):
        try:
            got = json.loads(raw or "")
        except ValueError:
            return fallback
        return fallback if got in ("", None) else got

    return DivarAdClaimOut(
        id=row.id,
        account_id=row.account_id,
        action=action,
        title=row.title or "",
        description=row.description or "",
        category=row.category or "",
        price=int(row.price or 0),
        city_id=int(row.city_id or 0),
        district_id=int(row.district_id or 0),
        latitude=float(row.latitude or 0),
        longitude=float(row.longitude or 0),
        attributes=load(row.attributes_json, {}),
        photos=load(row.photos_json, []),
        other_places=load(row.other_places_json, []),
        contact=load(row.contact_json, {}),
        tokens=load(row.tokens_json, {}),
        page=int(row.page or 0),
        tariff_amount=int(row.tariff_amount or 0),
    )


@router.post("/ad-jobs/claim", response_model=dict)
def claim_ad_jobs(
    account_id: str = Query(...),
    device_id: str = Query(default=""),
    limit: int = Query(default=1, ge=1, le=5),
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    """One ad at a time, by default: a wizard walk is several calls and Divar rate-limits submits."""
    acc = _divar_account(db, account_id)
    now = datetime.utcnow()
    stale = (
        db.query(DivarAd)
        .filter(
            DivarAd.account_id == acc.id,
            DivarAd.status.in_([DivarAdStatus.preparing, DivarAdStatus.publishing]),
            DivarAd.claimed_at.isnot(None),
            DivarAd.claimed_at < now - timedelta(minutes=15),
        )
        .all()
    )
    for row in stale:
        # A connector that died mid-wizard leaves a carry behind; the next claim re-renders from page 0.
        row.status = DivarAdStatus.queued
        row.claimed_by = None
        row.claimed_at = None
        row.tokens_json = ""
        row.page = 0
        db.add(row)

    rows = (
        db.query(DivarAd)
        .filter(
            DivarAd.org_id == acc.org_id,
            DivarAd.account_id == acc.id,
            DivarAd.status.in_([DivarAdStatus.queued, DivarAdStatus.publishing]),
        )
        .order_by(DivarAd.created_at.asc())
        .limit(limit)
        .all()
    )
    out = []
    for row in rows:
        action = "publish" if row.status == DivarAdStatus.publishing else "prepare"
        row.status = DivarAdStatus.publishing if action == "publish" else DivarAdStatus.preparing
        row.claimed_by = device_id or f"divar-{acc.id}"
        row.claimed_at = now
        row.updated_at = now
        db.add(row)
        out.append(_ad_payload(row, action))
    db.commit()
    return {"jobs": out}


@router.post("/ad-jobs/{ad_id}/complete", response_model=dict)
def complete_ad_job(
    ad_id: str,
    body: DivarAdResultIn,
    account_id: str = Query(...),
    _: None = Depends(require_divar_connector_key),
    db: Session = Depends(get_db),
):
    """Report a wizard step, a blocker, or the final answer.

    The connector decides the status because it is the only side that has seen Divar's reply; this
    endpoint only refuses to move a row that was never claimed for this account.
    """

    row = db.get(DivarAd, ad_id)
    if not row or row.account_id != account_id:
        raise HTTPException(status_code=404, detail="ad job not found")
    allowed = {
        "preparing": DivarAdStatus.preparing,
        "awaiting_confirm": DivarAdStatus.awaiting_confirm,
        "published": DivarAdStatus.published,
        "failed": DivarAdStatus.failed,
        "cancelled": DivarAdStatus.cancelled,
    }
    wanted = (body.status or "").strip().lower()
    if wanted not in allowed:
        raise HTTPException(status_code=400, detail=f"unknown status '{wanted}'")
    if row.status in (DivarAdStatus.published, DivarAdStatus.cancelled) and wanted != "published":
        raise HTTPException(status_code=409, detail="this ad is already settled")

    row.status = allowed[wanted]
    row.page = int(body.page or row.page or 0)
    row.step_label = (body.step_label or "")[:120]
    row.blockers_json = json.dumps(body.blockers or [], ensure_ascii=False)
    row.tariff_amount = max(0, int(body.tariff_amount or 0))
    row.tariff_note = (body.tariff_note or "")[:300]
    if body.tokens is not None:
        row.tokens_json = json.dumps(body.tokens, ensure_ascii=False)
    if body.photos is not None:
        row.photos_json = json.dumps(body.photos, ensure_ascii=False)
    row.post_token = (body.post_token or row.post_token or "")[:40]
    row.manage_token = (body.manage_token or row.manage_token or "")[:40]
    row.error = (body.error or "")[:1000]
    if wanted in ("published", "failed"):
        row.claimed_by = None
        row.claimed_at = None
    row.updated_at = datetime.utcnow()
    db.add(row)
    db.commit()
    return {"ok": True, "status": row.status.value}
