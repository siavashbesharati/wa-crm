"""Local mock-only tests for version guard and signed trigger authorization."""

from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release_auth  # noqa: E402
import version_utils  # noqa: E402


class _FakeResponse:
    def __init__(self, body: bytes, status: int = 200):
        self._body = body
        self.status = status

    def read(self, _amount: int = -1) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class VersionGuardTests(unittest.TestCase):
    def test_compare_versions(self):
        self.assertEqual(version_utils.compare_versions("D42", "D41"), "new")
        self.assertEqual(version_utils.compare_versions("D42", "41"), "new")
        self.assertEqual(version_utils.compare_versions("D42", "v41.9"), "new")
        self.assertEqual(version_utils.compare_versions("D41", "D41"), "same")
        self.assertEqual(version_utils.compare_versions("D40", "D41"), "older")
        self.assertEqual(version_utils.compare_versions("D42", "42.1"), "older")
        self.assertEqual(version_utils.compare_versions("D42", ""), "new")
        self.assertEqual(version_utils.compare_versions("D42", None), "new")

    def test_invalid_versions_fail_closed(self):
        for bad in ("", "d42", "D", "D42.0", "v42", "42", "../D42"):
            with self.subTest(candidate=bad):
                with self.assertRaises(version_utils.VersionGuardError):
                    version_utils.validate_release_version(bad)
        for bad in ("foo", "D42-x", "vD42", "D", "1..2", "-1"):
            with self.subTest(latest=bad):
                with self.assertRaises(version_utils.VersionGuardError):
                    version_utils.version_key(bad)

    def test_assert_monotonic_newer_blocks_equal_and_older(self):
        version_utils.assert_monotonic_newer("D42", "D41")
        version_utils.assert_monotonic_newer("D1", "")
        with self.assertRaisesRegex(version_utils.VersionGuardError, "cannot bypass"):
            version_utils.assert_monotonic_newer("D41", "D41")
        with self.assertRaisesRegex(version_utils.VersionGuardError, "older"):
            version_utils.assert_monotonic_newer("D40", "D41")

    def test_fetch_production_latest_success(self):
        calls = []

        def fake_urlopen(req, timeout):
            calls.append((req.full_url, req.headers, timeout))
            return _FakeResponse(json.dumps({"ok": True, "latest": "D41"}).encode())

        with mock.patch.object(version_utils.urllib.request, "urlopen", fake_urlopen):
            self.assertEqual(version_utils.fetch_production_latest("https://bidar-app.ir/"), "D41")
        self.assertEqual(calls[0][0], "https://bidar-app.ir/api/desktop/releases")
        self.assertNotIn("Authorization", calls[0][1])

    def test_fetch_production_latest_empty_is_allowed(self):
        with mock.patch.object(
            version_utils.urllib.request,
            "urlopen",
            lambda req, timeout: _FakeResponse(b'{"ok": true, "latest": ""}'),
        ):
            self.assertEqual(version_utils.fetch_production_latest("http://127.0.0.1:9"), "")

    def test_fetch_production_latest_fail_closed(self):
        cases = [
            ({"ok": False, "latest": "D1"}, "not ok"),
            ({"ok": True}, "missing latest"),
            ({"ok": True, "latest": None}, "missing latest"),
            ({"ok": True, "latest": "weird-version"}, "Invalid production latest"),
        ]
        for payload, text in cases:
            with self.subTest(payload=payload):
                with mock.patch.object(
                    version_utils.urllib.request,
                    "urlopen",
                    lambda req, timeout, p=payload: _FakeResponse(json.dumps(p).encode()),
                ):
                    with self.assertRaisesRegex(version_utils.VersionGuardError, text):
                        version_utils.fetch_production_latest("http://127.0.0.1:9")

    def test_fetch_production_latest_http_and_network_errors(self):
        err = urllib.error.HTTPError(
            "https://bidar-app.ir/api/desktop/releases",
            503,
            "unavailable",
            {},
            io.BytesIO(b""),
        )
        with mock.patch.object(version_utils.urllib.request, "urlopen", side_effect=err):
            with self.assertRaisesRegex(version_utils.VersionGuardError, "HTTP 503"):
                version_utils.fetch_production_latest("https://bidar-app.ir")
        with mock.patch.object(
            version_utils.urllib.request,
            "urlopen",
            side_effect=urllib.error.URLError("offline"),
        ):
            with self.assertRaisesRegex(version_utils.VersionGuardError, "cannot read"):
                version_utils.fetch_production_latest("https://bidar-app.ir")
        with mock.patch.object(
            version_utils.urllib.request,
            "urlopen",
            lambda req, timeout: _FakeResponse(b"not json"),
        ):
            with self.assertRaisesRegex(version_utils.VersionGuardError, "not valid JSON"):
                version_utils.fetch_production_latest("https://bidar-app.ir")

    def test_production_url_validation(self):
        self.assertEqual(
            version_utils.normalize_production_base_url("https://bidar-app.ir/"),
            "https://bidar-app.ir",
        )
        with self.assertRaises(version_utils.VersionGuardError):
            version_utils.normalize_production_base_url("http://bidar-app.ir")
        with self.assertRaises(version_utils.VersionGuardError):
            version_utils.normalize_production_base_url("https://user:pass@bidar-app.ir")


