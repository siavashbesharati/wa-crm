from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import (
    ChannelAccount,
    Lead,
    LeadAccountLink,
    Membership,
    MemberRole,
    Message,
    MessageDirection,
    Task,
    TaskStatus,
    User,
)
from app.services import agent_tools as at

TABLES = [
    Lead.__table__,
    Task.__table__,
    Message.__table__,
    User.__table__,
    Membership.__table__,
    ChannelAccount.__table__,
    LeadAccountLink.__table__,
]

# Naive UTC, same pinned instant as test_reminders: «فردا» is resolved against the
# operator's Tehran day, so a test that reads the real clock turns false at midnight.
NOW = datetime(2026, 7, 14, 4, 30)


class TestAgentTools(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine, tables=TABLES)
        self.db = Session(engine)
        self.account = ChannelAccount(id="acc-1", org_id="org-1", label="شعبه")
        self.db.add(self.account)
        self.db.add(
            Lead(id="lead-1", org_id="org-1", name="علی رضایی", phone="09121110000", stage="پیگیری")
        )
        self.db.add(
            Lead(id="lead-2", org_id="org-2", name="علی رضایی", phone="09121110000", stage="خرید")
        )
        self.db.add(User(id="u-1", phone="09120000111", display_name="سارا محمدی"))
        self.db.add(Membership(id="m-1", org_id="org-1", user_id="u-1", role=MemberRole.agent))
        self.db.add(
            Message(
                id="msg-1",
                org_id="org-1",
                account_id="acc-1",
                lead_id="lead-1",
                direction=MessageDirection.inbound,
                body="قیمت آخر چند شد؟",
                created_at=datetime(2026, 7, 13, 10, 0),
            )
        )
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def run_turn(self, message, **kwargs):
        return at.run(self.db, org_id="org-1", message=message, user_id=kwargs.pop("user_id", "u-1"), **kwargs)

    def plan(self, message, **kwargs):
        return at.plan_turn(
            self.db, org_id="org-1", message=message, user_id=kwargs.pop("user_id", "u-1"), **kwargs
        )

    def confirm(self, turn, user_id="u-1"):
        return at.execute_pending(self.db, "org-1", turn["pending"], user_id, text="انجام بده")

    # ── registry shape ───────────────────────────────────────────────────────

    def test_the_registry_lists_the_capabilities_a_screen_already_has(self):
        names = set(at.BY_NAME)
        for expected in (
            "brief", "remind", "create_task", "create_lead", "assign_lead", "set_stage",
            "pause_bot", "resume_bot", "add_note", "add_tag", "complete_task", "draft_followup",
            "find_lead", "lead_detail", "open_tasks", "team_members", "search_kb",
            "hot_leads", "risk_leads", "task_stats", "playbook",
        ):
            self.assertIn(expected, names)
        self.assertEqual(len(names), len(at.TOOLS))

    def test_every_tool_has_a_handler_or_an_analytics_intent(self):
        for tool in at.TOOLS:
            self.assertTrue(tool.keywords, f"{tool.name} would never be selected")
            self.assertTrue(
                tool.name in at._HANDLERS or tool.intent,
                f"{tool.name} is planned but cannot run",
            )

    # ── planning ─────────────────────────────────────────────────────────────

    def test_keyword_planning_does_not_spend_a_model_call(self):
        with patch.object(at, "_plan_with_llm", side_effect=AssertionError("should not run")):
            planned = at.plan(self.db, "org-1", "یادم بیار فردا ساعت ۸ به علی زنگ بزنم")
        self.assertEqual([t.name for t, _ in planned], ["remind"])

    def test_a_bare_chat_message_plans_nothing(self):
        with patch.object(at, "_plan_with_llm") as pick:
            self.assertEqual(at.plan(self.db, "org-1", "ممنون، فعلاً چیزی لازم نیست"), [])
        pick.assert_not_called()

    def test_an_unmatched_instruction_falls_back_to_the_model_once(self):
        with patch.object(at, "_plan_with_llm", return_value=[(at.BY_NAME["create_lead"], {})]) as pick:
            planned = at.plan(self.db, "org-1", "مریم صادقی ۰۹۱۲۲۲۲۳۳۳۳ رو هم اضافه کن")
        pick.assert_called_once()
        self.assertEqual(planned[0][0].name, "create_lead")

    def test_a_planner_that_answers_nonsense_runs_no_tools(self):
        with patch.object(at, "_plan_with_llm", return_value=[]):
            self.assertEqual(self.run_turn("مریم صادقی ۰۹۱۲۲۲۲۳۳۳۳ رو هم اضافه کن"), "")

    # ── reads ────────────────────────────────────────────────────────────────

    def test_find_lead_lists_the_row_including_its_stage(self):
        out = self.run_turn("شماره ۰۹۱۲۱۱۱۰۰۰۰ رو پیدا کن")
        self.assertIn("علی رضایی", out)
        self.assertIn("پیگیری", out)

    def test_lead_detail_shows_the_conversation_but_not_another_orgs_lead(self):
        out = self.run_turn("برای «علی رضایی» پرونده را بگو")
        self.assertIn("قیمت آخر چند شد؟", out)
        self.assertNotIn("خرید", out)  # org-2's identical-named lead is unreachable

    def test_a_phone_that_belongs_to_nobody_says_so(self):
        self.assertIn("لیدی با این نام یا شماره", self.run_turn("شماره ۰۹۱۲۹۹۹۸۸۷۷ رو پیدا کن"))

    def test_team_members_only_lists_this_org(self):
        out = self.run_turn("اعضای تیم کیان؟")
        self.assertIn("سارا محمدی", out)

    def test_open_tasks_counts_the_due_reminders(self):
        from app.services.reminders import create_reminder

        create_reminder(
            self.db,
            org_id="org-1",
            text="تمدید قرارداد",
            due_at=datetime(2026, 7, 15, 4, 30),
        )
        out = self.run_turn("چه کاری مونده؟ وظایف باز رو لیست کن")
        self.assertIn("تمدید قرارداد", out)
        self.assertIn("مواعد گذشته/امروز: 1", out)

    def test_analytics_tools_are_asked_for_this_org_only(self):
        with patch.object(at, "oa") as mock_oa:
            mock_oa.format_analytics_report.return_value = "### گزارش تحلیلی (SQL)\n- ۱. علی رضایی"
            mock_oa.run_analytics.return_value = {"hot_today": []}
            self.run_turn("داغ‌ترین لیدها کیان")
            org_id, intents = mock_oa.run_analytics.call_args[0][1], mock_oa.run_analytics.call_args[0][2]
            self.assertEqual((org_id, intents), ("org-1", ["hot_today"]))

    # ── writes ───────────────────────────────────────────────────────────────

    def test_an_explicit_when_beats_the_sentence_that_came_with_it(self):
        # The remind tool used to re-parse the raw sentence, so a planner-supplied «when»
        # was computed, reported and then thrown away.
        args = at.build_args(
            self.db, "org-1", at.BY_NAME["remind"], "به علی زنگ بزنم", "u-1",
            {"when": "۲ ساعت دیگه"}, now=NOW,
        )
        self.assertEqual(args.due, NOW + timedelta(hours=2))

    def test_a_reminder_waits_for_one_tap_then_writes(self):
        turn = self.plan("یادم بیار فردا ساعت ۸ صبح به علی زنگ بزنم", now=NOW)
        self.assertIn("پیشنهاد", turn["report"])
        self.assertEqual(self.db.query(Task).count(), 0)  # nothing dictated yet is filed
        self.assertIn("یادآوری: ثبت شد", self.confirm(turn))
        task = self.db.query(Task).one()
        self.assertEqual(task.due_at, datetime(2026, 7, 15, 4, 30))  # ۰۸:۰۰ تهران فردا
        self.assertEqual(task.lead_id, "lead-1")

    def test_a_write_proposes_even_when_the_verb_is_right_there(self):
        # The old rule was «imperative in this sentence ⇒ write now». Every write asks
        # instead, because the sentence that names the action is not the same as a tap.
        turn = self.plan("ربات «علی رضایی» رو قطع کن")
        self.assertIn("پیشنهاد", turn["report"])
        self.assertEqual(turn["widget"]["kind"], "chips")
        self.assertFalse(self.db.get(Lead, "lead-1").bot_paused)

    def test_a_task_named_in_the_sentence_is_proposed_with_its_people(self):
        # The demo command: a lead that does not exist yet must be offered, not invented.
        turn = self.plan("فردا بازدید آقای حسن نیرو ساعت ۲ بعدازظهر برای سارا محمدی ثبت بشه", now=NOW)
        self.assertEqual(turn["pending"]["tool"], "create_task")
        self.assertEqual(turn["pending"]["args"]["lead_query"], "حسن نیرو")
        self.assertEqual(turn["pending"]["pre"]["args"]["name"], "حسن نیرو")
        self.assertIn("انجام بده", turn["widget"]["options"][0]["value"])

    def test_a_message_shaped_request_stays_a_draft(self):
        turn = self.plan("برای علی رضایی متن پیام بنویس که فردا بیاد بازدید")
        self.assertIsNone(turn["pending"])

    def test_an_ambiguous_order_asks_instead_of_choosing(self):
        turn = self.plan("برای علی رضایی پیام بنویس و فردا ساعت ۱۰ ثبتش کن")
        self.assertIsNone(turn["pending"])
        self.assertIn("ثبت وظیفه", turn["widget"]["options"][0]["label"])

    def test_executing_a_pending_for_another_org_writes_nothing(self):
        turn = self.plan("ربات «علی رضایی» رو قطع کن")
        # org-1's lead id replayed against org-2 must resolve to nothing
        stolen = {**turn["pending"], "tool": "pause_bot"}
        self.assertIn("اقدام انجام نشد", at.execute_pending(self.db, "org-2", stolen, "u-1", text="انجام بده"))
        self.assertFalse(self.db.get(Lead, "lead-1").bot_paused)

    def test_pausing_the_bot_writes_after_the_user_confirms(self):
        turn = self.plan("ربات «علی رضایی» رو قطع کن")
        self.assertIn("ربات: متوقف شد", self.confirm(turn))
        self.assertTrue(self.db.get(Lead, "lead-1").bot_paused)

    def test_resuming_the_bot_clears_the_flag_after_confirming(self):
        lead = self.db.get(Lead, "lead-1")
        lead.bot_paused = True
        self.db.add(lead)
        self.db.commit()
        self.assertIn("ربات: فعال شد", self.confirm(self.plan("ربات «علی رضایی» رو وصل کن")))
        self.assertFalse(self.db.get(Lead, "lead-1").bot_paused)

    def test_assignment_refuses_a_name_that_is_not_on_this_team(self):
        turn = self.plan("لید «علی رضایی» رو اختصاص بده به مراد")
        self.assertIn("عضو تیم این سازمان نیست", turn["ask"])
        self.assertIsNone(turn["pending"])
        self.assertIsNone(self.db.get(Lead, "lead-1").assignee_id)

    def test_assignment_to_a_teammate_writes_both_sides(self):
        out = self.confirm(self.plan("لید «علی رضایی» رو واگذار کن به سارا"))
        self.assertIn("اختصاص: انجام شد", out)
        self.assertEqual(self.db.get(Lead, "lead-1").assignee_id, "u-1")

    def test_a_stage_change_uses_the_funnel_vocabulary(self):
        out = self.confirm(self.plan("مرحله «علی رضایی» رو ببر روی پیشنهاد"))
        self.assertIn("مرحله: به‌روز شد", out)
        self.assertIn("پیشنهاد", out)
        self.assertIn("نامشخص", self.confirm(self.plan("مرحله «علی رضایی» رو عوض کن")))

    def test_a_new_lead_is_registered_once_even_when_the_phone_is_written_differently(self):
        self.assertIn(
            "لید جدید: ثبت شد",
            self.confirm(self.plan("لید جدید ثبت کن برای مریم ۰۹۱۲ ۲۲۲ ۳۳۳۳")),
        )
        first = self.db.query(Lead).filter(Lead.org_id == "org-1").count()
        self.assertIn(
            "از قبل در سیستم است",
            self.confirm(self.plan("لید جدید ثبت کن برای مریم صادقی +989122223333")),
        )
        self.assertEqual(self.db.query(Lead).filter(Lead.org_id == "org-1").count(), first)

    def test_a_note_is_stamped_and_a_tag_is_appended(self):
        self.confirm(self.plan("برای «علی رضایی» یادداشت بذار: قرارداد امضا شد"))
        self.confirm(self.plan("برچسب بزن به «علی رضایی» امضا"))
        lead = self.db.get(Lead, "lead-1")
        self.assertIn("قرارداد امضا شد", lead.notes)
        self.assertIn("۱۴", lead.notes)  # Jalali stamp, not a Gregorian one
        self.assertEqual(lead.tags, ["امضا"])

    def test_completing_a_task_writes_on_the_tap(self):
        self.db.add(Task(id="t-1", org_id="org-1", title="تماس با علی", status=TaskStatus.open))
        self.db.add(Task(id="t-2", org_id="org-1", title="ارسال فایل", status=TaskStatus.open))
        self.db.commit()
        out = self.confirm(self.plan("تماس با علی انجام شد"))
        self.assertIn("وظیفه: انجام شد", out)
        self.assertEqual(self.db.get(Task, "t-1").status, TaskStatus.done)
        self.assertEqual(self.db.get(Task, "t-2").status, TaskStatus.open)

    def test_two_equally_named_open_tasks_are_a_refusal_not_a_coin_flip(self):
        self.db.add(Task(id="t-1", org_id="org-1", title="پیگیری علی", status=TaskStatus.open))
        self.db.add(Task(id="t-2", org_id="org-1", title="پیگیری علی", status=TaskStatus.open))
        self.db.commit()
        out = self.confirm(self.plan("پیگیری علی انجام شد"))
        self.assertIn("یکسان نامزدند", out)
        self.assertEqual(self.db.query(Task).filter(Task.status == TaskStatus.done).count(), 0)

    def test_a_draft_describes_the_lead_without_sending_anything(self):
        out = self.run_turn("برای «علی رضایی» پیش‌نویس بنویس")
        self.assertIn("پیش‌نویس برای «علی رضایی»", out)
        self.assertIn("قیمت آخر چند شد؟", out)

    # ── failure behaviour ────────────────────────────────────────────────────

    def test_one_broken_tool_does_not_take_the_whole_turn_down(self):
        def boom(*_a, **_kw):
            raise RuntimeError("boom")

        with patch.dict(at._HANDLERS, {"find_lead": boom}):
            out = self.run_turn("شماره ۰۹۱۲۱۱۱۰۰۰۰ رو پیدا کن و اعضای تیم را بگو")
        self.assertIn("`find_lead` اجرا نشد", out)
        self.assertIn("سارا محمدی", out)

    def test_a_tool_that_writes_then_fails_leaves_no_half_commit(self):
        turn = self.plan("برچسب بزن به «علی رضایی» ویژه")
        with patch.object(at, "add_lead_tag", side_effect=RuntimeError("boom")):
            out = self.confirm(turn)
        self.assertIn("اجرا نشد", out)
        self.assertEqual(self.db.get(Lead, "lead-1").tags, [])

    def test_the_turn_report_names_the_active_org(self):
        self.assertIn("org-1", self.run_turn("اعضای تیم کیان؟"))

    def test_missing_org_scope_is_refused(self):
        with self.assertRaises(ValueError):
            at.run(self.db, org_id="", message="اعضای تیم کیان؟")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
