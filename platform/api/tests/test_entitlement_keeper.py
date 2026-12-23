from __future__ import annotations

import os
import time
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Organization, PlatformSetting, PricingPlan, User
from app.plans import ensure_default_plans
from app.routers import desktop
from app.services import ai_reply, entitlement_keeper, router_client
from app.services.wa_crypto import encrypt_text


def answered(**overrides) -> dict:
    """What /router/session/check returns for an allowed number."""
    out = {
        "ok": True,
        "valid": True,
        "reason": "active",
        "detail": "",
        "phone": "09120674032",
        "plan": "growth",
        "perpetual": True,
        "expires_at": None,
        "install_id": "inst-aaaa",
        "server_time": datetime.utcnow().isoformat(),
    }
    out.update(overrides)
    return out


class KeeperTestCase(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            bind=engine,
            tables=[
                Organization.__table__,
                PlatformSetting.__table__,
                PricingPlan.__table__,
                User.__table__,
            ],
        )
        self.db = Session(engine)
        ensure_default_plans(self.db)
        self.org = Organization(name="کسب‌وکار من", plan="starter", onboarding_step="done")
        self.db.add(self.org)
        self.db.commit()
        # install_id() lives next to the database, so a test must not write into the repo.
        self._tmp = TemporaryDirectory()
        self._env = patch.dict(os.environ, {"BIDAR_DATA_DIR": self._tmp.name})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()
        self.db.close()

    def sign_in(self, phone: str = "09120674032") -> None:
        """A router session, stored exactly the way router_client stores one."""
        self.db.add(
            PlatformSetting(
                key=router_client.ROUTER_SESSION_KEY,
                value={"phone": phone, "token_enc": encrypt_text("tok" * 20), "saved_at": 0},
            )
        )
        self.db.commit()

    def router(self, payload: dict | None = None, *, raises: Exception | None = None):
        """The network half of a tick: an answer, or a router that will not speak."""
        if raises is not None:
            return patch.object(router_client, "session_check", side_effect=raises)
        return patch.object(
            router_client, "session_check", return_value=payload if payload is not None else answered()
        )


class TestInstallId(KeeperTestCase):
    def test_the_same_machine_keeps_one_id_across_restarts(self):
        first = entitlement_keeper.install_id()
        self.assertEqual(first, entitlement_keeper.install_id())
        self.assertLessEqual(len(first), 64)
        self.assertTrue(Path(self._tmp.name, "install_id").is_file())

    def test_a_reinstall_of_the_data_directory_is_a_new_device(self):
        first = entitlement_keeper.install_id()
        Path(self._tmp.name, "install_id").unlink()
        self.assertNotEqual(first, entitlement_keeper.install_id())

    def test_an_unwritable_data_directory_still_reports_something(self):
        with patch.object(
            entitlement_keeper, "desktop_data_dir", lambda: Path(self._tmp.name) / "no" / "deeper"
        ):
            self.assertTrue(entitlement_keeper.install_id())


