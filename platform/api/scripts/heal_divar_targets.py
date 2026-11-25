"""One-shot: restore Divar UUID targets and requeue misrouted outbound jobs."""

from __future__ import annotations

from app.database import SessionLocal
from app.models import ChannelAccount, Lead, LeadAccountLink, OutboundJob, OutboundStatus
from app.services.lead_identity import heal_divar_peer_ids, is_divar_peer_id
from app.services.wa_jid import channel_type_label, resolve_target_jid


def main() -> None:
    db = SessionLocal()
    healed_leads = 0
    requeued = 0
    try:
        rows = (
            db.query(LeadAccountLink, ChannelAccount)
            .join(ChannelAccount, ChannelAccount.id == LeadAccountLink.account_id)
            .all()
        )
        for link, acc in rows:
            ch = channel_type_label(acc)
            if ch != "divar":
                continue
            ext = (link.external_chat_id or "").strip()
            if not is_divar_peer_id(ext):
                continue
            lead = db.get(Lead, link.lead_id)
            if not lead:
                continue
            if heal_divar_peer_ids(db, lead.org_id, lead, incoming_ext=ext):
                healed_leads += 1

        for job in db.query(OutboundJob).filter(OutboundJob.status == OutboundStatus.failed).all():
            tj = (job.target_jid or "").strip()
            if not tj.endswith("@s.whatsapp.net"):
                continue
            acc = db.get(ChannelAccount, job.account_id)
            if not acc or channel_type_label(acc) != "divar":
                continue
            if not job.lead_id:
                continue
            lead = db.get(Lead, job.lead_id)
            if not lead:
                continue
            heal_divar_peer_ids(db, lead.org_id, lead)
            link = (
                db.query(LeadAccountLink)
                .filter(
                    LeadAccountLink.lead_id == lead.id,
                    LeadAccountLink.account_id == job.account_id,
                )
                .first()
            )
            jid = resolve_target_jid(lead, link, account_channel="divar")
            if not jid:
                continue
            job.target_jid = jid
            job.status = OutboundStatus.queued
            job.error = ""
            requeued += 1

        db.commit()
        print(f"healed_leads={healed_leads} requeued_jobs={requeued}")
    finally:
        db.close()


if __name__ == "__main__":
    main()