from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import ChannelAccount, ChannelType, Lead
from app.routers.bale_connector import ingest
from app.routers.messages import _upsert_lead_from_ingest
from app.schemas import MessageIngestIn


class TestBaleIngest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.db = Session(self.engine)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_private_contact_without_phone_is_skipped(self):
        body = MessageIngestIn(
            account_id="account-1",
            chat_name="No phone",
            body="Hello",
            external_chat_id="bale:user:12345",
        )
        account = SimpleNamespace(org_id="org-1")
        with (
            patch("app.routers.bale_connector._bale_account", return_value=account),
            patch("app.services.ingest_service.process_message_ingest") as process,
        ):
            result = ingest("account-1", body, None, self.db)

        self.assertEqual(result, {"ok": True, "skipped": True, "reason": "missing_phone"})
        process.assert_not_called()

    def test_groups_and_bots_are_skipped(self):
        account = SimpleNamespace(org_id="org-1")
        for chat_type in ("group", "bot"):
            with self.subTest(chat_type=chat_type):
                body = MessageIngestIn(
                    account_id="account-1",
                    chat_name="Ignored chat",
                    body="Hello",
                    external_chat_id=f"bale:{chat_type}:12345",
                    chat_type=chat_type,
                )
                with (
                    patch("app.routers.bale_connector._bale_account", return_value=account),
                    patch("app.services.ingest_service.process_message_ingest") as process,
                ):
                    result = ingest("account-1", body, None, self.db)

                self.assertEqual(
                    result,
                    {
                        "ok": True,
                        "skipped": True,
                        "reason": f"unsupported_chat_type:{chat_type}",
                    },
                )
                process.assert_not_called()

    def test_existing_leads_with_the_same_bale_phone_are_merged(self):
        first = Lead(
            org_id="org-1",
            name="First contact",
            phone="09121234567",
            source_channel="manual",
            chat_type="pv",
        )
        second = Lead(
            org_id="org-1",
            name="Second contact",
            phone="09121234567",
            source_channel="manual",
            chat_type="pv",
        )
        self.db.add_all([first, second])
        self.db.flush()

        account = ChannelAccount(
            id="account-1",
            org_id="org-1",
            channel=ChannelType.bale,
            connector_type="bale_api",
        )
        body = MessageIngestIn(
            account_id="account-1",
            chat_name="Bale contact",
            body="Hello",
            phone="+989121234567",
            external_chat_id="bale:user:12345",
            chat_type="pv",
        )

        lead = _upsert_lead_from_ingest(self.db, "org-1", body, account)
        self.db.commit()

        remaining = self.db.query(Lead).filter(Lead.org_id == "org-1").all()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0].id, lead.id)
        self.assertEqual(lead.phone, "09121234567")


if __name__ == "__main__":
    unittest.main()
