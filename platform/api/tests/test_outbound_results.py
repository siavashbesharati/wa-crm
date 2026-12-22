from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import (
    Campaign,
    CampaignSend,
    ChannelAccount,
    Lead,
    Message,
    MessageDirection,
    OutboundJob,
    OutboundStatus,
    SenderType,
)
from app.services.delivery_status import merge_delivery_status
from app.services.outbound_results import (
    apply_job_outcome,
    heal_stuck_bubbles,
    paired_message,
)

NOW = datetime.utcnow()
STALE = NOW - timedelta(hours=2)


class TestOutboundResults(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=engine,
            tables=[
                Campaign.__table__,
                CampaignSend.__table__,
                ChannelAccount.__table__,
                Lead.__table__,
                Message.__table__,
                OutboundJob.__table__,
            ],
        )
        self.db = Session(engine)
        self.body = "سلام، قیمت آپارتمان ۱۲۰ متری؟"
        self.job = OutboundJob(
            id="job-1",
            org_id="org-1",
            account_id="acc-1",
            lead_id="lead-1",
            body=self.body,
            sender_type=SenderType.agent,
            status=OutboundStatus.claimed,
        )
        self.msg = Message(
            id="msg-1",
            org_id="org-1",
            account_id="acc-1",
            lead_id="lead-1",
            direction=MessageDirection.outbound,
            body=self.body,
            delivery_status="pending",
            created_at=STALE,
        )
        self.db.add_all([self.job, self.msg])
        self.db.commit()

    def tearDown(self):
        self.db.close()

    # ——— the bug ———

    def test_a_failed_job_marks_its_bubble_failed(self):
        out = apply_job_outcome(self.db, self.job, ok=False, error="assertSessions: bad-request")
        self.db.commit()
        self.assertEqual(self.job.status, OutboundStatus.failed)
        self.assertEqual(self.job.error, "assertSessions: bad-request")
        self.db.refresh(self.msg)
        self.assertEqual(self.msg.delivery_status, "failed")
        self.assertEqual(out["message_id"], "msg-1")
        self.assertEqual(out["delivery_status"], "failed")

    def test_a_successful_job_marks_its_bubble_sent_and_keeps_the_id(self):
        out = apply_job_outcome(
            self.db, self.job, ok=True, external_message_id="3EB0", external_prefix="wa:"
        )
        self.db.commit()
        self.assertEqual(self.job.status, OutboundStatus.sent)
        self.db.refresh(self.msg)
        self.assertEqual((self.msg.delivery_status, self.msg.wa_message_id), ("sent", "wa:3EB0"))
        self.assertEqual(out["delivery_status"], "sent")

    def test_an_already_prefixed_id_is_not_prefixed_twice(self):
        apply_job_outcome(
            self.db, self.job, ok=True, external_message_id="wa:3EB0", external_prefix="wa:"
        )
        self.db.commit()
        self.assertEqual(self.msg.wa_message_id, "wa:3EB0")

    def test_a_channel_without_a_prefix_stores_the_id_as_is(self):
        apply_job_outcome(self.db, self.job, ok=True, external_message_id="divar-77")
        self.db.commit()
        self.assertEqual(self.msg.wa_message_id, "divar-77")

    def test_a_lead_less_job_has_no_bubble_and_invents_no_history(self):
        self.job.lead_id = None
        out = apply_job_outcome(self.db, self.job, ok=False, error="no route")
        self.assertEqual(out["message_id"], "")
        self.assertEqual(self.db.query(Message).count(), 1)  # the unrelated bubble untouched
        self.assertEqual(self.db.get(Message, "msg-1").delivery_status, "pending")

    def test_only_the_newest_bubble_with_that_text_is_marked(self):
        older = Message(
            id="msg-0",
            org_id="org-1",
            account_id="acc-1",
            lead_id="lead-1",
            direction=MessageDirection.outbound,
            body=self.body,
            delivery_status="pending",
        )
        older.created_at = self.msg.created_at.replace(microsecond=0)
        self.msg.created_at = self.msg.created_at.replace(microsecond=999999)
        self.db.add(older)
        self.db.commit()
        self.assertEqual(paired_message(self.db, self.job).id, "msg-1")

    def test_another_leads_bubble_is_never_touched(self):
        other = Message(
            id="msg-2",
            org_id="org-1",
            account_id="acc-1",
            lead_id="lead-2",
            direction=MessageDirection.outbound,
            body=self.body,
            delivery_status="pending",
        )
        self.db.add(other)
        self.db.commit()
        apply_job_outcome(self.db, self.job, ok=False, error="boom")
        self.db.commit()
        self.assertEqual(self.db.get(Message, "msg-2").delivery_status, "pending")
        self.assertEqual(self.db.get(Message, "msg-1").delivery_status, "failed")

    # ——— the ladder ———

    def test_a_real_ack_beats_a_later_failure(self):
        self.msg.delivery_status = "delivered"
        apply_job_outcome(self.db, self.job, ok=False, error="late error")
        self.db.refresh(self.msg)
        self.assertEqual(self.msg.delivery_status, "delivered")

    def test_a_later_ack_clears_a_failure(self):
        self.msg.delivery_status = "failed"
        merged = merge_delivery_status(self.msg.delivery_status, "sent")
        self.assertEqual(merged, "sent")

    def test_a_pending_ack_cannot_erase_a_failure(self):
        self.assertEqual(merge_delivery_status("failed", "pending"), "failed")
        self.assertEqual(merge_delivery_status("pending", "failed"), "failed")
        self.assertEqual(merge_delivery_status("sent", "failed"), "sent")
        self.assertEqual(merge_delivery_status("read", "delivered"), "read")

    # ——— campaigns keep hearing about it ———

    def test_a_failed_job_fails_its_campaign_send_row(self):
        self.db.add_all(
            [
                Campaign(id="camp-1", org_id="org-1", name="تخفیف", status="running"),
                CampaignSend(
                    id="cs-1", org_id="org-1", campaign_id="camp-1", lead_id="lead-1",
                    job_id="job-1", status="queued",
                ),
            ]
        )
        self.db.commit()
        apply_job_outcome(self.db, self.job, ok=False, error="bad-request")
        self.db.commit()
        self.assertEqual(self.db.get(CampaignSend, "cs-1").status, "failed")
        self.assertEqual(self.db.get(CampaignSend, "cs-1").error, "bad-request")



