from __future__ import annotations

import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Licence, PricingPlan
from app.plans import ensure_default_plans
from app.services import licensing


class TestLicenceActivation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bidar-lic-")
        self._secret_dir = licensing.secret_dir
        licensing.secret_dir = lambda: Path(self.tmp)
        licensing._keys = None
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=engine, tables=[Licence.__table__, PricingPlan.__table__])
        self.db = Session(engine)
        ensure_default_plans(self.db)

    def tearDown(self):
        self.db.close()
        licensing.secret_dir = self._secret_dir
        licensing._keys = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_issued_key_is_long_and_typed_back_the_same(self):
        row = licensing.issue(self.db, holder="مریم", plan="growth")
        self.assertRegex(row.key, r"^BIDAR(-[A-Z2-9]{4}){4}$")
        sloppy = "  " + row.key.lower().replace("-", " ") + "  "
        self.assertEqual(licensing.normalize_key(sloppy), row.key)
        self.assertEqual(licensing.find(self.db, sloppy).id, row.id)

    def test_unknown_plan_and_duplicate_key_are_refused(self):
        with self.assertRaises(HTTPException) as bad_plan:
            licensing.issue(self.db, plan="diamond")
        self.assertEqual(bad_plan.exception.status_code, 400)
        row = licensing.issue(self.db, plan="scale")
        with self.assertRaises(HTTPException) as dup:
            licensing.issue(self.db, plan="scale", key=row.key)
        self.assertEqual(dup.exception.status_code, 409)

    def test_activate_binds_phone_and_returns_a_verifiable_ticket(self):
        row = licensing.issue(self.db, plan="growth")
        out = licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-aaaa")
        self.assertTrue(out["ok"])
        self.assertEqual(out["plan"], "growth")
        self.assertEqual(out["seats"], 5)
        claims = licensing.decode_ticket(out["ticket"])
        self.assertEqual(claims["inst"], "inst-aaaa")
        self.assertEqual(claims["phone"], "09120674032")
        self.assertGreater(claims["exp"], claims["iat"])
        fresh = self.db.get(Licence, row.id)
        self.assertEqual(fresh.phone, "09120674032")
        self.assertEqual(fresh.install_id, "inst-aaaa")
        self.assertEqual(fresh.activations, 1)
        self.assertIsNotNone(fresh.activated_at)

    def test_same_device_reactivates_without_consuming_a_slot(self):
        row = licensing.issue(self.db, plan="scale", max_activations=2)
        licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-aaaa")
        licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-aaaa")
        self.assertEqual(self.db.get(Licence, row.id).activations, 1)

    def test_move_budget_survives_a_release_and_only_admin_can_rewind_it(self):
        row = licensing.issue(self.db, plan="scale", max_activations=2)
        licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-1")
        licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-2")
        with self.assertRaises(HTTPException) as full:
            licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-3")
        self.assertEqual(full.exception.status_code, 409)
        # Releasing the machine frees the slot, never the budget: a client-side loop
        # deactivate/activate must not turn a single-user key into a shared one.
        licensing.deactivate(self.db, key=row.key, phone="09120674032")
        self.assertEqual(self.db.get(Licence, row.id).install_id, "")
        with self.assertRaises(HTTPException) as still_full:
            licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-3")
        self.assertEqual(still_full.exception.status_code, 409)
        current = self.db.get(Licence, row.id)
        current.activations = 0  # what PATCH /admin/licences/{id} {reset_device:true} does
        self.db.add(current)
        self.db.commit()
        out = licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-3")
        self.assertEqual(out["activations"], 1)

    def test_a_key_bound_to_one_phone_refuses_another(self):
        row = licensing.issue(self.db, plan="scale")
        licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-aaaa")
        with self.assertRaises(HTTPException) as other:
            licensing.activate(self.db, key=row.key, phone="09120000000", install_id="inst-bbbb")
        self.assertEqual(other.exception.status_code, 403)

    def test_revoked_and_expired_keys_stop_working(self):
        row = licensing.issue(self.db, plan="scale")
        out = licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-aaaa")
        row.status = "revoked"
        self.db.add(row)
        self.db.commit()
        with self.assertRaises(HTTPException) as revoked:
            licensing.validate(self.db, ticket=out["ticket"], install_id="inst-aaaa")
        self.assertEqual(revoked.exception.status_code, 403)

        row.status = "active"
        row.expires_at = datetime.utcnow() - timedelta(days=1)
        self.db.add(row)
        self.db.commit()
        with self.assertRaises(HTTPException) as expired:
            licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-aaaa")
        self.assertEqual(expired.exception.status_code, 403)

    def test_tampered_ticket_is_rejected_and_validate_refreshes(self):
        row = licensing.issue(self.db, plan="scale")
        out = licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-aaaa")
        signed = out["ticket"].split(".")
        with self.assertRaises(HTTPException) as tampered:
            licensing.decode_ticket(".".join([signed[0], signed[1][:-4] + "AAAA", signed[2]]))
        self.assertEqual(tampered.exception.status_code, 403)
        again = licensing.validate(self.db, ticket=out["ticket"], install_id="inst-aaaa")
        refreshed = licensing.decode_ticket(again["ticket"])
        self.assertEqual(refreshed["sub"], row.key)
        self.assertGreaterEqual(refreshed["exp"], licensing.decode_ticket(out["ticket"])["exp"])

    def test_a_ticket_survives_a_process_restart(self):
        row = licensing.issue(self.db, plan="scale")
        out = licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-aaaa")
        self.assertTrue((Path(self.tmp) / "licence_sign_private.pem").is_file())
        licensing._keys = None  # a new process loads the pair from disk instead of minting one
        self.assertEqual(licensing.decode_ticket(out["ticket"])["sub"], row.key)

    # ── hosted AI gate (phase B) ────────────────────────────────────────────────

    def _flags(self, enforced: bool):
        return SimpleNamespace(licence_enforced=enforced, licence_ticket_days=30)

    def test_the_gate_is_inert_until_licences_are_enforced(self):
        with patch.object(licensing, "get_settings", lambda: self._flags(False)):
            self.assertIsNone(licensing.guard_llm(self.db, "09120674032"))

    def test_enforced_gate_needs_a_live_licence_on_the_same_phone(self):
        row = licensing.issue(self.db, plan="scale")
        with patch.object(licensing, "get_settings", lambda: self._flags(True)):
            with self.assertRaises(HTTPException) as missing:
                licensing.guard_llm(self.db, "09120674032")
            self.assertEqual(missing.exception.status_code, 403)

            licensing.activate(self.db, key=row.key, phone="09120674032", install_id="inst-aaaa")
            self.assertEqual(licensing.guard_llm(self.db, "09120674032").id, row.id)
            # Another spelling of the same number is the same licence holder.
            self.assertEqual(licensing.guard_llm(self.db, "+98 912 067 4032").id, row.id)

            held = self.db.get(Licence, row.id)
            self.assertEqual(held.llm_calls, 2)

            with self.assertRaises(HTTPException) as stranger:
                licensing.guard_llm(self.db, "09120000000")
            self.assertEqual(stranger.exception.status_code, 403)
            self.assertIsNotNone(held.last_seen_at)

            held.status = "revoked"
            self.db.add(held)
            self.db.commit()
            with self.assertRaises(HTTPException) as revoked:
                licensing.guard_llm(self.db, "09120674032")
            self.assertEqual(revoked.exception.status_code, 403)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
