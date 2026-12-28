"""Edge installs: channel connectors that run on the customer's own machine.

The desktop edition pairs its own WhatsApp/Bale/Divar sessions and keeps its own database.
All we receive is what its connectors captured, so the hosted AI can answer and the operator
can still read the thread. Hosted-only, and every route below needs a per-install token.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import AuthContext, SuperAuthContext, get_auth, get_super_auth
from app.models import (
    ChannelAccount,
    ChannelType,
    DivarAd,
    EdgeInstall,
    EdgeSyncBatch,
    Message,
    OutboundJob,
    OutboundStatus,
)
from app.routers.router import get_router_auth
from app.routers.wa_connector import (
    _parse_job_buttons,
    _parse_job_location,
    _parse_job_poll,
    _parse_job_product,
)
from app.services.reply_trace import job_trace_id, trace_event
from app.schemas import (
    DivarAdResultIn,
    EdgeAccountSyncIn,
    EdgeHeartbeatIn,
    EdgeInstallRegisterIn,
    EdgeSyncIn,
    MessageIngestIn,
)

router = APIRouter(prefix="/edge", tags=["edge"])

# Only we hold the speech-to-text key, so voice has to travel; other attachments stay put.
EDGE_AUDIO_MAX_CHARS = 12_000_000  # ~8.5 MB of ogg, matching stt.decode_audio's own cap
EDGE_DROP_MEDIA = {"image", "video", "document", "sticker"}
EDGE_MAX_ITEMS = 200
EDGE_MAX_INSTALLS = 5
EDGE_ONLINE_SEC = 90
# A reply the AI wrote while the laptop slept goes stale long before the machine wakes up.
EDGE_JOB_TTL_SEC = 1_800
EDGE_RECLAIM_SEC = 300
# Keyed by ChannelType.value: str() of a str-enum is "ChannelType.whatsapp", not "whatsapp".
_EXTERNAL_PREFIX = {"whatsapp": "wa:", "bale": "bale:", "divar": "divar:"}


def _channel_value(channel: object) -> str:
    return str(getattr(channel, "value", channel) or "")

_CONNECTOR_BY_CHANNEL = {
    ChannelType.whatsapp: "baileys",
    ChannelType.divar: "divar_api",
    ChannelType.bale: "bale_api",
}


def _hosted_only() -> None:
    if get_settings().is_desktop:
        raise HTTPException(status_code=404, detail="در دسترس نیست")


EDGE_VOICE_KEY = "edge_voice_mode"


def voice_mode(db: Session) -> str:
    """transcribe = the bytes ride up, become words and are dropped; off = they stay home."""
    from app.models import PlatformSetting

    row = db.get(PlatformSetting, EDGE_VOICE_KEY)
    mode = str(((getattr(row, "value", None) or {}) or {}).get("mode") or "").strip().lower()
    return mode if mode in ("transcribe", "off") else "transcribe"


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def require_install(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> EdgeInstall:
    _hosted_only()
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="توکن نصب لازم است")
    raw = authorization.split(" ", 1)[1].strip()
    if len(raw) < 16:
        raise HTTPException(status_code=401, detail="توکن نامعتبر است")
    row = (
        db.query(EdgeInstall)
        .filter(
            EdgeInstall.token_hash == _hash_token(raw),
            EdgeInstall.status == "active",
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=401, detail="این نصب مجاز نیست")
    row.last_seen_at = datetime.utcnow()
    db.add(row)
    db.commit()
    return row


@router.post("/install/register")
def register_install(
    body: EdgeInstallRegisterIn,
    token=Depends(get_router_auth),
    db: Session = Depends(get_db),
):
    """Issue the sync token for a desktop install, authenticated by its OTP router session.

    Re-registering the same install id rotates the token, so a reinstall does not need a
    new row — and revoking the row in /super is enough to cut the machine off.
    """
    _hosted_only()
    from app.services import entitlements

    _reason, licence = entitlements.reason_for(db, getattr(token, "phone", "") or "")
    if licence is None:
        raise HTTPException(status_code=403, detail="لایسنسی برای این شماره پیدا نشد")
    org_id = str(licence.org_id or "")
    if not org_id:
        raise HTTPException(
            status_code=409, detail="لایسنس هنوز به یک کسب‌وکار وصل نشده است"
        )
    install_id = (body.install_id or "").strip()[:64]
    if not install_id:
        raise HTTPException(status_code=400, detail="شناسه نصب خالی است")

    live = (
        db.query(EdgeInstall)
        .filter(EdgeInstall.org_id == org_id, EdgeInstall.status == "active")
        .count()
    )
    row = (
        db.query(EdgeInstall)
        .filter(EdgeInstall.org_id == org_id, EdgeInstall.install_id == install_id)
        .first()
    )
    if row is None and live >= EDGE_MAX_INSTALLS:
        raise HTTPException(status_code=409, detail="تعداد نصب‌های فعال این کسب‌وکار پر است")

    raw = "edge_" + secrets.token_urlsafe(32)
    if row is None:
        row = EdgeInstall(
            org_id=org_id,
            phone=licence.phone or "",
            install_id=install_id,
            token_hash=_hash_token(raw),
            status="active",
        )
    else:
        row.token_hash = _hash_token(raw)
        row.status = "active"
    row.hostname = (body.hostname or "")[:120]
    row.app_version = (body.app_version or "")[:40]
    row.last_seen_at = datetime.utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "token": raw,
        "org_id": org_id,
        "install_id": row.install_id,
        "server_time": datetime.utcnow().isoformat(),
    }


def _adopt_account(db: Session, install: EdgeInstall, channel: ChannelType, item):
    """The hosted row for a line this machine is claiming, when its ids do not line up.

    A number registered here and paired on the laptop later is one line under two names, and the
    hosted row is the one its history belongs to. Typed phone numbers drift — 0919…, 919…,
    +98919… — so a strict miss falls back to the other spellings of the same number. Only for the
    channels a phone addresses: a Divar external_id is a session label, and matching on the digits
    inside a label would weld two unrelated sessions together.
    """
    typed = (item.external_id or "").strip()
    if not typed:
        return None
    exact = (
        db.query(ChannelAccount)
        .filter(
            ChannelAccount.org_id == install.org_id,
            ChannelAccount.channel == channel,
            ChannelAccount.external_id == typed,
        )
        .first()
    )
    if exact is not None:
        return exact
    if channel not in (ChannelType.whatsapp, ChannelType.bale):
        return None
    from app.services.phone import ascii_digits, phone_aliases

    if len(ascii_digits(typed)) < 10:
        return None
    return (
        db.query(ChannelAccount)
        .filter(
            ChannelAccount.org_id == install.org_id,
            ChannelAccount.channel == channel,
            ChannelAccount.external_id.in_(phone_aliases(typed)),
        )
        .first()
    )


@router.post("/accounts/sync")
def sync_accounts(
    items: list[EdgeAccountSyncIn],
    install: EdgeInstall = Depends(require_install),
    db: Session = Depends(get_db),
):
    """Register the channels this machine owns so its messages have somewhere to land.

    The hosted row keeps the laptop's own account id on purpose: matching ids mean every
    later payload speaks one language, and a uuid clash is caught by the org check below.
    """
    _hosted_only()
    out = []
    for item in items[:20]:
        try:
            channel = ChannelType((item.channel or "").strip().lower())
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail=f"کانال ناشناخته: {item.channel}"
            ) from exc
        acc = db.get(ChannelAccount, item.account_id)
        if acc is not None and acc.org_id != install.org_id:
            raise HTTPException(
                status_code=409, detail="این شناسه اکانت برای کسب‌وکار دیگری ثبت شده است"
            )
        if acc is None:
            acc = _adopt_account(db, install, channel, item)
        if acc is None:
            acc = ChannelAccount(
                id=item.account_id,
                org_id=install.org_id,
                channel=channel,
                label=(item.label or "")[:120],
                external_id=(item.external_id or "")[:120],
                wa_jid=(item.wa_jid or "")[:120],
                status=(item.status or "connected")[:40],
                connector_type=_CONNECTOR_BY_CHANNEL[channel],
                pairing_state=(item.pairing_state or "connected")[:40],
                hosting="edge",
                install_id=install.install_id,
                edge_client_id=item.account_id,
            )
            db.add(acc)
        else:
            acc.hosting = "edge"
            acc.install_id = install.install_id
            acc.edge_client_id = item.account_id
            if item.status:
                acc.status = item.status[:40]
            if item.pairing_state:
                acc.pairing_state = item.pairing_state[:40]
            if item.wa_jid:
                acc.wa_jid = item.wa_jid[:120]
            if item.external_id and not acc.external_id:
                acc.external_id = item.external_id[:120]
        db.flush()
        out.append(
            {
                "client_account_id": item.account_id,
                "account_id": acc.id,
                "channel": str(getattr(acc.channel, "value", acc.channel)),
                "hosting": acc.hosting,
            }
        )
    db.commit()
    # The laptop has to know whether voice bytes are wanted before it builds its first batch,
    # and this is the call it makes at boot anyway.
    return {
        "accounts": out,
        "voice": voice_mode(db) == "transcribe" and _stt_ready(db, install.org_id),
    }


def _scrub_edge_media(item: MessageIngestIn, *, keep_audio: bool) -> None:
    """Keep the bytes the server actually needs, drop the ones the laptop should archive."""
    kind = (item.media_type or "").strip().lower()
    url = (item.media_url or "").strip()
    if not url:
        return
    if kind == "audio":
        # Bytes only earn the trip if something will read them; otherwise the recording stays on
        # the customer's machine and only its caption comes up.
        if not keep_audio or len(url) > EDGE_AUDIO_MAX_CHARS:
            item.media_url = ""
        return
    if kind in EDGE_DROP_MEDIA and url.startswith("data:"):
        item.media_url = ""


def _stt_ready(db: Session, org_id: str) -> bool:
    """Whether a speech-to-text call would actually run for this business."""
    try:
        from app.services import stt as stt_service

        return bool(stt_service.stt_enabled_for_org(db, org_id))
    except Exception:  # noqa: BLE001 — unknown means the recording does not get uploaded
        return False


@router.post("/sync")
def sync_messages(
    body: EdgeSyncIn,
    install: EdgeInstall = Depends(require_install),
    db: Session = Depends(get_db),
):
    """Mirror messages the laptop captured, through the very same ingest the connectors use.

    That reuse is the point: lead upsert, bot commands, traces and the auto-reply queue then
    behave exactly as they do for a server-held session.
    """
    _hosted_only()
    from app.routers.messages import process_message_ingest

    batch = (
        db.query(EdgeSyncBatch)
        .filter(
            EdgeSyncBatch.org_id == install.org_id,
            EdgeSyncBatch.client_batch_id == body.client_batch_id,
        )
        .first()
    )
    if batch is not None:
        stored = json.loads(batch.result_json or "{}")
        return {"deduped": True, "batch": body.client_batch_id, **stored}

    history = (body.mode or "live").strip().lower() == "history"
    keep_audio = voice_mode(db) == "transcribe" and _stt_ready(db, install.org_id)
    results = []
    for item in body.items[:EDGE_MAX_ITEMS]:
        acc = db.get(ChannelAccount, item.account_id)
        if acc is None or acc.org_id != install.org_id:
            # Not a hosted id: a migrated line is known to its own machine by a different uuid than
            # the row its history lives under. accounts/sync records that pairing, so honour it
            # here instead of turning away every message the customer's laptop collected.
            acc = (
                db.query(ChannelAccount)
                .filter(
                    ChannelAccount.org_id == install.org_id,
                    ChannelAccount.install_id == install.install_id,
                    ChannelAccount.edge_client_id == item.account_id,
                )
                .first()
            )
        if acc is None:
            results.append(
                {"client_msg_id": item.client_msg_id, "ok": False, "error": "account_unknown"}
            )
            continue
        # From here on the payload speaks for itself: leads, links and messages all take their
        # account from item.account_id, so the machine's uuid has to become the hosted row's id or
        # the ingest writes an id this database has no account for.
        item.account_id = acc.id
        _scrub_edge_media(item, keep_audio=keep_audio)
        if history:
            item.suppress_auto_reply = True
        if not item.client_msg_id:
            item.client_msg_id = (item.wa_message_id or item.external_message_id or "")[:64]
        try:
            saved = process_message_ingest(
                db=db,
                org_id=install.org_id,
                body=item,
                acc=acc,
                background_tasks=None,
            )
            results.append(
                {
                    "client_msg_id": item.client_msg_id,
                    "ok": True,
                    "id": saved.id,
                    "source": saved.source,
                }
            )
        except HTTPException as exc:
            results.append(
                {"client_msg_id": item.client_msg_id, "ok": False, "error": str(exc.detail)[:200]}
            )

    db.add(
        EdgeSyncBatch(
            org_id=install.org_id,
            install_id=install.id,
            client_batch_id=body.client_batch_id[:64],
            items=len(results),
            result_json=json.dumps({"results": results}, ensure_ascii=False)[:200_000],
        )
    )
    install.backlog = max(0, int(install.backlog or 0) - len(results))
    db.commit()
    return {"deduped": False, "batch": body.client_batch_id, "results": results}


def _install_accounts(db: Session, install: EdgeInstall) -> list[ChannelAccount]:
    return (
        db.query(ChannelAccount)
        .filter(
            ChannelAccount.org_id == install.org_id,
            ChannelAccount.hosting == "edge",
            ChannelAccount.install_id == install.install_id,
        )
        .all()
    )


@router.post("/jobs/claim")
def claim_edge_jobs(
    limit: int = Query(default=5, ge=1, le=20),
    install: EdgeInstall = Depends(require_install),
    db: Session = Depends(get_db),
):
    """Hand this machine the replies waiting on the lines it owns.

    Same claim/reclaim contract as the hosted connectors — plus a deadline, because a
    greeting delivered hours after the customer asked reads as a broken bot.
    """
    _hosted_only()
    from app.services.outbound_results import apply_job_outcome

    now = datetime.utcnow()
    accounts = {a.id: a for a in _install_accounts(db, install)}
    if not accounts:
        return {"jobs": []}

    waiting = (
        db.query(OutboundJob)
        .filter(
            OutboundJob.org_id == install.org_id,
            OutboundJob.account_id.in_(list(accounts)),
            OutboundJob.status.in_([OutboundStatus.queued, OutboundStatus.claimed]),
        )
        .all()
    )
    deadline = now - timedelta(seconds=EDGE_JOB_TTL_SEC)
    for job in waiting:
        if job.created_at and job.created_at < deadline:
            apply_job_outcome(
                db, job, ok=False, error="مهلت ارسال تمام شد (لپ‌تاپ خاموش بود)"
            )
            trace_event(job_trace_id(job.id), "job_expired", job_id=job.id, connector="edge")
        elif (
            job.status == OutboundStatus.claimed
            and job.updated_at
            and job.updated_at < now - timedelta(seconds=EDGE_RECLAIM_SEC)
        ):
            # Taken and never reported back — the machine died mid-send.
            job.status = OutboundStatus.queued
            job.claimed_by_session_id = None
            job.updated_at = now
            db.add(job)
    db.flush()

    jobs = (
        db.query(OutboundJob)
        .filter(
            OutboundJob.org_id == install.org_id,
            OutboundJob.account_id.in_(list(accounts)),
            OutboundJob.status == OutboundStatus.queued,
        )
        .order_by(OutboundJob.created_at.asc())
        .limit(limit)
        .all()
    )
    out = []
    for job in jobs:
        if int(getattr(job, "scheduled_at", 0) or 0) > int(now.timestamp()):
            continue
        acc = accounts.get(job.account_id)
        channel = _channel_value(acc.channel) if acc else ""
        job.status = OutboundStatus.claimed
        job.claimed_by_session_id = install.id
        job.updated_at = now
        db.add(job)
        # Speak the machine's own id back to it — edge_sync looks the account up in its local
        # database, and for a migrated line that id is not the one this server rows on.
        out.append(
            {
                "id": job.id,
                "account_id": ((getattr(acc, "edge_client_id", "") or "") if acc else "") or job.account_id,
                "channel": channel,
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
def complete_edge_job(
    job_id: str,
    ok: bool = True,
    error: str = "",
    external_message_id: str = "",
    install: EdgeInstall = Depends(require_install),
    db: Session = Depends(get_db),
):
    """Report what the laptop's connector managed (or failed) to post."""
    _hosted_only()
    from app.services.outbound_results import apply_job_outcome

    job = db.get(OutboundJob, job_id)
    if not job or job.org_id != install.org_id:
        raise HTTPException(status_code=404, detail="job not found")
    acc = db.get(ChannelAccount, job.account_id)
    if acc is None or acc.hosting != "edge" or acc.install_id != install.install_id:
        raise HTTPException(status_code=409, detail="این کار به این نصب سپرده نشده است")

    channel = _channel_value(acc.channel)
    ext = (external_message_id or "").strip()
    marked = apply_job_outcome(
        db,
        job,
        ok=ok,
        error=error,
        external_message_id=ext,
        external_prefix=_EXTERNAL_PREFIX.get(channel, ""),
    )
    if (
        ok
        and channel == "whatsapp"
        and int(getattr(job, "scheduled_at", 0) or 0)
        and marked.get("message_id")
    ):
        # WhatsApp posts the text itself later; the bubble shows ⏰, not a sent tick.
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
        connector=f"edge:{channel}",
        external_message_id=ext,
        message_id=marked["message_id"],
        delivery_status=marked["delivery_status"],
    )
    return {"ok": True}


