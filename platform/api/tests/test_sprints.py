from __future__ import annotations

import unittest
from datetime import date
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Sprint, Task
from app.routers.sprints import create_sprint, delete_sprint, patch_sprint
from app.schemas import SprintIn, SprintPatchIn


class TestSprintRoutes(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine, tables=[Sprint.__table__, Task.__table__])
        self.db = Session(self.engine)
        self.auth = SimpleNamespace(org=SimpleNamespace(id="org-1"))
        self.sprint = Sprint(org_id="org-1", title="اسپرینت شماره یک")
        self.db.add(self.sprint)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_patch_updates_sprint_fields_and_rejects_reversed_dates(self):
        updated = patch_sprint(
            self.sprint.id,
            SprintPatchIn(
                title="اسپرینت شماره دو",
                goal="هدف تازه",
                starts_on=date(2026, 11, 20),
                ends_on=date(2026, 11, 27),
            ),
            self.auth,
            self.db,
        )

        self.assertEqual(updated.title, "اسپرینت شماره دو")
        self.assertEqual(updated.goal, "هدف تازه")
        self.assertEqual(updated.starts_on, date(2026, 11, 20))
        self.assertEqual(updated.ends_on, date(2026, 11, 27))

        with self.assertRaises(HTTPException) as raised:
            patch_sprint(
                self.sprint.id,
                SprintPatchIn(starts_on=date(2026, 11, 28)),
                self.auth,
                self.db,
            )
        self.assertEqual(raised.exception.status_code, 422)

    def test_create_rejects_overlapping_dates_and_accepts_adjacent_dates(self):
        self.sprint.starts_on = date(2026, 11, 20)
        self.sprint.ends_on = date(2026, 11, 27)
        self.db.commit()

        with self.assertRaises(HTTPException) as raised:
            create_sprint(
                SprintIn(
                    title="هم‌پوشانی",
                    starts_on=date(2026, 11, 27),
                    ends_on=date(2026, 12, 3),
                ),
                self.auth,
                self.db,
            )
        self.assertEqual(raised.exception.status_code, 409)

        adjacent = create_sprint(
            SprintIn(
                title="بعدی",
                starts_on=date(2026, 11, 28),
                ends_on=date(2026, 12, 3),
            ),
            self.auth,
            self.db,
        )
        self.assertEqual(adjacent.title, "بعدی")

    def test_create_rejects_incomplete_date_range(self):
        with self.assertRaises(HTTPException) as raised:
            create_sprint(
                SprintIn(title="ناقص", starts_on=date(2026, 11, 20)),
                self.auth,
                self.db,
            )
        self.assertEqual(raised.exception.status_code, 422)

    def test_patch_rejects_overlap_with_another_sprint(self):
        self.sprint.starts_on = date(2026, 11, 20)
        self.sprint.ends_on = date(2026, 11, 27)
        other = Sprint(
            org_id="org-1",
            title="اسپرینت دیگر",
            starts_on=date(2026, 12, 1),
            ends_on=date(2026, 12, 7),
        )
        self.db.add(other)
        self.db.commit()

        with self.assertRaises(HTTPException) as raised:
            patch_sprint(
                self.sprint.id,
                SprintPatchIn(ends_on=date(2026, 12, 2)),
                self.auth,
                self.db,
            )
        self.assertEqual(raised.exception.status_code, 409)

    def test_delete_keeps_tasks_and_removes_their_sprint_assignment(self):
        task = Task(org_id="org-1", sprint_id=self.sprint.id, title="پیگیری")
        self.db.add(task)
        self.db.commit()

        result = delete_sprint(self.sprint.id, self.auth, self.db)

        self.assertEqual(result, {"ok": True})
        self.assertIsNone(self.db.get(Sprint, self.sprint.id))
        self.assertIsNone(self.db.get(Task, task.id).sprint_id)


if __name__ == "__main__":
    unittest.main()