class ReleaseAuthTests(unittest.TestCase):
    KEY = "k" * 40
    NOW = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)

    def _kwargs(self, **overrides):
        base = {
            "release_id": "a" * 32,
            "pr_number": 7,
            "pr_head_sha": "b" * 40,
            "requested_by": "vps-operator",
            "triggered_at": "2026-12-22T11:59:00Z",
        }
        base.update(overrides)
        return base

    def test_sign_and_verify_round_trip(self):
        kwargs = self._kwargs()
        signature = release_auth.sign_trigger(self.KEY, **kwargs)
        self.assertRegex(signature, r"^[0-9a-f]{64}$")
        release_auth.verify_trigger(
            self.KEY,
            **kwargs,
            signature=signature,
            now=self.NOW,
        )
        self.assertEqual(
            release_auth.canonical_payload(**kwargs),
            json.dumps(
                {
                    "pr_head_sha": "b" * 40,
                    "pr_number": 7,
                    "release_id": "a" * 32,
                    "requested_by": "vps-operator",
                    "triggered_at": "2026-12-22T11:59:00Z",
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode(),
        )

    def test_tampering_and_bad_key_fail(self):
        kwargs = self._kwargs()
        signature = release_auth.sign_trigger(self.KEY, **kwargs)
        with self.assertRaisesRegex(RuntimeError, "invalid"):
            release_auth.verify_trigger(
                self.KEY,
                **self._kwargs(pr_number=8),
                signature=signature,
                now=self.NOW,
            )
        with self.assertRaisesRegex(RuntimeError, "invalid"):
            release_auth.verify_trigger(
                "x" * 40,
                **kwargs,
                signature=signature,
                now=self.NOW,
            )
        with self.assertRaisesRegex(RuntimeError, "at least 32"):
            release_auth.validate_key("short")
        with self.assertRaisesRegex(RuntimeError, "malformed"):
            release_auth.verify_trigger(self.KEY, **kwargs, signature="not-a-signature")

    def test_timestamp_freshness(self):
        now = self.NOW
        fresh = (now - timedelta(seconds=1800)).strftime("%Y-%m-%dT%H:%M:%SZ")
        kwargs = self._kwargs(triggered_at=fresh)
        sig = release_auth.sign_trigger(self.KEY, **kwargs)
        release_auth.verify_trigger(self.KEY, **kwargs, signature=sig, now=now)
        expired = (now - timedelta(seconds=1801)).strftime("%Y-%m-%dT%H:%M:%SZ")
        kwargs = self._kwargs(triggered_at=expired)
        sig = release_auth.sign_trigger(self.KEY, **kwargs)
        with self.assertRaisesRegex(RuntimeError, "expired"):
            release_auth.verify_trigger(self.KEY, **kwargs, signature=sig, now=now)
        future = (now + timedelta(seconds=301)).strftime("%Y-%m-%dT%H:%M:%SZ")
        kwargs = self._kwargs(triggered_at=future)
        sig = release_auth.sign_trigger(self.KEY, **kwargs)
        with self.assertRaisesRegex(RuntimeError, "future"):
            release_auth.verify_trigger(self.KEY, **kwargs, signature=sig, now=now)

    def test_parameter_validation(self):
        with self.assertRaises(RuntimeError):
            release_auth.validate_release_id("G" * 32)
        with self.assertRaises(RuntimeError):
            release_auth.normalize_requested_by("bad;name")
        with self.assertRaises(RuntimeError):
            release_auth.validate_timestamp("2026-12-22 12:00:00")
        with self.assertRaises(RuntimeError):
            release_auth.canonical_payload(**self._kwargs(pr_head_sha="short"))


if __name__ == "__main__":
    unittest.main()
