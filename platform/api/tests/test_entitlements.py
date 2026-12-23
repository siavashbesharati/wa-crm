from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from types import SimpleNamespace
from unittest.mock import patch

from app.database import Base
from app.models import AuditEvent, Licence, PlatformSetting, PricingPlan, User
from app.plans import ensure_default_plans
from app.routers import admin
from app.routers.router import RouterSessionCheckIn, router_session_check
from app.services import entitlements
from app.services.phone import normalize_phone_for_storage


def allow(
    db: Session,
    phone: str,
    *,
    plan: str = "scale",
    status: str = "active",
    expires_at: datetime | None = None,
    last_seen: datetime | None = None,
    install_id: str = "",
) -> Licence:
    """Write an allowlist row the way /super does it: a number and a plan, nothing else."""
    row = Licence(
        holder="",
        plan=plan,
        status=status,
        phone=normalize_phone_for_storage(phone),
        expires_at=expires_at,
        install_id=install_id,
        llm_calls=0,
        note="",
        last_seen_at=last_seen,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


class AllowlistTestCase(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine, tables=[Licence.__table__, PricingPlan.__table__])
        self.db = Session(engine)
        ensure_default_plans(self.db)

    def tearDown(self):
        self.db.close()


class TestPhoneAllowlist(AllowlistTestCase):
    """The rule: a number is valid while any active, unexpired row holds it."""

    def test_a_number_that_was_never_issued_is_invalid(self):
        out = entitlements.check(self.db, "09120000000")
        self.assertFalse(out["valid"])
        self.assertEqual(out["reason"], entitlements.REASON_UNKNOWN)
        self.assertEqual(out["plan"], "")
        self.assertIn("پشتیبانی", out["detail"])

    def test_a_revoked_number_is_invalid_and_says_why(self):
        row = allow(self.db, "09120674032")
        self.assertTrue(entitlements.check(self.db, "09120674032")["valid"])
        row.status = "revoked"
        self.db.add(row)
        self.db.commit()
        out = entitlements.check(self.db, "09120674032")
        self.assertFalse(out["valid"])
        self.assertEqual(out["reason"], entitlements.REASON_REVOKED)

    def test_an_expired_number_is_invalid(self):
        allow(self.db, "09120674032", expires_at=datetime.utcnow() - timedelta(days=1))
        out = entitlements.check(self.db, "09120674032")
        self.assertFalse(out["valid"])
        self.assertEqual(out["reason"], entitlements.REASON_EXPIRED)

    def test_a_revoked_row_seen_later_does_not_hide_a_renewal(self):
        """The old gate took the most recently seen row, so a renewal lost to its own revocation."""
        stale_seen = datetime.utcnow()
        stale = allow(self.db, "09120674032", status="revoked", last_seen=stale_seen)
        fresh = allow(
            self.db,
            "09120674032",
            plan="growth",
            last_seen=datetime.utcnow() - timedelta(days=2),
        )
        out = entitlements.check(self.db, "09120674032")
        self.assertTrue(out["valid"])
        self.assertEqual(out["plan"], "growth")
        self.assertIsNone(out["expires_at"])
        # The liveness stamp goes to the row that answered, not to the revoked one.
        self.assertIsNotNone(self.db.get(Licence, fresh.id).last_seen_at)
        self.assertEqual(self.db.get(Licence, stale.id).last_seen_at, stale_seen)

    def test_another_spelling_of_the_number_is_the_same_holder(self):
        allow(self.db, "09120674032")
        self.assertTrue(entitlements.check(self.db, "+98 912 067 4032")["valid"])
        self.assertTrue(entitlements.check(self.db, "۰۹۱۲۰۶۷۴۰۳۲")["valid"])
        self.assertTrue(entitlements.check(self.db, "9120674032")["valid"])

    def test_a_check_stamps_the_install_so_super_sees_which_copy_is_live(self):
        row = allow(self.db, "09120674032")
        out = entitlements.check(self.db, "09120674032", "inst-bbbb")
        held = self.db.get(Licence, row.id)
        self.assertTrue(out["valid"])
        self.assertEqual(held.install_id, "inst-bbbb")
        self.assertIsNotNone(held.last_seen_at)
        seen = held.last_seen_at

        # A second install never steals the binding of a licence that already has one.
        entitlements.check(self.db, "09120674032", "inst-cccc")
        held = self.db.get(Licence, row.id)
        self.assertEqual(held.install_id, "inst-bbbb")
        self.assertGreaterEqual(held.last_seen_at, seen)

    def test_an_empty_phone_is_unknown_rather_than_an_error(self):
        self.assertEqual(entitlements.check(self.db, "")["reason"], entitlements.REASON_UNKNOWN)

    def test_the_gate_and_the_banner_never_disagree(self):
        """One row decides both: AI cannot stay on while the banner says revoked."""
        allow(self.db, "09120674032")
        allow(self.db, "09121111111", status="revoked")
        enforced = SimpleNamespace(licence_enforced=True)
        with patch.object(entitlements, "get_settings", lambda: enforced):
            for phone in ("09120674032", "09121111111", "09120000000"):
                valid = entitlements.check(self.db, phone)["valid"]
                if valid:
                    self.assertIsNotNone(entitlements.guard_llm(self.db, phone))
                else:
                    with self.assertRaises(HTTPException):
                        entitlements.guard_llm(self.db, phone)


class TestRouterSessionCheckEndpoint(AllowlistTestCase):
    def test_the_endpoint_answers_for_the_phone_the_token_proves(self):
        row = allow(self.db, "09120674032")
        out = router_session_check(
            RouterSessionCheckIn(install_id="inst-aaaa"), SimpleNamespace(phone="09120674032"), self.db
        )
        self.assertTrue(out["valid"])
        self.assertEqual(out["phone"], "09120674032")
        self.assertEqual(self.db.get(Licence, row.id).install_id, "inst-aaaa")
        self.assertIn("T", out["server_time"])

    def test_a_stranger_number_gets_a_200_with_valid_false(self):
        out = router_session_check(
            RouterSessionCheckIn(), SimpleNamespace(phone="09120000000"), self.db
        )
        self.assertFalse(out["valid"])
        self.assertEqual(out["reason"], entitlements.REASON_UNKNOWN)


class TestLlmGate(AllowlistTestCase):
    def _flags(self, enforced: bool):
        return SimpleNamespace(licence_enforced=enforced)

    def test_the_gate_is_inert_until_entitlements_are_enforced(self):
        with patch.object(entitlements, "get_settings", lambda: self._flags(False)):
            self.assertIsNone(entitlements.guard_llm(self.db, "09120674032"))

    def test_enforced_gate_needs_a_live_row_on_the_same_phone(self):
        with patch.object(entitlements, "get_settings", lambda: self._flags(True)):
            with self.assertRaises(HTTPException) as missing:
                entitlements.guard_llm(self.db, "09120674032")
            self.assertEqual(missing.exception.status_code, 403)

            row = allow(self.db, "09120674032")
            self.assertEqual(entitlements.guard_llm(self.db, "09120674032").id, row.id)
            self.assertEqual(entitlements.guard_llm(self.db, "+98 912 067 4032").id, row.id)
            self.assertEqual(self.db.get(Licence, row.id).llm_calls, 2)

            with self.assertRaises(HTTPException):
                entitlements.guard_llm(self.db, "09120000000")

            row.status = "revoked"
            self.db.add(row)
            self.db.commit()
            with self.assertRaises(HTTPException) as revoked:
                entitlements.guard_llm(self.db, "09120674032")
            self.assertEqual(revoked.exception.status_code, 403)


class TestOperatorGrant(unittest.TestCase):
    """What the operator does in /super: type a number, and that number is entitled."""

    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=self.engine,
            tables=[
                AuditEvent.__table__,
                Licence.__table__,
                PlatformSetting.__table__,
                PricingPlan.__table__,
                User.__table__,
            ],
        )
        self.db = Session(self.engine)
        ensure_default_plans(self.db)
        self.db.add(User(id="admin-1", phone="09120000000", display_name="مالک"))
        self.db.commit()
        self.auth = SimpleNamespace(user=SimpleNamespace(id="admin-1"))

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_a_number_typed_in_super_entitles_the_desktop_at_once(self):
        out = admin.admin_create_licence(
            admin.LicenceIn(holder="رضا", plan="growth", phone="+98 912 067 4032"),
            db=self.db,
            auth=self.auth,
        )
        self.assertEqual(out["licence"]["phone"], "09120674032")
        self.assertEqual(out["licence"]["holder"], "رضا")
        answer = entitlements.check(self.db, "09120674032")
        self.assertTrue(answer["valid"])
        self.assertEqual(answer["plan"], "growth")

    def test_moving_a_grant_between_numbers_moves_the_entitlement(self):
        created = admin.admin_create_licence(admin.LicenceIn(phone="09120674032"), db=self.db, auth=self.auth)
        admin.admin_patch_licence(
            created["licence"]["id"], admin.LicencePatchIn(phone="09121111111"), db=self.db, auth=self.auth
        )
        self.assertFalse(entitlements.check(self.db, "09120674032")["valid"])
        self.assertTrue(entitlements.check(self.db, "09121111111")["valid"])
        trail = self.db.query(AuditEvent).order_by(AuditEvent.created_at.desc()).first()
        self.assertEqual(trail.meta["changes"]["phone"]["to"], "09121111111")

    def test_a_number_that_is_not_a_number_is_refused(self):
        with self.assertRaises(HTTPException) as bad:
            admin.admin_create_licence(admin.LicenceIn(phone="سلام"), db=self.db, auth=self.auth)
        self.assertEqual(bad.exception.status_code, 400)
        self.assertEqual(self.db.query(Licence).count(), 0)


