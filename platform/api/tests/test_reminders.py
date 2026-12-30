from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import (
    ChannelAccount,
    Lead,
    LeadAccountLink,
    Membership,
    MemberRole,
    OutboundJob,
    OutboundStatus,
    Task,
    TaskStatus,
    User,
)
from app.services import agent_tools as at, pashmak_agent, reminders

# Tuesday 1405-04-23, 08:00 in Tehran (stored naive UTC, as everywhere else).
NOW = datetime(2026, 7, 14, 4, 30)


class TestReminders(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=engine,
            tables=[
                Task.__table__,
                Lead.__table__,
                LeadAccountLink.__table__,
                ChannelAccount.__table__,
                User.__table__,
                Membership.__table__,
                OutboundJob.__table__,
            ],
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
        # the runner branch itself, not just the helper — and it proposes before it writes
        self.db.query(Task).delete()
        self.db.commit()
        turn = at.plan_turn(self.db, org_id="org-1", message=message, now=NOW, allow_llm=False)
        self.assertEqual(self.db.query(Task).count(), 0)
        self.assertIn(
            "یادآوری: ثبت شد",
            at.execute_pending(self.db, "org-1", turn["pending"], None, text="انجام بده"),
        )
        self.assertEqual(self.db.query(Task).count(), 1)

    def test_a_reminder_with_no_time_asks_for_one_instead_of_guessing(self):
        report = pashmak_agent.create_reminder_from_message(
            self.db, org_id="org-1", message="یادم بیار در رو ببندم", user_id=None, now=NOW
        )
        self.assertIn("زمانی نفهمیدم", report)
        self.assertEqual(self.db.query(Task).count(), 0)

    # ── push to the operator's own WhatsApp ──────────────────────────────────

    def pair_self_account(self, *, jid="989120674032@s.whatsapp.net", phone="09120674032"):
        self.db.add(User(id="u-1", phone=phone, display_name="سیاوش"))
        self.db.add(Membership(id="m-1", org_id="org-1", user_id="u-1", role=MemberRole.owner))
        self.db.add(
            ChannelAccount(
                id="acc-1",
                org_id="org-1",
                label="شعبه",
                wa_jid=jid,
                pairing_state="connected",
                connector_type="baileys",
            )
        )
        self.db.commit()
        return self.db.get(ChannelAccount, "acc-1")

    def test_a_fired_reminder_is_queued_to_the_paired_number(self):
        self.pair_self_account()
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="تمدید قرارداد", due_at=NOW - timedelta(minutes=1), user_id="u-1"
        )
        self.assertEqual(reminders.fire_due(self.db, now=NOW), 1)
        job = self.db.query(OutboundJob).one()
        self.assertEqual(job.target_jid, "989120674032@s.whatsapp.net")
        self.assertEqual(job.account_id, "acc-1")
        self.assertIsNone(job.lead_id)
        self.assertIn("تمدید قرارداد", job.body)
        self.assertIn("۱۴۰۵", job.body)  # Jalali stamp, Tehran clock

    def test_a_business_number_that_is_not_the_operator_never_receives_it(self):
        self.pair_self_account(jid="989129990000@s.whatsapp.net")
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="تماس", due_at=NOW - timedelta(minutes=1), user_id="u-1"
        )
        self.assertEqual(reminders.push_reminder(self.db, task=task, now=NOW), "")
        self.assertEqual(self.db.query(OutboundJob).count(), 0)

    def test_a_disconnected_pairing_is_not_used(self):
        self.pair_self_account()
        acc = self.db.get(ChannelAccount, "acc-1")
        acc.pairing_state = "reconnecting"
        self.db.add(acc)
        self.db.commit()
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="قرارداد", due_at=NOW - timedelta(minutes=1), user_id="u-1"
        )
        self.assertEqual(reminders.push_reminder(self.db, task=task, now=NOW), "")
        self.assertEqual(self.db.query(OutboundJob).count(), 0)

    def test_an_unassigned_reminder_falls_back_to_the_org_owner(self):
        self.pair_self_account()
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="بسته‌های عقب‌مانده", due_at=NOW - timedelta(minutes=1)
        )
        self.assertIsNone(task.assignee_id)
        self.assertTrue(reminders.push_reminder(self.db, task=task, now=NOW))
        self.assertEqual(self.db.query(OutboundJob).one().created_by_id, "u-1")

    def test_an_org_with_no_whatsapp_pairing_only_keeps_the_badge(self):
        self.db.add(User(id="u-1", phone="09120674032", display_name="سیاوش"))
        self.db.commit()
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="زنگ زدن", due_at=NOW - timedelta(minutes=1), user_id="u-1"
        )
        self.assertEqual(reminders.push_reminder(self.db, task=task, now=NOW), "")
        self.assertEqual(self.db.query(OutboundJob).count(), 0)

    def test_switching_the_push_off_leaves_the_claim_and_the_badge_alone(self):
        from app.config import get_settings

        self.pair_self_account()
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="فایل", due_at=NOW - timedelta(minutes=1), user_id="u-1"
        )
        settings = get_settings()
        previous = settings.reminder_push
        settings.reminder_push = False
        try:
            self.assertEqual(reminders.fire_due(self.db, now=NOW), 1)
        finally:
            settings.reminder_push = previous
        self.db.refresh(task)
        self.assertEqual(task.notified_at, NOW)
        self.assertEqual(self.db.query(OutboundJob).count(), 0)

    # ── D7/D9: the push decision has to be readable, not only in container logs ──

    def test_a_push_that_was_blocked_says_why(self):
        self.pair_self_account(jid="989129990000@s.whatsapp.net")
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="تماس", due_at=NOW - timedelta(minutes=1), user_id="u-1"
        )
        self.assertEqual(reminders.push_reminder(self.db, task=task, now=NOW), "")
        self.db.refresh(task)
        self.assertEqual(task.reminder_push["state"], "skipped")
        self.assertEqual(task.reminder_push["reason"], "not_self_paired")
        self.assertTrue(task.reminder_push["detail"])
        self.assertEqual(task.reminder_push["operator_phone"], "09120674032")

    def test_a_queued_push_records_the_job_it_made(self):
        self.pair_self_account()
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="قرارداد", due_at=NOW - timedelta(minutes=1), user_id="u-1"
        )
        job_id = reminders.push_reminder(self.db, task=task, now=NOW)
        self.db.refresh(task)
        self.assertEqual(task.reminder_push["state"], "queued")
        self.assertEqual(task.reminder_push["job_id"], job_id)
        self.assertEqual(task.reminder_push["account_id"], "acc-1")

    def test_the_summary_carries_the_live_job_outcome(self):
        self.pair_self_account()
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="تمدید", due_at=NOW - timedelta(minutes=1), user_id="u-1"
        )
        reminders.push_reminder(self.db, task=task, now=NOW)
        job = self.db.query(OutboundJob).one()
        job.status = OutboundStatus.failed
        job.error = "assertSessions → bad-request (400)"
        self.db.add(job)
        self.db.commit()
        item = reminders.summary(self.db, org_id="org-1", now=NOW)["items"][0]
        self.assertEqual(item["push"]["job_status"], "failed")
        self.assertIn("bad-request", item["push"]["job_error"])

    def test_a_push_disabled_in_settings_is_recorded_as_disabled(self):
        from app.config import get_settings

        self.pair_self_account()
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="فایل", due_at=NOW - timedelta(minutes=1), user_id="u-1"
        )
        settings = get_settings()
        previous = settings.reminder_push
        settings.reminder_push = False
        try:
            reminders.push_reminder(self.db, task=task, now=NOW)
        finally:
            settings.reminder_push = previous
        self.db.refresh(task)
        self.assertEqual(task.reminder_push["state"], "disabled")
        self.assertEqual(self.db.query(OutboundJob).count(), 0)

    def test_a_reminder_that_never_fired_has_no_push_record(self):
        task = reminders.create_reminder(
            self.db, org_id="org-1", text="بعداً", due_at=NOW + timedelta(days=1)
        )
        item = reminders.summary(self.db, org_id="org-1", now=NOW)["items"][0]
        self.assertEqual(item["push"], {})
        self.assertIsNone(task.reminder_push)

    def test_the_badge_endpoint_returns_the_org_summary(self):
        from app.routers.tasks import reminders_due

        reminders.create_reminder(self.db, org_id="org-1", text="تمدید", due_at=NOW + timedelta(hours=2))
        auth = SimpleNamespace(org=SimpleNamespace(id="org-1"))
        out = reminders_due(auth=auth, db=self.db)
        self.assertTrue(out["ok"])
        self.assertEqual(out["items"][0]["title"], "تمدید")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
