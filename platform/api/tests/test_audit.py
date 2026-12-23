from __future__ import annotations

import json
import unittest
from datetime import datetime
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import AuditEvent, Licence, PlatformSetting, PricingPlan, User
from app.plans import ensure_default_plans
from app.routers import admin
from app.services import audit


class TestAuditWriter(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine, tables=[AuditEvent.__table__])
        self.db = Session(self.engine)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_a_platform_action_has_no_org_and_survives_commit(self):
        audit.record(self.db, "licence.update", user_id="admin", message="revoke", commit=True)
        row = self.db.query(AuditEvent).one()
        self.assertIsNone(row.org_id)
        self.assertEqual(row.user_id, "admin")

    def test_event_type_and_message_are_clipped_to_the_column(self):
        audit.record(self.db, "x" * 200, message="y" * 2000)
        self.db.commit()
        row = self.db.query(AuditEvent).one()
        self.assertEqual(len(row.event_type), audit.EVENT_MAX)
        self.assertEqual(len(row.message), audit.MESSAGE_MAX)

    def test_a_blank_event_type_is_still_findable(self):
        audit.record(self.db, "   ")
        self.db.commit()
        self.assertEqual(self.db.query(AuditEvent).one().event_type, "unknown")

    def test_diff_keeps_only_what_changed(self):
        changed = audit.diff({"plan": "growth", "status": "active"}, {"plan": "scale", "status": "active"})
        self.assertEqual(changed, {"plan": {"from": "growth", "to": "scale"}})

    def test_diff_output_is_json_safe(self):
        changed = audit.diff(
            {"expires_at": datetime(2026, 1, 31, 10, 30), "prompt": "a" * 400},
            {"expires_at": datetime(2027, 1, 31, 10, 30), "prompt": "b" * 400},
        )
        self.assertEqual(changed["expires_at"]["from"], "2026-01-31 10:30")
        self.assertTrue(changed["prompt"]["to"].endswith("…"))
        json.dumps(changed)


class TestSuperRoutesWriteAudit(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=self.engine,
            tables=[
                AuditEvent.__table__,
                Licence.__table__,
                PricingPlan.__table__,
                PlatformSetting.__table__,
                User.__table__,
            ],
        )
        self.db = Session(self.engine)
        ensure_default_plans(self.db)
        self.db.add(User(id="admin-1", phone="09120000000", display_name="مالک"))
        self.auth = SimpleNamespace(user=SimpleNamespace(id="admin-1"))
        self.licence = Licence(phone="09120674032", holder="مریم", plan="growth")
        self.db.add(self.licence)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def events(self):
        return self.db.query(AuditEvent).order_by(AuditEvent.created_at.desc()).all()

    def test_revoking_a_licence_records_who_and_what(self):
        admin.admin_patch_licence(
            self.licence.id,
            admin.LicencePatchIn(status="revoked", note="فروخته شد"),
            db=self.db,
            auth=self.auth,
        )
        row = self.events()[0]
        self.assertEqual(row.event_type, "licence.update")
        self.assertIsNone(row.org_id)
        self.assertEqual(row.user_id, "admin-1")
        self.assertEqual(row.meta["changes"]["status"], {"from": "active", "to": "revoked"})
        self.assertIn("لغو دسترسی", row.message)

    def test_a_patch_that_changes_nothing_writes_no_trail(self):
        # holder="" would be a real change (it clears مریم); note="" is already its value.
        admin.admin_patch_licence(
            self.licence.id, admin.LicencePatchIn(note=""), db=self.db, auth=self.auth
        )
        self.assertEqual(self.events(), [])

    def test_the_trail_names_the_number_it_changed(self):
        """The number is the subject of the ruling, not a secret: an operator reading the trail
        later must see which customer lost access. Only keys ever needed masking."""
        admin.admin_patch_licence(
            self.licence.id, admin.LicencePatchIn(status="revoked"), db=self.db, auth=self.auth
        )
        row = self.events()[0]
        blob = json.dumps(row.meta) + row.message
        self.assertIn("09120674032", blob)
        self.assertEqual(row.meta["changes"]["status"], {"from": "active", "to": "revoked"})

    def test_issuing_a_licence_records_it(self):
        admin.admin_create_licence(
            admin.LicenceIn(phone="09351112233", holder="رضا", plan="growth", months=6), db=self.db, auth=self.auth
        )
        row = self.events()[0]
        self.assertEqual(row.event_type, "licence.issue")
        self.assertEqual(row.meta["plan"], "growth")
        self.assertIsNotNone(row.meta["expires_at"])

    def test_ai_defaults_record_the_change_but_never_the_secret(self):
        admin.put_ai_defaults(
            admin.AiDefaultsIn(api_key="sk-should-not-be-logged", model="gpt-4o"),
            db=self.db,
            auth=self.auth,
        )
        row = self.events()[0]
        self.assertEqual(row.event_type, "ai.defaults.update")
        self.assertEqual(row.meta["secrets_replaced"], ["api_key"])
        self.assertEqual(row.meta["changes"]["model"]["to"], "gpt-4o")
        self.assertNotIn("sk-should-not-be-logged", json.dumps(row.meta))

    def test_the_trail_reads_back_newest_first_and_filters_by_prefix(self):
        admin.admin_patch_licence(
            self.licence.id, admin.LicencePatchIn(status="revoked"), db=self.db, auth=self.auth
        )
        audit.record(self.db, "admin.login", user_id="admin-1", commit=True)
        everything = admin.admin_audit(limit=10, event_type="", org_id="", db=self.db, _auth=self.auth)
        self.assertEqual([e["event_type"] for e in everything["events"]], ["admin.login", "licence.update"])
        only_licences = admin.admin_audit(
            limit=10, event_type="licence", org_id="", db=self.db, _auth=self.auth
        )
        self.assertEqual(only_licences["count"], 1)
        self.assertEqual(only_licences["events"][0]["actor"], "مالک")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
