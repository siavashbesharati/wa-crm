from __future__ import annotations

import unittest
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import ChannelAccount, Lead, LeadAccountLink, Message, MessageDirection, SenderType
from app.routers.messages import threads


class TestInboxThreads(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=self.engine,
            tables=[
                Lead.__table__,
                LeadAccountLink.__table__,
                ChannelAccount.__table__,
                Message.__table__,
            ],
        )
        self.db = Session(self.engine)
        self.auth = SimpleNamespace(org=SimpleNamespace(id="org-1"))

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_only_leads_with_messages_are_returned(self):
        inbound_lead = Lead(org_id="org-1", name="Incoming", stage="جدید")
        outbound_lead = Lead(org_id="org-1", name="Outgoing", stage="جدید")
        no_conversation_lead = Lead(org_id="org-1", name="No conversation", stage="جدید")
        self.db.add_all([inbound_lead, outbound_lead, no_conversation_lead])
        self.db.flush()

        self.db.add_all(
            [
                Message(
                    org_id="org-1",
                    account_id="account-1",
                    lead_id=inbound_lead.id,
                    direction=MessageDirection.inbound,
                    sender_type=SenderType.customer,
                    body="Hello",
                ),
                Message(
                    org_id="org-1",
                    account_id="account-1",
                    lead_id=outbound_lead.id,
                    direction=MessageDirection.outbound,
                    sender_type=SenderType.agent,
                    body="Hi",
                ),
            ]
        )
        self.db.commit()

        result = threads(self.auth, self.db)

        self.assertEqual(
            {item["lead"]["id"] for item in result},
            {inbound_lead.id, outbound_lead.id},
        )


if __name__ == "__main__":
    unittest.main()
