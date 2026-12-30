from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.routers.messages import _dispatch_inbound_actions
from app.schemas import MessageIngestIn


class TestHistoryAutoReply(unittest.TestCase):
    def test_suppressed_history_skips_auto_reply_and_bot_commands(self):
        body = MessageIngestIn(
            account_id="account-1",
            chat_name="Contact",
            body="/start",
            suppress_auto_reply=True,
        )

        with (
            patch("app.routers.messages.trace_event"),
            patch("app.routers.messages._maybe_auto_reply") as auto_reply,
            patch("app.routers.messages._queue_bot_command_ack") as bot_ack,
        ):
            result = _dispatch_inbound_actions(
                org_id="org-1",
                lead=SimpleNamespace(name="Contact"),
                msg=SimpleNamespace(),
                body=body,
                body_text="/start",
                bot_cmd="start",
                ack_texts=["ack"],
                trace_id="",
                background_tasks=None,
            )

        self.assertEqual(
            result,
            {"status": "skipped", "reason": "history_sync", "job_id": ""},
        )
        auto_reply.assert_not_called()
        bot_ack.assert_not_called()


if __name__ == "__main__":
    unittest.main()
