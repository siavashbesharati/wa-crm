from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import (
    ChannelAccount,
    Lead,
    LeadAccountLink,
    Message,
    MessageDirection,
    OutboundJob,
    PricingPlan,
    SenderType,
)
from app.plans import ensure_default_plans
from app.routers import messages as msg_router
from app.schemas import MessageIngestIn, SendMessageIn


class TestMessageSource(unittest.TestCase):
    """B8: an outbound row must say whether Bidar queued it or the phone sent it."""

    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=self.engine,
            tables=[
                ChannelAccount.__table__,
                Lead.__table__,
                LeadAccountLink.__table__,
                Message.__table__,
                OutboundJob.__table__,
                PricingPlan.__table__,
            ],
        )
        self.db = Session(self.engine)
        ensure_default_plans(self.db)
        self.acc = ChannelAccount(id="acc-1", org_id="org-1", label="خط کسب‌وکار")
        self.db.add(self.acc)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def ingest(self, *, direction: str, body: str, sender_type: str = "customer") -> Message:
        msg_router.process_message_ingest(
            db=self.db,
            org_id="org-1",
            acc=self.acc,
            body=MessageIngestIn(
                account_id="acc-1",
                chat_name="علی رضایی",
                body=body,
                direction=direction,
                sender_type=sender_type,
                phone="09120000001",
                external_message_id=f"ext-{direction}-{body[:6]}",
                suppress_auto_reply=True,
            ),
        )
        return (
            self.db.query(Message)
            .filter(Message.body == body)
            .order_by(Message.created_at.desc())
            .first()
        )

    def test_a_message_reflected_from_the_phone_is_not_marked_as_app(self):
        row = self.ingest(direction="outbound", body="دست خودم فرستادم", sender_type="agent")
        self.assertEqual(row.source, Message.SOURCE_PHONE)
        self.assertIsNone(row.agent_id)

    def test_an_inbound_message_came_through_the_channel(self):
        row = self.ingest(direction="inbound", body="قیمت چند است؟")
        self.assertEqual(row.source, Message.SOURCE_CHANNEL)

    def test_the_api_exposes_the_source(self):
        row = self.ingest(direction="outbound", body="از گوشی")
        self.assertEqual(msg_router._to_out(row).source, Message.SOURCE_PHONE)

    def test_sending_from_the_app_marks_the_row_and_makes_a_job(self):
        lead = Lead(org_id="org-1", name="علی رضایی", stage="جدید")
        self.db.add(lead)
        self.db.commit()
        auth = SimpleNamespace(
            org=SimpleNamespace(id="org-1", plan="growth"), user=SimpleNamespace(id="u-1")
        )
        with (
            patch.object(msg_router, "enqueue", lambda *a, **k: None),
            # plan_limits() opens its own session, which a per-test in-memory DB has no
            # tables in; the subject here is provenance, not the plan gate.
            patch.object(msg_router, "plan_limits", lambda *_a, **_k: {"ai_auto_send": True}),
        ):
            msg_router.send_message(
                SendMessageIn(
                    account_id="acc-1",
                    lead_id=lead.id,
                    target_name="علی",
                    body="از پنل فرستادم",
                    sender_type="agent",
                ),
                auth=auth,
                db=self.db,
            )
        row = self.db.query(Message).filter(Message.body == "از پنل فرستادم").one()
        self.assertEqual(row.source, Message.SOURCE_APP)
        self.assertEqual(row.agent_id, "u-1")
        self.assertEqual(self.db.query(OutboundJob).count(), 1)

    def test_the_default_for_a_row_nobody_attributed_is_empty(self):
        orphan = Message(
            org_id="org-1",
            account_id="acc-1",
            lead_id="lead-1",
            direction=MessageDirection.outbound,
            sender_type=SenderType.agent,
            body="قدیمی",
        )
        self.db.add(orphan)
        self.db.commit()
        self.assertEqual(orphan.source, "")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
