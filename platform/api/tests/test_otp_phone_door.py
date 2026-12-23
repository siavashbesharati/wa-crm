"""The number a customer types at the OTP door has to be dialable before anything else runs.

A desk number with one digit missing (0919541088 for 09195410188) used to pass both login doors,
get an OtpChallenge row written, and only then be refused by the SMS sender — the customer saw
"شماره موبایل نامعتبر است" with no hint that a digit was missing, and the challenge row was
consumed on the failure path so a retry within the minute hit "کد قبلی هنوز معتبر است".
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.database import Base
from app.models import OtpChallenge, User
from app.routers import auth
from app.services.phone import IR_MOBILE_HINT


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
            auth.request_otp(auth.OtpRequestIn(phone="0919541088"), db=self.db)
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
            auth.request_otp(auth.OtpRequestIn(phone="02188776655"), db=self.db)

    def test_every_way_a_valid_number_is_typed_reaches_the_sender_as_09(self):
        seen: list[str] = []
        self._stub_issue_otp(seen)
        for raw in ("09121234567", "۰۹۱۲۱۲۳۴۵۶۷", "+98 912 123 4567", "00989121234567", "9121234567"):
            auth.request_otp(auth.OtpRequestIn(phone=raw), db=self.db)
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

        auth.request_otp(auth.OtpRequestIn(phone="09129998877"), db=self.db)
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


if __name__ == "__main__":
    unittest.main()
