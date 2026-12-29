"""Two promises the OTP login owes a phone number: it is checkable, and it is never refused.

Checkable first. A desk number with one digit missing (0919541088 for 09195410188) used to pass
both login doors, get an OtpChallenge row written, and only then be refused by the SMS sender —
the customer saw "شماره موبایل نامعتبر است" with no hint that a digit was missing, and that row
was consumed on the failure path, so the retry right after hit "کد قبلی هنوز معتبر است".

Then never refused: an SMS code that arrived proves the number, so login upserts. A row in `users`
with no membership — the residue of a signup interrupted between the OTP and the wizard, which is
what two of the three production numbers actually were — answered 404 forever.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.database import Base
from app.models import MemberRole, Membership, Organization, OtpChallenge, User
from app.plans import ensure_default_plans
from app.routers import auth
from app.services.phone import IR_MOBILE_HINT


class _NoRequest:
    """request_otp reads only the caller address, and a unit test has no socket to read it from."""

    headers: dict[str, str] = {}
    client = None


NO_REQUEST = _NoRequest()


class TestOtpPhoneDoor(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.db = Session(self.engine)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def count(self, table: str) -> int:
        return int(self.db.execute(text(f"select count(*) from {table}")).scalar_one())  # noqa: S608

    def test_a_number_missing_a_digit_is_refused_before_any_challenge_exists(self):
        with self.assertRaises(HTTPException) as caught:
            auth.request_otp(auth.OtpRequestIn(phone="0919541088"), request=NO_REQUEST, db=self.db)
        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(caught.exception.detail, IR_MOBILE_HINT)
        self.assertIn("۰۹۱۲۱۲۳۴۵۶۷", caught.exception.detail, "the message has to show the shape")
        self.assertEqual(self.count("otp_challenges"), 0, "a number that can never be sent must not cost a row")
        self.assertEqual(self.count("users"), 0)

    def test_verify_refuses_the_same_number_instead_of_testing_a_code_against_it(self):
        with self.assertRaises(HTTPException) as caught:
            auth.verify_otp(auth.OtpVerifyIn(phone="0919541088", code="123456"), db=self.db)
        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(self.count("otp_challenges"), 0)

    def test_a_landline_is_not_a_login(self):
        with self.assertRaises(HTTPException):
            auth.request_otp(auth.OtpRequestIn(phone="02188776655"), request=NO_REQUEST, db=self.db)

    def test_every_way_a_valid_number_is_typed_reaches_the_sender_as_09(self):
        seen: list[str] = []
        self._stub_issue_otp(seen)
        for raw in ("09121234567", "۰۹۱۲۱۲۳۴۵۶۷", "+98 912 123 4567", "00989121234567", "9121234567"):
            auth.request_otp(auth.OtpRequestIn(phone=raw), request=NO_REQUEST, db=self.db)
        self.assertEqual(seen, ["09121234567"] * 5)

    def _stub_issue_otp(self, seen: list[str]) -> None:
        """Send nothing: this test is about which string the door hands over, not about sms.ir.

        The new-number half lives in verify_otp — a number nobody has used yet creates the draft
        business and the owner user, which is what signup is for.
        """
        original = auth.issue_otp
        auth.issue_otp = lambda db, phone, **_kw: seen.append(phone)
        self.addCleanup(lambda: setattr(auth, "issue_otp", original))

    def test_an_unknown_but_valid_number_signs_up_instead_of_being_turned_away(self):
        original = auth.issue_otp
        auth.issue_otp = lambda *a, **kw: None
        self.addCleanup(lambda: setattr(auth, "issue_otp", original))

        auth.request_otp(auth.OtpRequestIn(phone="09129998877"), request=NO_REQUEST, db=self.db)
        self.db.add(
            OtpChallenge(
                phone="09129998877",
                code="654321",
                expires_at=datetime.utcnow() + timedelta(minutes=5),
            )
        )
        self.db.flush()

        out = auth.verify_otp(auth.OtpVerifyIn(phone="09129998877", code="654321"), db=self.db)
        self.assertTrue(out.is_new, "a first-time number is a signup, not an error")
        self.assertEqual(out.onboarding_step, "profile")
        self.assertEqual(self.count("users"), 1)
        self.assertEqual(self.db.get(User, out.user_id).phone, "09129998877")


class TestOtpLoginIsAnUpsert(unittest.TestCase):
    """A verified phone is a customer. Login must never answer "this number has no business".

    Production had exactly this shape twice: rows in `users` with no membership — the residue of a
    signup interrupted between the OTP and the wizard — and every login attempt on them was a 404.
    """

    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.db = Session(self.engine)
        ensure_default_plans(self.db)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def login(self, phone: str, code: str = "111222"):
        self.db.add(
            OtpChallenge(
                phone=phone,
                code=code,
                expires_at=datetime.utcnow() + timedelta(minutes=5),
            )
        )
        self.db.flush()
        return auth.verify_otp(auth.OtpVerifyIn(phone=phone, code=code), db=self.db)

    def businesses(self, user_id: str) -> list[str]:
        rows = (
            self.db.query(Membership)
            .filter(Membership.user_id == user_id)
            .order_by(Membership.created_at.asc())
            .all()
        )
        return [m.org_id for m in rows]

    def test_a_user_with_no_business_gets_one_instead_of_a_404(self):
        stranded = User(id="u-stranded", phone="09195410188", display_name="سیاوش")
        self.db.add(stranded)
        self.db.flush()

        out = self.login("09195410188")

        self.assertTrue(out.is_new, "finishing an interrupted signup is still a signup")
        self.assertEqual(out.user_id, "u-stranded")
        self.assertEqual(out.onboarding_step, "profile")
        self.assertEqual(self.count("users"), 1, "the number keeps its one user row")
        org = self.db.get(Organization, out.org_id)
        self.assertIsNotNone(org)
        membership = self.db.query(Membership).filter(Membership.user_id == "u-stranded").one()
        self.assertEqual(membership.role, MemberRole.owner)
        self.assertEqual(membership.org_id, org.id)

    def test_logging_in_again_does_not_leave_a_second_business_behind(self):
        self.db.add(User(id="u-stranded", phone="09195410188"))
        self.db.flush()
        first = self.login("09195410188")
        second = self.login("09195410188", code="333444")

        self.assertTrue(first.is_new)
        self.assertFalse(second.is_new, "the second login is a login, not another signup")
        self.assertEqual(second.org_id, first.org_id)
        self.assertEqual(self.businesses("u-stranded"), [first.org_id])

    def test_an_existing_business_is_entered_not_replaced(self):
        user, org, _membership = _business(self.db, "u-owner", "09121234567", "گل‌فروشیه")
        out = self.login("09121234567")

        self.assertEqual(out.org_id, org.id)
        self.assertEqual(out.user_id, user.id)
        self.assertFalse(out.is_new)
        self.assertEqual(self.businesses(user.id), [org.id])

    def test_a_membership_whose_business_is_gone_starts_a_new_one(self):
        _user, org, _m = _business(self.db, "u-x", "09121234567", "قدیمی")
        dead_org = org.id
        # Raw delete, with the session emptied first: an ORM delete nullifies the membership's
        # org_id instead of leaving the orphan behind, and a tracked instance would hide the gap
        # from db.get() — the state being tested is a row that simply is not there.
        self.db.expunge_all()
        self.db.execute(text("delete from organizations where id = :id"), {"id": dead_org})
        self.db.flush()

        out = self.login("09121234567")

        self.assertTrue(out.is_new)
        self.assertNotEqual(out.org_id, dead_org)
        self.assertIsNotNone(self.db.get(Organization, out.org_id))

    def test_a_suspended_business_still_refuses(self):
        _user, org, _m = _business(self.db, "u-y", "09121234567", "معلق")
        org.status = "suspended"
        self.db.add(org)
        self.db.flush()

        with self.assertRaises(HTTPException) as caught:
            self.login("09121234567")
        self.assertEqual(caught.exception.status_code, 403)

    def test_the_platform_admin_is_still_sent_to_super(self):
        self.db.add(User(id="u-admin", phone="09121234567", is_platform_admin=True))
        self.db.flush()

        with self.assertRaises(HTTPException) as caught:
            self.login("09121234567")
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("/super", caught.exception.detail)
        self.assertEqual(self.count("organizations"), 0)

    def count(self, table: str) -> int:
        return int(self.db.execute(text(f"select count(*) from {table}")).scalar_one())  # noqa: S608


def _business(db: Session, user_id: str, phone: str, name: str) -> tuple[User, Organization, Membership]:
    """A finished business, written parent-first (see _create_business_for_user)."""
    user = User(id=user_id, phone=phone)
    db.add(user)
    db.flush()
    org = Organization(id=f"{user_id}-org", name=name, plan="starter", status="active")
    db.add(org)
    db.flush()
    membership = Membership(org_id=org.id, user_id=user.id, role=MemberRole.owner)
    db.add(membership)
    db.flush()
    return user, org, membership


if __name__ == "__main__":
    unittest.main()
