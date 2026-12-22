from __future__ import annotations

import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import embedding_keeper, embeddings

ENDPOINT = ("https://provider.test/api/v1", "text-embedding-3-small")


class FakeSession:
    created: list["FakeSession"] = []

    def __init__(self):
        self.closed = False
        FakeSession.created.append(self)

    def close(self):
        self.closed = True


class TestTick(unittest.TestCase):
    def setUp(self):
        embeddings.reset_embedding_endpoint_state()
        FakeSession.created = []
        self.patcher = patch("app.database.SessionLocal", FakeSession)
        self.patcher.start()
        self.probes = []

        def warm(db=None):
            self.probes.append(db)
            return {"provider": "local_hash", "ms": 1.0}

        self.warm_patch = patch.object(embeddings, "warm", warm)
        self.warm_patch.start()

    def tearDown(self):
        self.patcher.stop()
        self.warm_patch.stop()
        embeddings.reset_embedding_endpoint_state()

    def test_a_quiet_tick_never_opens_a_session(self):
        self.assertEqual(embedding_keeper._tick(), {"skipped": "nothing pending"})
        self.assertEqual(self.probes, [])
        self.assertEqual(FakeSession.created, [])

    def test_boot_probes_before_any_cooldown_exists(self):
        # The first operator query is the one that must not pay for discovery.
        out = embedding_keeper._tick(first=True)
        self.assertEqual(len(self.probes), 1)
        self.assertEqual(out["provider"], "local_hash")
        self.assertTrue(FakeSession.created[0].closed)

    def test_only_an_expired_cooldown_is_worth_a_probe(self):
        embeddings._down_until[ENDPOINT] = time.monotonic() + 60.0
        self.assertEqual(embedding_keeper._tick()["skipped"], "nothing pending")
        embeddings._down_until[ENDPOINT] = time.monotonic() - 1.0
        self.assertEqual(len(embeddings.pending_cooldowns()), 1)
        out = embedding_keeper._tick()
        self.assertEqual(len(self.probes), 1)
        self.assertEqual(out["pending"], 1)

    def test_a_probe_failure_ends_the_tick_but_not_the_loop(self):
        self.warm_patch.stop()
        self.warm_patch = patch.object(
            embeddings, "warm", side_effect=embeddings.httpx.ConnectError("dns")
        )
        self.warm_patch.start()
        with self.assertLogs("embed_keeper", level="ERROR"):
            out = embedding_keeper._tick(first=True)
        self.assertEqual(out["provider"], "error")


class TestRun(unittest.TestCase):
    def test_a_pre_set_stop_ends_the_loop_after_the_boot_probe(self):
        ticks = []
        stop = threading.Event()
        stop.set()
        with patch.object(embedding_keeper, "_tick", lambda **kw: ticks.append(kw)):
            embedding_keeper.run(stop, 1)
        self.assertEqual(ticks, [{"first": True}])

    def test_the_keeper_can_be_switched_off_by_config(self):
        holder = SimpleNamespace(embedding_probe_seconds=0)
        with patch("app.config.get_settings", return_value=holder):
            with patch.object(embedding_keeper, "_THREAD", None):
                embedding_keeper.start()
        self.assertIsNone(embedding_keeper._THREAD)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
