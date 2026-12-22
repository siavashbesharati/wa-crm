from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import ChannelAccount, Lead, LeadAccountLink, Task, TaskStatus
from app.services import pashmak_agent, reminders

# Tuesday 1405-04-23, 08:00 in Tehran (stored naive UTC, as everywhere else).
NOW = datetime(2026, 7, 14, 4, 30)


class TestReminders(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=engine,
            tables=[Task.__table__, Lead.__table__, LeadAccountLink.__table__, ChannelAccount.__table__],
        )
        self.db = Session(engine)

    def tearDown(self):
        self.db.close()

    def test_a_lead_less_reminder_is_an_ordinary_due_task(self):
        task = reminders.create_reminder(
            self.db,
            org_id="org-1",
            text="یادم بنداز فردا ساعت ۸ به علی زنگ بزنم",
            due_at=NOW + timedelta(hours=20),
        )
        self.assertIsNone(task.lead_id)
        self.assertEqual(task.due_at, NOW + timedelta(hours=20))
        self.assertEqual(task.tags, ["یادآوری"])
        self.assertNotIn("یادم بنداز", task.title)
        self.assertIn("علی", task.message)

    def test_a_known_contact_is_attached_to_the_reminder(self):
        self.db.add(Lead(id="lead-1", org_id="org-1", name="علی رضایی", phone="09121110000"))
        self.db.commit()
        task = reminders.create_reminder(
            self.db,
            org_id="org-1",
            text="یادم بیار فردا ساعت ۸ به علی زنگ بزنم",
            due_at=NOW + timedelta(hours=20),
            lead_id="lead-1",
        )
        self.assertEqual(task.lead_id, "lead-1")
        self.assertIn("علی رضایی", task.title)

    def test_only_due_and_unclaimed_rows_are_collected(self):
        due = reminders.create_reminder(self.db, org_id="org-1", text="زنگ زدن", due_at=NOW - timedelta(minutes=5))
        reminders.create_reminder(self.db, org_id="org-1", text="بعداً", due_at=NOW + timedelta(days=1))
        self.assertEqual([t.id for t in reminders.collect_due(self.db, now=NOW)], [due.id])

    def test_a_due_time_fires_once_even_when_two_workers_tick(self):
        due = reminders.create_reminder(self.db, org_id="org-1", text="قرارداد", due_at=NOW - timedelta(minutes=1))
        self.assertEqual(reminders.fire_due(self.db, now=NOW), 1)
        self.assertEqual(reminders.fire_due(self.db, now=NOW), 0)
        self.db.refresh(due)
        self.assertEqual(due.notified_at, NOW)

    def test_a_closed_task_stops_showing_in_the_badge(self):
        task = reminders.create_reminder(self.db, org_id="org-1", text="پیگیری", due_at=NOW - timedelta(hours=1))
        self.assertEqual(reminders.pending_count(self.db, org_id="org-1", now=NOW), 1)
        out = reminders.summary(self.db, org_id="org-1", now=NOW)
        self.assertEqual(out["count"], 1)
        self.assertTrue(out["items"][0]["overdue"])

        task.status = TaskStatus.done
        self.db.add(task)
        self.db.commit()
        self.assertEqual(reminders.pending_count(self.db, org_id="org-1", now=NOW), 0)
        self.assertEqual(reminders.summary(self.db, org_id="org-1", now=NOW)["count"], 0)

    def test_the_agent_turns_the_phrase_into_a_scheduled_task(self):
        message = "یادم بیار فردا ساعت ۸ صبح به علی زنگ بزنم"
        self.assertIn(pashmak_agent.ACTION_REMIND, pashmak_agent.detect_agent_actions(message))
        report = pashmak_agent.create_reminder_from_message(
            self.db, org_id="org-1", message=message, user_id=None, now=NOW
        )
        self.assertIn("- یادآوری: ثبت شد", report)
        rows = self.db.query(Task).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].due_at, datetime(2026, 7, 15, 4, 30))
        self.assertEqual(rows[0].source, "ai")
        # the runner branch itself, not just the helper
        self.db.query(Task).delete()
        self.db.commit()
        self.assertIn("یادآوری: ثبت شد", pashmak_agent.run_agent_for_message(self.db, org_id="org-1", message=message))

    def test_a_reminder_with_no_time_asks_for_one_instead_of_guessing(self):
        report = pashmak_agent.create_reminder_from_message(
            self.db, org_id="org-1", message="یادم بیار در رو ببندم", user_id=None, now=NOW
        )
        self.assertIn("زمانی نفهمیدم", report)
        self.assertEqual(self.db.query(Task).count(), 0)

    def test_the_badge_endpoint_returns_the_org_summary(self):
        from app.routers.tasks import reminders_due

        reminders.create_reminder(self.db, org_id="org-1", text="تمدید", due_at=NOW + timedelta(hours=2))
        auth = SimpleNamespace(org=SimpleNamespace(id="org-1"))
        out = reminders_due(auth=auth, db=self.db)
        self.assertTrue(out["ok"])
        self.assertEqual(out["items"][0]["title"], "تمدید")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
