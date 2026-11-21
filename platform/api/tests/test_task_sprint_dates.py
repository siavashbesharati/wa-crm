from __future__ import annotations

import unittest
from datetime import date, datetime
from types import SimpleNamespace

from fastapi import HTTPException

from app.routers.tasks import _validate_task_dates_in_sprint


class TestTaskSprintDates(unittest.TestCase):
    def setUp(self):
        self.sprint = SimpleNamespace(
            title="اسپرینت جاری",
            starts_on=date(2026, 11, 20),
            ends_on=date(2026, 11, 27),
        )

    def test_accepts_start_and_due_dates_inside_inclusive_range(self):
        _validate_task_dates_in_sprint(
            self.sprint,
            datetime(2026, 11, 20, 12),
            datetime(2026, 11, 27, 12),
        )

    def test_rejects_start_date_outside_sprint(self):
        with self.assertRaises(HTTPException) as raised:
            _validate_task_dates_in_sprint(
                self.sprint,
                datetime(2026, 11, 19, 12),
                None,
            )

        self.assertEqual(raised.exception.status_code, 422)

    def test_rejects_due_date_outside_sprint(self):
        with self.assertRaises(HTTPException) as raised:
            _validate_task_dates_in_sprint(
                self.sprint,
                None,
                datetime(2026, 11, 28, 12),
            )

        self.assertEqual(raised.exception.status_code, 422)

    def test_allows_dates_when_sprint_has_no_date_range(self):
        sprint = SimpleNamespace(title="بدون بازه", starts_on=None, ends_on=None)
        _validate_task_dates_in_sprint(sprint, datetime(2026, 1, 1), datetime(2026, 12, 31))


if __name__ == "__main__":
    unittest.main()