@router.post("/ad-jobs/claim", response_model=dict)
def claim_edge_ad_jobs(
    limit: int = Query(default=3, ge=1, le=5),
    install: EdgeInstall = Depends(require_install),
    db: Session = Depends(get_db),
):
    """The ad legs waiting on the Divar lines this machine owns.

    Delegates to the connector\'s own claim so the reclaim rules (a 15-minute-old carry is re-queued, a dead
    payment falls back to awaiting_payment rather than being retried) live in exactly one place. Only who may
    ask, and which accounts are in play, changes: the install token decides both, so a laptop can never be
    handed another tenant\'s ad — nor an ad for a line it does not hold the session for.
    """
    from app.routers.divar_connector import _claim_for_account

    jobs: list[dict] = []
    for acc in _install_accounts(db, install):
        if acc.channel != ChannelType.divar or (acc.connector_type or "") != "divar_api":
            continue
        left = max(1, limit - len(jobs))
        jobs.extend(_claim_for_account(db, acc, install.install_id, left))
        if len(jobs) >= limit:
            break
    return {"jobs": jobs}


@router.post("/ad-jobs/{ad_id}/complete", response_model=dict)
def complete_edge_ad_job(
    ad_id: str,
    body: DivarAdResultIn,
    install: EdgeInstall = Depends(require_install),
    db: Session = Depends(get_db),
):
    """Report one step of a wizard walk that this machine carried out on Divar."""
    from app.routers.divar_connector import complete_ad_job as _complete

    row = db.get(DivarAd, ad_id)
    if not row or row.org_id != install.org_id:
        raise HTTPException(status_code=404, detail="آگهی پیدا نشد")
    acc = db.get(ChannelAccount, row.account_id)
    if acc is None or acc.hosting != "edge" or acc.install_id != install.install_id:
        raise HTTPException(status_code=409, detail="این آگهی به این نصب سپرده نشده است")
    return _complete(ad_id=ad_id, body=body, account_id=row.account_id, _=None, db=db)