class TestTick(KeeperTestCase):
    def test_a_machine_that_has_not_logged_in_is_signed_out_rather_than_banned(self):
        out = entitlement_keeper.tick(db=self.db)
        self.assertEqual(out["reason"], entitlement_keeper.REASON_SIGNED_OUT)
        self.assertFalse(out["valid"])
        self.assertFalse(out["checked"])
        # No accusation in the banner, and AI stays the server's decision.
        entitlement_keeper.guard_local(self.db)

    def test_the_router_answer_is_kept_for_the_ui(self):
        self.sign_in()
        expires = datetime.utcnow().isoformat()
        with self.router(answered(plan="scale", perpetual=False, expires_at=expires)):
            out = entitlement_keeper.tick(db=self.db)
        self.assertTrue(out["valid"])
        self.assertTrue(out["checked"])
        self.assertEqual(out["plan"], "scale")
        self.assertEqual(out["expires_at"], expires)
        self.assertEqual(out["phone"], "09120674032")
        self.assertEqual(entitlement_keeper.state(self.db)["plan"], "scale")

    def test_a_valid_answer_moves_the_local_plan_to_the_tier_that_was_sold(self):
        self.sign_in()
        self.assertEqual(self.org.plan, "starter")
        with self.router(answered(plan="growth")):
            entitlement_keeper.tick(db=self.db)
        self.assertEqual(self.db.get(Organization, self.org.id).plan, "growth")

    def test_a_plan_the_server_invented_is_not_applied_locally(self):
        self.sign_in()
        with self.router(answered(plan="enterprise")):
            out = entitlement_keeper.tick(db=self.db)
        self.assertEqual(out["plan"], "enterprise")
        self.assertEqual(self.db.get(Organization, self.org.id).plan, "starter")

    def test_an_unreachable_router_keeps_the_last_answer(self):
        """A laptop on a train is not a revoked customer."""
        self.sign_in()
        with self.router(answered()):
            entitlement_keeper.tick(db=self.db)
        with self.router(raises=HTTPException(status_code=503, detail="مشکل اینترنت")):
            out = entitlement_keeper.tick(db=self.db, force=True)
        self.assertTrue(out["valid"])
        self.assertEqual(out["reason"], "active")
        self.assertEqual(out["last_error"], "مشکل اینترنت")
        self.assertGreater(out["unreachable_since"], 0)
        entitlement_keeper.guard_local(self.db)

    def test_the_first_outage_timestamp_survives_later_failures(self):
        self.sign_in()
        with self.router(raises=HTTPException(status_code=503, detail="خاموش")):
            since = entitlement_keeper.tick(db=self.db)["unreachable_since"]
        with self.router(raises=HTTPException(status_code=503, detail="خاموش")):
            again = entitlement_keeper.tick(db=self.db, force=True)
        self.assertEqual(again["unreachable_since"], since)

    def test_a_dead_token_asks_for_login_instead_of_claiming_a_ban(self):
        self.sign_in()
        with self.router(raises=HTTPException(status_code=401, detail="نشست منقضی شده — دوباره وارد شوید")):
            out = entitlement_keeper.tick(db=self.db)
        self.assertEqual(out["reason"], entitlement_keeper.REASON_SIGNED_OUT)
        self.assertIn("نشست", out["detail"])
        entitlement_keeper.guard_local(self.db)

    def test_a_refusal_from_the_router_stops_ai_without_another_round_trip(self):
        self.sign_in()
        with self.router(
            answered(valid=False, reason="revoked", detail="دسترسی این شماره لغو شده است", plan="")
        ):
            out = entitlement_keeper.tick(db=self.db)
        self.assertFalse(out["valid"])
        self.assertEqual(out["reason"], "revoked")
        with self.assertRaises(HTTPException) as refused:
            entitlement_keeper.guard_local(self.db)
        self.assertEqual(refused.exception.status_code, 403)
        self.assertEqual(refused.exception.detail, "دسترسی این شماره لغو شده است")

    def test_two_checks_a_second_apart_are_one_check(self):
        self.sign_in()
        with self.router(answered()) as stub:
            entitlement_keeper.tick(db=self.db)
            entitlement_keeper.tick(db=self.db)
            self.assertEqual(stub.call_count, 1)
            entitlement_keeper.tick(db=self.db, force=True)
            self.assertEqual(stub.call_count, 2)