class TestGrantShape(AllowlistTestCase):
    """`grant` is the only writer of a new row now, so its two knobs must hold."""

    def test_no_months_means_perpetual_because_a_sold_app_is_not_rented(self):
        row = entitlements.grant(self.db, phone="09120674032", holder="رضا", plan="growth")
        self.assertIsNone(row.expires_at)
        self.assertTrue(entitlements.row_out(row)["perpetual"])
        self.assertTrue(entitlements.check(self.db, "09120674032")["valid"])

    def test_months_expire_the_row_and_only_the_row(self):
        row = entitlements.grant(self.db, phone="09120674032", plan="scale", months=6)
        self.assertIsNotNone(row.expires_at)
        self.assertFalse(entitlements.row_out(row)["perpetual"])

    def test_a_plan_that_does_not_exist_is_refused(self):
        with self.assertRaises(HTTPException) as bad:
            entitlements.grant(self.db, phone="09120674032", plan="diamond")
        self.assertEqual(bad.exception.status_code, 400)

    def test_a_zero_month_grant_is_refused_rather_than_making_an_instant_expiry(self):
        with self.assertRaises(HTTPException) as bad:
            entitlements.grant(self.db, phone="09120674032", months=0)
        self.assertEqual(bad.exception.status_code, 400)

    def test_a_number_typed_with_persian_digits_still_entitles(self):
        """`grant` is the only writer now, so it — not the route — has to normalize the number."""
        row = entitlements.grant(self.db, phone="۰۹۱۲ ۸۸۸ ۷۷۶۶", plan="scale")
        self.assertEqual(row.phone, "09128887766")
        self.assertTrue(entitlements.check(self.db, "09128887766")["valid"])

    def test_the_listed_row_carries_the_number_and_never_a_key(self):
        row = entitlements.grant(self.db, phone="09120674032", holder="رضا", plan="starter")
        out = entitlements.row_out(row, self.db)
        self.assertEqual(out["phone"], "09120674032")
        self.assertEqual(out["holder"], "رضا")
        self.assertGreaterEqual(out["seats"], 1)
        self.assertNotIn("key", out)
        self.assertNotIn("activations", out)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