@router.post("/heartbeat")
def heartbeat(
    body: EdgeHeartbeatIn,
    install: EdgeInstall = Depends(require_install),
    db: Session = Depends(get_db),
):
    """What the desktop supervisor is running right now, and how behind its outbox is."""
    _hosted_only()
    install.services_json = json.dumps(body.services or {}, ensure_ascii=False)[:2000]
    install.backlog = max(0, int(body.backlog or 0))
    if body.app_version:
        install.app_version = body.app_version[:40]
    install.last_error = (body.last_error or "")[:300]
    db.add(install)
    db.commit()
    return {
        "ok": True,
        "server_time": datetime.utcnow().isoformat(),
        "voice": voice_mode(db) == "transcribe" and _stt_ready(db, install.org_id),
    }


@router.get("/installs")
def list_installs(
    _: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    """Operator view: which customer machines sync to us and whether they are alive."""
    _hosted_only()
    cutoff = datetime.utcnow() - timedelta(seconds=EDGE_ONLINE_SEC)
    rows = (
        db.query(EdgeInstall)
        .order_by(EdgeInstall.last_seen_at.desc())
        .limit(200)
        .all()
    )
    return [
        {
            "id": r.id,
            "org_id": r.org_id,
            "phone": r.phone,
            "install_id": r.install_id,
            "hostname": r.hostname,
            "app_version": r.app_version,
            "status": r.status,
            "online": bool(r.last_seen_at and r.last_seen_at >= cutoff),
            "services": json.loads(r.services_json or "{}"),
            "backlog": int(r.backlog or 0),
            "last_error": r.last_error,
            "last_seen_at": r.last_seen_at.isoformat() if r.last_seen_at else "",
        }
        for r in rows
    ]


class EdgeVoiceModeIn(BaseModel):
    mode: str = Field(min_length=1, max_length=12)


class EdgeRevokeIn(BaseModel):
    install_id: str = Field(min_length=1, max_length=36)


@router.get("/my-installs")
def list_my_installs(
    auth: AuthContext = Depends(get_auth),
    db: Session = Depends(get_db),
):
    """This business's own machines, so their panel can say why the AI went quiet."""
    _hosted_only()
    now = datetime.utcnow()
    cutoff = now - timedelta(seconds=EDGE_ONLINE_SEC)
    rows = (
        db.query(EdgeInstall)
        .filter(EdgeInstall.org_id == auth.org.id, EdgeInstall.status == "active")
        .order_by(EdgeInstall.last_seen_at.desc())
        .limit(10)
        .all()
    )
    lines: dict[str, int] = {}
    for acc in (
        db.query(ChannelAccount)
        .filter(ChannelAccount.org_id == auth.org.id, ChannelAccount.hosting == "edge")
        .all()
    ):
        lines[acc.install_id] = lines.get(acc.install_id, 0) + 1
    out = []
    for row in rows:
        seen = row.last_seen_at
        out.append(
            {
                "id": row.id,
                "hostname": row.hostname,
                "app_version": row.app_version,
                "online": bool(seen and seen >= cutoff),
                "seconds_since_seen": int((now - seen).total_seconds()) if seen else None,
                "backlog": int(row.backlog or 0),
                "services": json.loads(row.services_json or "{}"),
                "last_error": row.last_error,
                "lines": lines.get(row.install_id, 0),
                "last_seen_at": seen.isoformat() if seen else "",
            }
        )
    return out


@router.post("/installs/revoke")
def revoke_install(
    body: EdgeRevokeIn,
    _: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    """Cut a machine off; it keeps running for its own customers, it just stops syncing."""
    _hosted_only()
    row = db.get(EdgeInstall, body.install_id)
    if row is None:
        raise HTTPException(status_code=404, detail="نصب یافت نشد")
    row.status = "revoked"
    db.add(row)
    db.commit()
    return {"ok": True, "status": row.status}


@router.post("/voice-mode")
def set_voice_mode(
    body: EdgeVoiceModeIn,
    _: SuperAuthContext = Depends(get_super_auth),
    db: Session = Depends(get_db),
):
    """Super-only switch for how much of a customer's voice we are willing to hold."""
    _hosted_only()
    from app.models import PlatformSetting

    mode = (body.mode or "").strip().lower()
    if mode not in ("transcribe", "off"):
        raise HTTPException(status_code=400, detail="mode should be transcribe or off")
    row = db.get(PlatformSetting, EDGE_VOICE_KEY)
    if row is None:
        db.add(PlatformSetting(key=EDGE_VOICE_KEY, value={"mode": mode}))
    else:
        row.value = {**(row.value or {}), "mode": mode}
        db.add(row)
    db.commit()
    return {"ok": True, "mode": mode}
