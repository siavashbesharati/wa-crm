"""What a finished OutboundJob means for the chat history — decided in one place.

Every connector used to copy this block, and the copies drifted: none of them touched the
Message row when a send failed, so a bubble stayed "در صف ارسال" forever while its job was
already `failed` (and the operator had no way to see the failure).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.models import OutboundJob, OutboundStatus
from app.services.delivery_status import merge_delivery_status

logger = logging.getLogger("outbound")


def paired_message(db: Session, job: OutboundJob) -> Any | None:
    """The outbound bubble this job was queued from: newest row with the same body.

    Body matching is what the connectors had before and it is the only key that survives a
    reconnect (no message id exists until the send is accepted). A lead-less job — a
    reminder push, for instance — has no bubble by design, since Message.lead_id is NOT NULL.
    """
    if not job.lead_id:
        return None
    from app.models import Message, MessageDirection

    return (
        db.query(Message)
        .filter(
            Message.org_id == job.org_id,
            Message.account_id == job.account_id,
            Message.lead_id == job.lead_id,
            Message.direction == MessageDirection.outbound,
            Message.body == (job.body or ""),
        )
        .order_by(Message.created_at.desc())
        .first()
    )



def heal_stuck_bubbles(
    db: Session,
    *,
    org_id: str = "",
    stale_after: int = 900,
    limit: int = 500,
    commit: bool = True,
) -> dict[str, int]:
    """Give a verdict to outbound bubbles that are still pending after their job answered.

    A connector that died mid-send leaves `queued`/`claimed` behind, and bubbles written
    before the failure path existed stay "در صف ارسال" for ever. `stale_after` keeps a send
    that is genuinely in flight untouched.
    """
    from app.models import Message, MessageDirection

    cutoff = datetime.utcnow() - timedelta(seconds=max(60, int(stale_after)))
    query = db.query(Message).filter(
        Message.direction == MessageDirection.outbound,
        Message.delivery_status.in_(("", "pending")),
        Message.created_at <= cutoff,
    )
    if org_id:
        query = query.filter(Message.org_id == org_id)
    stuck = query.order_by(Message.created_at.desc()).limit(int(limit)).all()

    healed = failed = sent = 0
    for msg in stuck:
        job = (
            db.query(OutboundJob)
            .filter(
                OutboundJob.org_id == msg.org_id,
                OutboundJob.account_id == msg.account_id,
                OutboundJob.lead_id == msg.lead_id,
                OutboundJob.body == msg.body,
            )
            .order_by(OutboundJob.created_at.desc())
            .first()
        )
        if job is None:
            continue
        if job.status in (OutboundStatus.queued, OutboundStatus.claimed):
            if (job.updated_at or job.created_at) > cutoff:
                continue  # still in flight
            verdict = "failed"
            if not (job.error or "").strip():
                job.error = "no result from the connector"
                job.status = OutboundStatus.failed
                db.add(job)
        else:
            verdict = "sent" if job.status == OutboundStatus.sent else "failed"
        nxt = merge_delivery_status(msg.delivery_status or "", verdict)
        if nxt == (msg.delivery_status or ""):
            continue
        msg.delivery_status = nxt
        db.add(msg)
        healed += 1
        if nxt == "failed":
            failed += 1
        else:
            sent += 1

    if commit and healed:
        db.commit()
    return {"checked": len(stuck), "healed": healed, "failed": failed, "sent": sent}


def apply_job_outcome(
    db: Session,
    job: OutboundJob,
    *,
    ok: bool,
    error: str = "",
    external_message_id: str = "",
    external_prefix: str = "",
) -> dict[str, Any]:
    """Move the job and its bubble to the same verdict. Does not commit."""
    job.status = OutboundStatus.sent if ok else OutboundStatus.failed
    job.error = error or ""
    job.updated_at = datetime.utcnow()
    db.add(job)

    out: dict[str, Any] = {"message_id": "", "delivery_status": job.status.value}
    msg = paired_message(db, job)
    if msg:
        msg.delivery_status = merge_delivery_status(
            getattr(msg, "delivery_status", "") or "", "sent" if ok else "failed"
        )
        ext = (external_message_id or "").strip()
        if ok and ext:
            if external_prefix and not ext.startswith(external_prefix):
                ext = f"{external_prefix}{ext}"
            if len(ext) <= 120:
                msg.wa_message_id = ext
        db.add(msg)
        out["message_id"] = msg.id
        out["delivery_status"] = msg.delivery_status
    elif not ok:
        logger.info("job %s failed with no bubble to mark (lead_id=%s)", job.id, job.lead_id)

    try:
        from app.services.campaign_send import apply_job_result_to_campaign_send

        apply_job_result_to_campaign_send(db, job_id=job.id, ok=ok, error=error or "")
    except Exception:  # noqa: BLE001 - a broken campaign row must not lose the job
        logger.exception("campaign send sync failed job=%s", job.id)
    return out