class TestHealStuckBubbles(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine, tables=[Message.__table__, OutboundJob.__table__])
        self.db = Session(engine)

    def tearDown(self):
        self.db.close()

    def make(self, job_status, job_updated, *, message_status="pending", error=""):
        job = OutboundJob(
            id="job-1", org_id="org-1", account_id="acc-1", lead_id="lead-1",
            body="قیمت؟", status=job_status, error=error,
            created_at=STALE, updated_at=job_updated,
        )
        msg = Message(
            id="msg-1", org_id="org-1", account_id="acc-1", lead_id="lead-1",
            direction=MessageDirection.outbound, body="قیمت؟",
            delivery_status=message_status, created_at=STALE,
        )
        self.db.add_all([job, msg])
        self.db.commit()
        return job, msg

    def test_a_bubble_whose_job_failed_becomes_failed(self):
        _job, msg = self.make(OutboundStatus.failed, STALE, error="bad-request")
        stats = heal_stuck_bubbles(self.db)
        self.db.refresh(msg)
        self.assertEqual((msg.delivery_status, stats["failed"]), ("failed", 1))

    def test_a_bubble_whose_job_sent_becomes_sent(self):
        _job, msg = self.make(OutboundStatus.sent, STALE)
        stats = heal_stuck_bubbles(self.db)
        self.db.refresh(msg)
        self.assertEqual((msg.delivery_status, stats["sent"]), ("sent", 1))

    def test_a_connector_that_died_mid_send_leaves_a_reason_behind(self):
        job, msg = self.make(OutboundStatus.claimed, STALE)
        heal_stuck_bubbles(self.db)
        self.db.refresh(job)
        self.db.refresh(msg)
        self.assertEqual(job.status, OutboundStatus.failed)
        self.assertIn("no result", job.error)
        self.assertEqual(msg.delivery_status, "failed")

    def test_a_send_that_is_still_in_flight_is_left_alone(self):
        _job, msg = self.make(OutboundStatus.claimed, NOW)
        stats = heal_stuck_bubbles(self.db, stale_after=900)
        self.db.refresh(msg)
        self.assertEqual((msg.delivery_status, stats["healed"]), ("pending", 0))

    def test_a_bubble_without_any_job_keeps_its_own_state(self):
        self.db.add(
            Message(
                id="msg-9", org_id="org-1", account_id="acc-1", lead_id="lead-1",
                direction=MessageDirection.outbound, body="بدون جاب",
                delivery_status="pending", created_at=STALE,
            )
        )
        self.db.commit()
        stats = heal_stuck_bubbles(self.db)
        self.assertEqual(stats["checked"], 1)
        self.assertEqual(stats["healed"], 0)
        self.assertEqual(self.db.get(Message, "msg-9").delivery_status, "pending")

    def test_other_orgs_are_not_rewritten(self):
        self.make(OutboundStatus.failed, STALE, error="boom")
        stats = heal_stuck_bubbles(self.db, org_id="org-2")
        self.assertEqual(stats["checked"], 0)
        self.assertEqual(self.db.get(Message, "msg-1").delivery_status, "pending")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()