class TestEndpoints(KeeperTestCase):
    def setUp(self):
        super().setUp()
        self.desktop_mode = patch.object(
            desktop, "get_settings", lambda: SimpleNamespace(is_desktop=True)
        )
        self.desktop_mode.start()
        self.addCleanup(self.desktop_mode.stop)

    def test_the_ui_reads_the_cache_without_touching_the_router(self):
        with patch.object(router_client, "session_check", side_effect=AssertionError("network")):
            out = desktop.entitlement_state(db=self.db)
        self.assertTrue(out["ok"])
        self.assertEqual(out["reason"], entitlement_keeper.REASON_NOT_CHECKED)
        self.assertFalse(out["checked"])

    def test_the_hosted_panel_reports_no_entitlement_of_its_own(self):
        self.desktop_mode.stop()
        with patch.object(desktop, "get_settings", lambda: SimpleNamespace(is_desktop=False)):
            with self.assertRaises(HTTPException) as gone:
                desktop.entitlement_state(db=self.db)
        self.assertEqual(gone.exception.status_code, 404)
        self.desktop_mode.start()

    def test_a_recheck_carries_the_answer_that_revoked_the_number(self):
        self.sign_in()
        with self.router(answered(valid=False, reason="expired", detail="مهلت این شماره تمام شده")):
            out = desktop.entitlement_recheck(db=self.db)
        self.assertFalse(out["valid"])
        self.assertEqual(out["reason"], "expired")
        self.assertEqual(out["detail"], "مهلت این شماره تمام شده")

    def test_clicking_twice_does_not_bother_the_router(self):
        self.sign_in()
        with self.router(answered()):
            desktop.entitlement_recheck(db=self.db)
        with patch.object(router_client, "session_check") as stub:
            again = desktop.entitlement_recheck(db=self.db)
        self.assertEqual(stub.call_count, 0)
        self.assertTrue(again["valid"])

    def test_an_answer_older_than_the_floor_is_fetched_again(self):
        """The customer who was just re-granted must get back in on the next click."""
        self.sign_in()
        with self.router(answered()):
            desktop.entitlement_recheck(db=self.db)
        row = self.db.get(PlatformSetting, entitlement_keeper.SETTING_KEY)
        row.value = {**row.value, "checked_at": int(time.time()) - 120}
        self.db.add(row)
        self.db.commit()
        with self.router(answered(valid=False, reason="revoked", detail="لغو شده")):
            out = desktop.entitlement_recheck(db=self.db)
        self.assertEqual(out["reason"], "revoked")


class TestAiPath(unittest.TestCase):
    """The cut has to happen on the way to the router, not only in the banner."""

    def test_desktop_ai_consults_the_cached_answer_before_asking_the_router(self):
        with (
            patch.object(ai_reply, "get_settings", lambda: SimpleNamespace(is_desktop=True)),
            patch.object(
                router_client, "current_router_session", lambda: {"token": "t", "phone": "09120674032"}
            ),
            patch.object(
                entitlement_keeper,
                "guard_local",
                side_effect=HTTPException(status_code=403, detail="این شماره در فهرست مجاز نیست"),
            ) as guard,
            patch.object(router_client, "llm_chat", side_effect=AssertionError("must not be called")),
        ):
            with self.assertRaises(HTTPException) as refused:
                ai_reply.generate_llm_text({}, system_prompt="s", user_prompt="u")
        self.assertEqual(guard.call_count, 1)
        self.assertEqual(refused.exception.status_code, 403)


class TestThreadGate(KeeperTestCase):
    def test_the_hosted_edition_never_starts_the_poller(self):
        """The server holds the allowlist; a thread there would only write rows about nothing."""
        with patch.object(
            entitlement_keeper,
            "get_settings",
            lambda: SimpleNamespace(is_desktop=False, entitlement_check_seconds=1800),
        ):
            before = entitlement_keeper._THREAD
            entitlement_keeper.start()
            self.assertIs(entitlement_keeper._THREAD, before)

    def test_a_disabled_interval_means_no_thread(self):
        with patch.object(
            entitlement_keeper,
            "get_settings",
            lambda: SimpleNamespace(is_desktop=True, entitlement_check_seconds=0),
        ):
            before = entitlement_keeper._THREAD
            entitlement_keeper.start()
            self.assertIs(entitlement_keeper._THREAD, before)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
