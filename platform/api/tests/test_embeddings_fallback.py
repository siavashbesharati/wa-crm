from __future__ import annotations

import unittest
import time
from types import SimpleNamespace
from unittest.mock import patch

from app.services import embeddings

CFG = SimpleNamespace(
    openai_api_key="sk-test",
    openai_base_url="https://provider.test/api/v1",
    crm_embedding_model="text-embedding-3-small",
    embedding_dim=384,
    crm_embedding_dim=1536,
)


class FakeResponse:
    def __init__(self, payload: dict, status: int = 200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code != 200:
            raise embeddings.httpx.HTTPStatusError("nope", request=None, response=None)

    def json(self) -> dict:
        return self._payload


class FakeClient:
    """Counts every POST so a cooldown that avoids the network is observable."""

    calls: list[str] = []

    calls: list[str] = []
    reply = None
    error = None
    last_timeout = None

    def __init__(self, *args, **kwargs):
        FakeClient.last_timeout = kwargs.get("timeout")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, json=None, headers=None):
        FakeClient.calls.append(url)
        if FakeClient.error is not None:
            raise FakeClient.error
        return FakeClient.reply


class EndpointFixture(unittest.TestCase):
    def setUp(self):
        embeddings.reset_embedding_endpoint_state()
        FakeClient.calls = []
        FakeClient.error = None
        FakeClient.last_timeout = None
        FakeClient.reply = FakeResponse({"data": [{"embedding": [0.5] * 1536}]})
        self.patcher = patch.object(embeddings.httpx, "Client", FakeClient)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        embeddings.reset_embedding_endpoint_state()

    def _embed(self, text: str = "قیمت چنده؟"):
        with patch.object(embeddings, "get_settings", return_value=CFG):
            return embeddings.embed_crm_text(None, text)


class TestEmbeddingFallback(EndpointFixture):
    def test_a_working_endpoint_returns_model_vectors(self):
        vector, provider = self._embed()
        self.assertEqual(provider, "openai:text-embedding-3-small")
        self.assertEqual(len(vector), 1536)
        self.assertEqual(FakeClient.calls, ["https://provider.test/api/v1/embeddings"])

    def test_a_failing_endpoint_costs_one_call_then_stays_off(self):
        FakeClient.reply = FakeResponse({"error": "User not found."}, status=401)
        first, provider = self._embed()
        self.assertEqual(provider, "local_hash")
        self.assertEqual(len(first), 384)  # the deterministic local vector
        self.assertEqual(len(FakeClient.calls), 1)

        second, provider_again = self._embed()
        self.assertEqual(provider_again, "local_hash")
        self.assertEqual(len(FakeClient.calls), 1)  # cooldown, not another timeout
        self.assertEqual(second, first)

    def test_a_network_error_also_opens_the_cooldown(self):
        FakeClient.error = embeddings.httpx.ConnectError("dns")
        _vector, provider = self._embed()
        self.assertEqual(provider, "local_hash")
        self.assertTrue(
            embeddings.embedding_endpoint_down(CFG.openai_base_url, CFG.crm_embedding_model)
        )

    def test_resetting_state_lets_the_next_call_try_again(self):
        FakeClient.reply = FakeResponse({"error": "boom"}, status=500)
        self._embed()
        self.assertEqual(len(FakeClient.calls), 1)
        embeddings.reset_embedding_endpoint_state()
        self._embed()
        self.assertEqual(len(FakeClient.calls), 2)

    def test_prefer_local_never_touches_the_network(self):
        with patch.object(embeddings, "get_settings", return_value=CFG):
            vector, provider = embeddings.embed_crm_text(None, "x", prefer_local=True)
        self.assertEqual(provider, "local_hash")
        self.assertEqual(len(vector), 384)
        self.assertEqual(FakeClient.calls, [])

    def test_without_a_key_the_local_hash_is_used_directly(self):
        with patch.object(
            embeddings,
            "get_settings",
            return_value=SimpleNamespace(**{**CFG.__dict__, "openai_api_key": ""}),
        ):
            _vector, provider = embeddings.embed_crm_text(None, "x")
        self.assertEqual(provider, "local_hash")
        self.assertEqual(FakeClient.calls, [])

    def test_the_reply_path_cannot_wait_for_the_original_timeout(self):
        self._embed()
        self.assertIsNotNone(FakeClient.last_timeout)
        self.assertLessEqual(FakeClient.last_timeout, 10.0)


class TestProbe(EndpointFixture):
    """What embedding_keeper.warm() relies on: one call, then the cooldown holds."""

    def _warm(self):
        with patch.object(embeddings, "get_settings", return_value=CFG):
            return embeddings.warm(None)

    def test_a_probe_opens_the_cooldown_so_the_next_query_skips_the_network(self):
        FakeClient.reply = FakeResponse({"error": "User not found."}, status=401)
        out = self._warm()
        self.assertEqual(out["provider"], "local_hash")
        self.assertEqual(len(FakeClient.calls), 1)
        self.assertEqual(embeddings.pending_cooldowns(), [])

        _vector, provider = self._embed()
        self.assertEqual(provider, "local_hash")
        self.assertEqual(len(FakeClient.calls), 1)

    def test_a_working_endpoint_reports_the_model(self):
        self.assertEqual(self._warm()["provider"], "openai:text-embedding-3-small")
        self.assertEqual(embeddings.pending_cooldowns(), [])

    def test_an_expired_cooldown_is_listed_as_pending(self):
        FakeClient.reply = FakeResponse({"error": "boom"}, status=500)
        self._warm()
        embeddings._down_until[(CFG.openai_base_url, CFG.crm_embedding_model)] = (
            time.monotonic() - 1.0
        )
        self.assertEqual(
            embeddings.pending_cooldowns(), [(CFG.openai_base_url, CFG.crm_embedding_model)]
        )
        self._warm()
        self.assertEqual(len(FakeClient.calls), 2)  # retried, and cold again

    def test_without_a_key_the_probe_costs_nothing(self):
        with patch.object(
            embeddings,
            "get_settings",
            return_value=SimpleNamespace(**{**CFG.__dict__, "openai_api_key": ""}),
        ):
            out = embeddings.warm(None)
        self.assertEqual(out["provider"], "local_hash")
        self.assertEqual(FakeClient.calls, [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
