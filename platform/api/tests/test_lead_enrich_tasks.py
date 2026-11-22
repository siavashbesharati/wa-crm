from __future__ import annotations

import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Sprint, Task
from app.services.lead_enrich import maybe_create_ai_task, parse_enrichment


class TestLeadEnrichTasks(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine, tables=[Sprint.__table__, Task.__table__])
        self.db = Session(self.engine)
        today = date.today()
        self.active_sprint = Sprint(
            org_id="org-1",
            title="جاری",
            starts_on=today - timedelta(days=1),
            ends_on=today + timedelta(days=1),
        )
        self.db.add(self.active_sprint)
        self.db.add(
            Sprint(
                org_id="org-1",
                title="بعدی",
                starts_on=today + timedelta(days=1),
                ends_on=today + timedelta(days=7),
            )
        )
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_ai_task_contains_summary_tags_priority_and_current_sprint(self):
        lead = SimpleNamespace(id="lead-1")
        with patch("app.services.contact_tasks.create_task_for_contact") as create_task:
            maybe_create_ai_task(
                self.db,
                org_id="org-1",
                lead=lead,
                task_spec={"title": "پیگیری خرید", "message": "با مشتری تماس بگیرید"},
                summary="مشتری درباره خرید محصول پرسید.",
                tags=["ready_to_buy", "price_sensitive"],
            )

        kwargs = create_task.call_args.kwargs
        self.assertEqual(kwargs["sprint_id"], self.active_sprint.id)
        self.assertEqual(kwargs["priority"], 2)
        self.assertEqual(kwargs["tags"], ["ready_to_buy", "price_sensitive"])
        self.assertIn("خلاصه مکالمه توسط هوش مصنوعی :", kwargs["message"])
        self.assertIn("مشتری درباره خرید محصول پرسید.", kwargs["message"])
        self.assertIn("اقدام پیشنهادی:\nبا مشتری تماس بگیرید", kwargs["message"])

    def test_task_priority_from_enrichment_is_clamped(self):
        parsed = parse_enrichment(
            {
                "task": {
                    "title": "پیگیری",
                    "message": "تماس",
                    "priority": 9,
                }
            }
        )
        self.assertEqual(parsed["task"]["priority"], 4)


if __name__ == "__main__":
    unittest.main()
