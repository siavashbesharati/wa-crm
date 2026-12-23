"""Deleting a business from /super — the one admin action that cannot be undone.

Two properties are worth a test each: the erasure reaches every table the business ever wrote
to, and it stops there (people, plans and the desktop allowlist belong to the platform, not to a
single customer). The third thing that matters is the order tables are emptied in, and SQLite
would never complain about it — the test below reads the foreign keys off the metadata instead,
because a RESTRICT on the far side of that ordering only exists on the real database.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.database import Base
from app.models import (
    AiEvent,
    AiPolicy,
    AuditEvent,
    BaleAuthState,
    Campaign,
    CampaignSend,
    ChannelAccount,
    CoachMessage,
    ConnectorSession,
    CrmIndexChunk,
    DivarAuthState,
    KnowledgeChunk,
    KnowledgeDoc,
    Lead,
    LeadAccountLink,
    Licence,
    Membership,
    Message,
    OrgCoachProfile,
    Organization,
    OutboundJob,
    Payment,
    Sprint,
    SupportMessage,
    SupportTicket,
    Task,
    TaskAttachment,
    TaskComment,
    TaskHistory,
    User,
    WaAuthState,
)
from app.plans import ensure_default_plans
from app.routers import admin

# Every table with an org_id column — the set app/routers/admin.py:_org_tables() must find.
_ORG_TABLES = (
    "ai_events",
    "ai_policies",
    "audit_events",
    "campaign_sends",
    "campaigns",
    "channel_accounts",
    "coach_messages",
    "connector_sessions",
    "crm_index_chunks",
    "knowledge_chunks",
    "knowledge_docs",
    "lead_account_links",
    "leads",
    "memberships",
    "messages",
    "org_coach_profiles",
    "outbound_jobs",
    "payments",
    "sprints",
    "support_tickets",
    "task_attachments",
    "task_comments",
    "task_history",
    "tasks",
)

# Rows that hang off an account or a ticket instead of an org_id column.
_CHILD_TABLES = (
    ("wa_auth_states", "channel_accounts", "account_id"),
    ("divar_auth_states", "channel_accounts", "account_id"),
    ("bale_auth_states", "channel_accounts", "account_id"),
    ("support_messages", "support_tickets", "ticket_id"),
)


class TestBusinessDelete(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.db = Session(self.engine)
        ensure_default_plans(self.db)
        self.db.add(User(id="u-admin", phone="09120000000", display_name="پشتیبانی"))
        self.db.flush()
        # A row in `users`, because the trail points at it: the real operator is a person too.
        self.auth = SimpleNamespace(user=SimpleNamespace(id="u-admin"))

        self.db.add(User(id="u-owner", phone="09120674032", display_name="مریم"))
        self.db.add(Licence(phone="09120674032", holder="مریم", plan="growth"))
        self.db.flush()
        self._seed_business("org-1", "فروشگاه گل")
        self._seed_business("org-2", "کلینیک نور")
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _save(self, *rows) -> None:
        """One flush per row group, so the fixture cannot insert a child before its parent.

        Rows linked by a hand-set id rather than a relationship give SQLAlchemy no dependency
        edge to sort on, and the order it then picks is set iteration — invisible on SQLite,
        a foreign key violation on the real database.
        """
        self.db.add_all(rows)
        self.db.flush()

    def _seed_business(self, org_id: str, name: str) -> None:
        self._save(Organization(id=org_id, name=name, plan="growth"))
        account = ChannelAccount(id=f"{org_id}-wa", org_id=org_id, label="واتساپ")
        self._save(account)
        lead = Lead(id=f"{org_id}-lead", org_id=org_id, name="مشتری")
        self._save(lead)
        sprint = Sprint(id=f"{org_id}-sprint", org_id=org_id, title="هفته ۱")
        self._save(sprint)
        doc = KnowledgeDoc(id=f"{org_id}-doc", org_id=org_id, title="دستورالعمل")
        self._save(doc)
        ticket = SupportTicket(id=f"{org_id}-ticket", org_id=org_id, user_id="u-owner", subject="سؤال")
        self._save(ticket)
        task = Task(id=f"{org_id}-task", org_id=org_id, title="پیگیری", sprint_id=sprint.id, lead_id=lead.id)
        campaign = Campaign(id=f"{org_id}-camp", org_id=org_id, name="تخفیف", channel_account_id=account.id)
        self._save(task, campaign)
        self._save(
            Membership(id=f"{org_id}-mem", org_id=org_id, user_id="u-owner", role="owner"),
            WaAuthState(account_id=account.id),
            DivarAuthState(account_id=account.id),
            BaleAuthState(account_id=account.id),
            ConnectorSession(org_id=org_id, account_id=account.id, device_id="d1"),
        )
        self._save(
            Message(org_id=org_id, account_id=account.id, lead_id=lead.id, direction="inbound"),
            LeadAccountLink(org_id=org_id, lead_id=lead.id, account_id=account.id),
            OutboundJob(org_id=org_id, account_id=account.id, lead_id=lead.id),
            CrmIndexChunk(org_id=org_id, entity_type="lead", entity_id=lead.id),
            KnowledgeChunk(org_id=org_id, doc_id=doc.id, content="متن"),
        )
        self._save(
            TaskComment(org_id=org_id, task_id=task.id, author_id="u-owner", body="خبر"),
            TaskAttachment(org_id=org_id, task_id=task.id, name="f.pdf"),
            TaskHistory(org_id=org_id, task_id=task.id, actor_id="u-owner", field="status"),
            CampaignSend(org_id=org_id, campaign_id=campaign.id, lead_id=lead.id),
            SupportMessage(ticket_id=ticket.id, user_id="u-owner", body="پاسخ"),
        )
        self._save(
            Payment(org_id=org_id, user_id="u-owner", amount_irr=1000),
            AiPolicy(org_id=org_id),
            AiEvent(org_id=org_id, event_type="reply"),
            CoachMessage(org_id=org_id, user_id="u-owner"),
            OrgCoachProfile(org_id=org_id),
            AuditEvent(org_id=org_id, event_type="ai.reply", message="تولید پاسخ"),
        )

    def left_behind(self, org_id: str) -> dict[str, int]:
        """What a delete would still have to be forgiven for, table by table."""
        found = {}
        for table in _ORG_TABLES:
            n = int(
                self.db.execute(
                    text(f"select count(*) from {table} where org_id = :org"), {"org": org_id}  # noqa: S608
                ).scalar_one()
            )
            if n:
                found[table] = n
        for table, parent, key in _CHILD_TABLES:
            n = int(
                self.db.execute(
                    text(
                        f"select count(*) from {table} where {key} in"  # noqa: S608 - fixed names
                        f" (select id from {parent} where org_id = :org)"
                    ),
                    {"org": org_id},
                ).scalar_one()
            )
            if n:
                found[table] = n
        return found

    def count(self, table: str) -> int:
        return int(self.db.execute(text(f"select count(*) from {table}")).scalar_one())  # noqa: S608

    def delete(self, org_id: str, confirm: str):
        return admin.delete_business(org_id, admin.BusinessDeleteIn(confirm=confirm), db=self.db, auth=self.auth)

    def test_a_name_that_is_not_the_business_deletes_nothing(self):
        with self.assertRaises(HTTPException) as caught:
            self.delete("org-1", "فروشگاه")
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("فروشگاه گل", caught.exception.detail)
        self.assertIsNotNone(self.db.get(Organization, "org-1"))
        self.assertGreater(self.left_behind("org-1")["tasks"], 0)

    def test_a_missing_body_is_refused_the_same_way(self):
        with self.assertRaises(HTTPException) as caught:
            admin.delete_business("org-1", None, db=self.db, auth=self.auth)
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIsNotNone(self.db.get(Organization, "org-1"))

    def test_a_business_that_is_not_there_says_so(self):
        with self.assertRaises(HTTPException) as caught:
            self.delete("org-nope", "هیچ")
        self.assertEqual(caught.exception.status_code, 404)

    def test_every_row_the_business_ever_wrote_is_gone(self):
        before = self.left_behind("org-1")
        self.assertGreaterEqual(
            len(before), len(_ORG_TABLES) + len(_CHILD_TABLES), f"the fixture misses {sorted(before)}"
        )

        out = self.delete("org-1", "فروشگاه گل")

        self.assertEqual(out["name"], "فروشگاه گل")
        self.assertEqual(out["rows"], sum(before.values()) + 1)  # +1: the organizations row itself
        self.assertEqual(out["counts"], {**before, "organizations": 1})
        self.assertIsNone(self.db.get(Organization, "org-1"))
        self.assertEqual(self.left_behind("org-1"), {}, "rows survived the delete")

    def test_the_other_customer_is_untouched(self):
        before = self.left_behind("org-2")
        self.delete("org-1", "فروشگاه گل")
        self.assertEqual(self.left_behind("org-2"), before)
        self.assertIsNotNone(self.db.get(Organization, "org-2"))

    def test_people_plans_and_the_allowlist_outlive_a_business(self):
        self.delete("org-1", "فروشگاه گل")
        self.assertIsNotNone(self.db.get(User, "u-owner"))
        self.assertEqual(self.count("licences"), 1)
        self.assertGreater(self.count("pricing_plans"), 0)

    def test_the_trail_keeps_the_shape_of_what_was_erased(self):
        """The org row is gone, so this entry is the only record of what the business was called."""
        self.delete("org-1", "فروشگاه گل")
        row = self.db.query(AuditEvent).filter(AuditEvent.event_type == "business.delete").one()
        self.assertIsNone(row.org_id, "a trail row pointing at a deleted business could not be inserted")
        self.assertEqual(row.user_id, "u-admin")
        self.assertEqual(row.meta["name"], "فروشگاه گل")
        self.assertEqual(row.meta["plan"], "growth")
        self.assertEqual(row.meta["owner_phone"], "09120674032")
        self.assertEqual(row.meta["counts"]["messages"], 1)
        self.assertIn("حذف کسب‌وکار", row.message)

    def test_nothing_is_recorded_when_the_delete_refuses(self):
        with self.assertRaises(HTTPException):
            self.delete("org-1", "غلط")
        self.assertEqual(self.db.query(AuditEvent).filter(AuditEvent.event_type == "business.delete").count(), 0)

    def test_the_order_never_deletes_a_parent_before_its_child(self):
        """The list used to be hand-written, and put sprints before the tasks that point at them.
        Nothing in a SQLite test notices; a RESTRICT constraint in production does."""
        index = {name: i for i, (name, _cond) in enumerate(admin._owned_tables())}
        for table in Base.metadata.sorted_tables:
            if table.name not in index:
                continue
            for fk in table.foreign_keys:
                parent = fk.column.table.name
                if parent != table.name and parent in index:
                    self.assertLess(
                        index[table.name],
                        index[parent],
                        f"{table.name} would be deleted after {parent}, which it points at",
                    )

    def test_the_derived_list_covers_the_org_tables_and_their_children(self):
        self.assertEqual(
            {name for name, _cond in admin._owned_tables()},
            set(_ORG_TABLES) | {name for name, _parent, _key in _CHILD_TABLES},
        )

    def test_a_state_row_is_reached_through_the_account_it_belongs_to(self):
        """These four have no org_id, so the naive sweep leaves them — and Postgres then refuses
        the account row they point at, which is the whole deletion failing."""
        conditions = dict(admin._owned_tables())
        for name, parent, key in _CHILD_TABLES:
            self.assertIn(key, conditions[name])
            self.assertIn(parent, conditions[name])


if __name__ == "__main__":
    unittest.main()
