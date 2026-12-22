from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from app.services import jalali

# Tuesday 14 Tir 1405, 08:00 in Tehran.
NOW_UTC = datetime(2026, 7, 14, 4, 30)


class TestJalaliParser(unittest.TestCase):
    def resolve(self, text: str) -> datetime | None:
        return jalali.resolve_datetime_fa(text, now=NOW_UTC)

    def test_tomorrow_morning_becomes_utc(self):
        # 09:00 is stored naive UTC; Tehran is +3:30 and has no DST.
        self.assertEqual(self.resolve("فردا ساعت ۸ صبح"), datetime(2026, 7, 15, 4, 30))

    def test_evening_and_bare_times_use_the_tehran_clock(self):
        self.assertEqual(self.resolve("امشب ساعت ۹"), datetime(2026, 7, 14, 17, 30))
        self.assertEqual(self.resolve("ساعت ۱۰"), datetime(2026, 7, 14, 6, 30))

    def test_a_time_already_past_rolls_to_tomorrow(self):
        self.assertEqual(self.resolve("ساعت ۶ صبح"), datetime(2026, 7, 15, 2, 30))

    def test_half_hours_and_colon_forms(self):
        self.assertEqual(self.resolve("فردا ساعت ۹ و نیم صبح"), datetime(2026, 7, 15, 6, 0))
        self.assertEqual(self.resolve("فردا ۱۴:۳۰"), datetime(2026, 7, 15, 11, 0))

    def test_relative_offsets_need_no_calendar(self):
        self.assertEqual(self.resolve("۲ ساعت دیگه"), NOW_UTC + timedelta(hours=2))
        self.assertEqual(self.resolve("بعد از ۴۵ دقیقه"), NOW_UTC + timedelta(minutes=45))
        self.assertEqual(self.resolve("۳ روز بعد"), NOW_UTC + timedelta(days=3))

    def test_weekday_names_count_forward(self):
        tehran = jalali.to_tehran(NOW_UTC)
        today = jalali.WEEKDAYS[(tehran.weekday() + 2) % 7]
        tomorrow = jalali.WEEKDAYS[((tehran.weekday() + 2) % 7 + 1) % 7]
        self.assertEqual(self.resolve(f"{tomorrow} ساعت ۱۰"), datetime(2026, 7, 15, 6, 30))
        # Same weekday, hour already gone: the coming week, not an hour ago.
        self.assertEqual(self.resolve(f"{today} ساعت ۷ صبح"), datetime(2026, 7, 21, 3, 30))

    def test_numeric_jalali_dates_are_validated_not_guessed(self):
        # 1405-10-12 is 2027-01-02, still ahead of a Tir-1405 today.
        self.assertEqual(self.resolve("۱۴۰۵/۱۰/۱۲ ساعت ۱۰"), datetime(2027, 1, 2, 6, 30))
        self.assertIsNone(self.resolve("۱۴۰۵/۱۳/۰۱ ساعت ۱۰"))
        self.assertIsNone(self.resolve("۱۴۰۵/۰۴/۳۲"))

    def test_month_names_roll_into_next_year_when_already_past(self):
        due = self.resolve("۲۰ تیر ساعت ۱۰")
        self.assertIsNotNone(due)
        self.assertGreater(due, NOW_UTC)

    def test_no_temporal_signal_returns_none(self):
        for phrase in ("سلام", "قیمت metrage چنده", "چطوری؟", ""):
            self.assertIsNone(self.resolve(phrase), phrase)

    def test_persian_digits_zwnj_and_latin_digits_are_all_accepted(self):
        self.assertEqual(self.resolve("فردا به‌ساعت ۸ صبح"), self.resolve("فردا ساعت 8 صبح"))
        self.assertEqual(self.resolve("فردا ساعت ۸ صبح"), self.resolve("فردا ساعت 8 صبح"))

    def test_has_schedule_matches_what_resolves(self):
        self.assertTrue(jalali.has_schedule("فردا ساعت ۸ به علی زنگ بزن"))
        self.assertFalse(jalali.has_schedule("ممنون، خوبم"))

    def test_stamp_labels_back_in_jalali(self):
        stamp = jalali.jalali_stamp(datetime(2026, 7, 15, 4, 30))
        self.assertEqual(stamp, "۱۴۰۵-۰۴-۲۴ ۰۸:۰۰ (چهارشنبه)")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
