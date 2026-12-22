"""Local mock tests for CircleCI API safety and CircleCI authorization/release gates."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from urllib.parse import urlsplit
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import circleci_utils  # noqa: E402
import release_auth  # noqa: E402
import verify_pr_state as gate  # noqa: E402
import version_utils  # noqa: E402
from support import LocalHTTPServer, make_exe, make_metadata  # noqa: E402


class CircleCiClientTests(unittest.TestCase):
    TOKEN = "test-circle-token-value"

    def test_artifacts_listing_shapes_and_trigger(self):
        state = {"mode": "list"}
        seen = []

        def handler(req, item):
            seen.append(item)
            if req.path == "/api/v2/me":
                req.send_json({"login": "mock-user"})
            elif req.path.startswith("/api/v2/project/gh/owner/repo/pipeline"):
                payload = json.loads(item["body"].decode())
                state["trigger"] = payload
                req.send_json({"id": "pipe-1", "number": 7})
            elif req.path == "/api/v2/project/gh/owner/repo/12/artifacts":
                items = [
                    {
                        "path": "artifacts/metadata.json",
                        "url": "https://example.invalid/meta",
                    }
                ]
                req.send_json(items if state["mode"] == "list" else {"items": items})
            else:
                req.send_json({"message": "not found"}, 404)

        with LocalHTTPServer(handler) as server:
            client = circleci_utils.CircleCiClient(self.TOKEN, api_base=server.base)
            self.assertEqual(client.get_me()["login"], "mock-user")
            listed = client.get_job_artifacts("gh/owner/repo", 12)
            self.assertEqual(listed[0]["path"], "artifacts/metadata.json")
            state["mode"] = "wrapped"
            wrapped = client.get_job_artifacts("gh/owner/repo", 12)
            self.assertEqual(wrapped, listed)
            triggered = client.trigger_pipeline(
                "gh/owner/repo", "master", {"release_requested": True}
            )
            self.assertEqual(triggered["id"], "pipe-1")
            self.assertEqual(state["trigger"]["branch"], "master")
            self.assertTrue(state["trigger"]["parameters"]["release_requested"])
            with self.assertRaises(RuntimeError):
                client.trigger_pipeline("gh/owner/repo", "feature", {})

        api_requests = [r for r in seen if r["path"].startswith("/api/")]
        self.assertTrue(api_requests)
        for req in api_requests:
            self.assertEqual(req["headers"].get("circle-token"), self.TOKEN)

    def test_artifact_download_follows_safe_redirect_without_token(self):
        blob = b"verified-artifact-bytes" * 100
        seen = []

        def handler(req, item):
            seen.append(item)
            path = urlsplit(req.path).path
            if path == "/redirect":
                req.send_response(302)
                req.send_header("Location", "/final/file.bin")
                req.send_header("Content-Length", "0")
                req.send_header("Connection", "close")
                req.end_headers()
            elif path == "/final/file.bin":
                req.send_bytes(blob, headers={"Content-Type": "application/octet-stream"})
            else:
                req.send_bytes(b"missing", status=404)

        with LocalHTTPServer(handler) as server, tempfile.TemporaryDirectory() as tmp:
            client = circleci_utils.CircleCiClient(self.TOKEN, api_base=server.base)
            dest = Path(tmp) / "artifact.bin"
            digest, size = client.download_artifact(
                server.base + "/redirect?token=should-not-log",
                dest,
                max_bytes=1024 * 1024,
            )
            self.assertEqual(dest.read_bytes(), blob)
            self.assertEqual(size, len(blob))
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
            self.assertTrue(all("circle-token" not in r["headers"] for r in seen))
            self.assertEqual([r["path"] for r in seen], ["/redirect?token=should-not-log", "/final/file.bin"])

    def test_artifact_download_rejects_unsafe_urls_and_cleans_up(self):
        def handler(req, item):
            if req.path == "/too-big":
                req.send_bytes(b"x" * 5000)
            elif req.path == "/redirect-remote":
                req.send_response(302)
                req.send_header("Location", "http://example.com/file")
                req.send_header("Content-Length", "0")
                req.send_header("Connection", "close")
                req.end_headers()
            elif req.path == "/redirect-creds":
                req.send_response(302)
                req.send_header("Location", "https://user:pass@example.com/file")
                req.send_header("Content-Length", "0")
                req.send_header("Connection", "close")
                req.end_headers()
            else:
                req.send_bytes(b"", status=404)

        with LocalHTTPServer(handler) as server, tempfile.TemporaryDirectory() as tmp:
            client = circleci_utils.CircleCiClient(self.TOKEN, api_base=server.base)
            dest = Path(tmp) / "out.bin"
            with self.assertRaisesRegex(RuntimeError, "exceeds"):
                client.download_artifact(server.base + "/too-big", dest, max_bytes=1000)
            self.assertFalse(dest.exists())
            with self.assertRaisesRegex(RuntimeError, "must use https"):
                client.download_artifact(server.base + "/redirect-remote", dest, max_bytes=1000)
            with self.assertRaisesRegex(RuntimeError, "credentials"):
                client.download_artifact(server.base + "/redirect-creds", dest, max_bytes=1000)
            with self.assertRaisesRegex(RuntimeError, "credentials"):
                client.download_artifact(
                    "https://user:pass@example.com/x", dest, max_bytes=1000
                )
            with self.assertRaisesRegex(RuntimeError, "must use https"):
                client.download_artifact("http://example.com/x", dest, max_bytes=1000)

    def test_artifact_download_detects_truncation(self):
        def handler(req, item):
            body = b"short"
            req.send_response(200)
            req.send_header("Content-Length", "100")
            req.send_header("Connection", "close")
            req.end_headers()
            req.wfile.write(body)

        with LocalHTTPServer(handler) as server, tempfile.TemporaryDirectory() as tmp:
            client = circleci_utils.CircleCiClient(self.TOKEN, api_base=server.base)
            dest = Path(tmp) / "short.bin"
            with self.assertRaises(Exception):
                client.download_artifact(server.base + "/truncated", dest, max_bytes=1000)
            self.assertFalse(dest.exists())


class GateTests(unittest.TestCase):
    KEY = "k" * 40
    HEAD = "b" * 40
    RELEASE_ID = "a" * 32
    TRIGGERED_AT = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_cwd = os.getcwd()
        os.chdir(cls.tmp.name)
        cls.artifact_dir = Path(cls.tmp.name) / "dist" / "desktop"
        cls.exe_path = cls.artifact_dir / "bidar-app.D42.exe"
        cls.sha, cls.size = make_exe(cls.exe_path)
        cls.meta = make_metadata(
            version="D42",
            commit_sha=cls.HEAD,
            sha256=cls.sha,
            size_bytes=cls.size,
            pr_number=7,
            release_id=cls.RELEASE_ID,
            requested_by="vps-operator",
            triggered_at=cls.TRIGGERED_AT,
        )
        cls.meta_path = Path(cls.tmp.name) / "metadata.json"
        cls.meta_path.write_text(json.dumps(cls.meta), encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.old_cwd)
        cls.tmp.cleanup()

    def _base_env(self, outdir: str, **extra):
        env = {
            "CIRCLE_BRANCH": "master",
            "CI_ARTIFACTS_DIR": outdir,
            "PR_NUMBER": "7",
            "PR_HEAD_SHA": self.HEAD,
            "RELEASE_ID": self.RELEASE_ID,
            "REQUESTED_BY": "vps-operator",
            "TRIGGERED_AT": self.TRIGGERED_AT,
            "PRODUCTION_BASE_URL": "https://bidar-app.ir",
            "METADATA_PATH": str(self.meta_path),
            "BIDAR_TRIGGER_HMAC_KEY": self.KEY,
        }
        env.update(extra)
        return env

    def test_metadata_load_and_params(self):
        self.assertEqual(gate.load_metadata(self.meta_path), self.meta)
        params = {
            "PR_NUMBER": "7",
            "PR_HEAD_SHA": self.HEAD,
            "RELEASE_ID": self.RELEASE_ID,
            "REQUESTED_BY": "vps-operator",
            "TRIGGERED_AT": self.TRIGGERED_AT,
        }
        gate.verify_metadata_params(self.meta, params)
        for key, value in {
            "PR_NUMBER": "8",
            "PR_HEAD_SHA": "c" * 40,
            "RELEASE_ID": "d" * 32,
            "REQUESTED_BY": "other",
            "TRIGGERED_AT": "2026-12-22T11:58:00Z",
        }.items():
            with self.subTest(key=key):
                bad = dict(params)
                bad[key] = value
                with self.assertRaises(RuntimeError):
                    gate.verify_metadata_params(self.meta, bad)

    def test_artifact_verification(self):
        self.assertEqual(gate.verify_artifact_matches_metadata(self.meta, self.artifact_dir), self.exe_path)
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            bad = dict(self.meta, sha256="0" * 64)
            gate.verify_artifact_matches_metadata(bad, self.artifact_dir)
        with self.assertRaisesRegex(RuntimeError, "size_bytes"):
            bad = dict(self.meta, size_bytes=self.size + 1)
            gate.verify_artifact_matches_metadata(bad, self.artifact_dir)
        with tempfile.TemporaryDirectory() as tmp:
            small = Path(tmp) / "dist" / "desktop" / "bidar-app.D42.exe"
            small.parent.mkdir(parents=True)
            small.write_bytes(b"tiny")
            Path(str(small) + ".sha256").write_text("0" * 64 + "  bidar-app.D42.exe\n")
            with self.assertRaisesRegex(RuntimeError, "too small"):
                gate.verify_artifact_matches_metadata(dict(self.meta), Path(tmp) / "dist" / "desktop")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "dist" / "desktop"
            src.mkdir(parents=True)
            exe = src / "bidar-app.D42.exe"
            exe.write_bytes(self.exe_path.read_bytes())
            (src / "bidar-app.D42.exe.sha256").write_text("0" * 64 + "  bidar-app.D42.exe\n")
            with self.assertRaisesRegex(RuntimeError, "Sidecar"):
                gate.verify_artifact_matches_metadata(self.meta, src)

    def test_authorize_requires_master_signature_and_mocked_pr_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            signature = release_auth.sign_trigger(
                self.KEY,
                release_id=self.RELEASE_ID,
                pr_number=7,
                pr_head_sha=self.HEAD,
                requested_by="vps-operator",
                triggered_at=self.TRIGGERED_AT,
            )
            env = self._base_env(tmp, TRIGGER_SIGNATURE=signature)
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(gate.gh, "get_pr", return_value={"number": 7}),
                mock.patch.object(gate.gh, "validate_pr_structure") as validate_pr,
                mock.patch.object(
                    gate.gh,
                    "assert_pr_approved_and_mergeable",
                    return_value={"reviewDecision": "APPROVED", "mergeable": "MERGEABLE"},
                ) as assert_pr,
            ):
                gate.run_authorize("owner", "repo")
            validate_pr.assert_called_once()
            assert_pr.assert_called_once_with("owner", "repo", 7, self.HEAD)
            summary = json.loads((Path(tmp) / "authorization.json").read_text())
            self.assertTrue(summary["ok"])
            self.assertEqual(summary["release_id"], self.RELEASE_ID)

            with (
                mock.patch.dict(os.environ, dict(env, CIRCLE_BRANCH="feature"), clear=True),
                self.assertRaisesRegex(RuntimeError, "master required"),
            ):
                gate.run_authorize("owner", "repo")

            bad_env = dict(env, TRIGGER_SIGNATURE="0" * 64)
            with (
                mock.patch.dict(os.environ, bad_env, clear=True),
                self.assertRaisesRegex(RuntimeError, "invalid"),
            ):
                gate.run_authorize("owner", "repo")

    def test_release_gate_enforces_monotonic_and_pr(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._base_env(tmp)
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(version_utils, "fetch_production_latest", return_value="D41"),
                mock.patch.object(gate.gh, "get_pr", return_value={"number": 7}),
                mock.patch.object(gate.gh, "validate_pr_structure"),
                mock.patch.object(
                    gate.gh,
                    "assert_pr_approved_and_mergeable",
                    return_value={"reviewDecision": "APPROVED", "mergeable": "MERGEABLE"},
                ),
            ):
                gate.run_pr_gate("owner", "repo")
            summary = json.loads((Path(tmp) / "release-gate.json").read_text())
            self.assertEqual(summary["production_latest"], "D41")
            self.assertEqual(summary["version"], "D42")

        for latest in ("D42", "D43"):
            with tempfile.TemporaryDirectory() as tmp:
                env = self._base_env(tmp)
                with (
                    mock.patch.dict(os.environ, env, clear=True),
                    mock.patch.object(version_utils, "fetch_production_latest", return_value=latest),
                    mock.patch.object(gate.gh, "get_pr") as get_pr,
                    self.assertRaises(version_utils.VersionGuardError),
                ):
                    gate.run_pr_gate("owner", "repo")
                get_pr.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            env = self._base_env(tmp, CIRCLE_BRANCH="feature")
            with (
                mock.patch.dict(os.environ, env, clear=True),
                self.assertRaisesRegex(RuntimeError, "master required"),
            ):
                gate.run_pr_gate("owner", "repo")


if __name__ == "__main__":
    unittest.main()
