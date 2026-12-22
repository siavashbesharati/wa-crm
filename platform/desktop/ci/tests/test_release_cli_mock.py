"""Mock end-to-end tests for the VPS -> CircleCI -> VPS release flow."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

CI_DIR = Path(__file__).resolve().parents[1]
REPO = CI_DIR.parents[2]
sys.path.insert(0, str(CI_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bidar_release  # noqa: E402
import release_auth  # noqa: E402
import verify_pr_state as gate  # noqa: E402
from support import LocalHTTPServer, sha256_file  # noqa: E402


class ReleaseCliMockTests(unittest.TestCase):
    KEY = "test-trigger-hmac-key-0123456789abcdef"
    TOKEN = "test-circleci-token-value"

    def setUp(self):
        self.tmp_obj = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmp_obj.name)
        self.repo = self.tmp / "repo"
        self.remote = self.tmp / "remote.git"
        self.state_dir = self.tmp / "state"
        self.config_dir = self.tmp / "config"
        self.token_file = self.tmp / "circleci-token"
        self.hmac_file = self.tmp / "trigger-hmac"
        self.token_file.write_text(self.TOKEN + "\n", encoding="utf-8")
        self.hmac_file.write_text(self.KEY + "\n", encoding="utf-8")
        os.chmod(self.token_file, 0o600)
        os.chmod(self.hmac_file, 0o600)
        self._setup_repo()
        self.exe_size = 40 * 1024 * 1024 + 77
        self.exe_payload = b"\0" * self.exe_size
        self.exe_sha = self._zero_sha256(self.exe_size)
        self.deploy_calls = []
        self.verify_calls = []
        self.server_state = {
            "trigger_count": 0,
            "params": None,
            "trigger_status": 200,
            "pipeline_state": "success",
            "workflow_status": "success",
            "prod_latest": "D0",
            "deploy_fail": False,
            "head": self.head,
            "base": None,
        }
        self.server = LocalHTTPServer(self._handler)
        self.server.__enter__()
        self.server_state["base"] = self.server.base

    def tearDown(self):
        self.server.__exit__(None, None, None)
        self.tmp_obj.cleanup()

    @staticmethod
    def _zero_sha256(size):
        digest = hashlib.sha256()
        remaining = size
        chunk = b"\0" * (1024 * 1024)
        while remaining > 0:
            piece = chunk if remaining >= len(chunk) else chunk[:remaining]
            digest.update(piece)
            remaining -= len(piece)
        return digest.hexdigest()

    def _setup_repo(self):
        subprocess.run(["git", "init", "--bare", "-q", str(self.remote)], check=True)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "checkout", "-q", "-b", "master"], check=True)
        for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid")):
            subprocess.run(["git", "-C", str(self.repo), "config", key, value], check=True)
        (self.repo / ".circleci").mkdir(parents=True)
        shutil.copy2(REPO / ".circleci" / "config.yml", self.repo / ".circleci" / "config.yml")
        dest_ci = self.repo / "platform" / "desktop" / "ci"
        dest_ci.mkdir(parents=True)
        for path in CI_DIR.iterdir():
            if path.is_file():
                shutil.copy2(path, dest_ci / path.name)
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "initial"], check=True)
        self.head = subprocess.run(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"],
            check=True,
            text=True,
            capture_output=True,
        ).stdout.strip()
        subprocess.run(["git", "-C", str(self.repo), "checkout", "-q", "-b", "release/test"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "remote", "add", "origin", str(self.remote)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "push", "-q", "origin", "master"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "push", "-q", "origin", "release/test"], check=True)
        subprocess.run(
            ["git", f"--git-dir={self.remote}", "update-ref", "refs/pull/1/head", self.head],
            check=True,
        )

    def _handler(self, req, item):
        state = self.server_state
        path = req.path
        if path == "/api/v2/me":
            req.send_json({"login": "mock-user"})
        elif path == "/api/v2/project/gh/owner/repo/pipeline" and item["method"] == "POST":
            state["trigger_count"] += 1
            body = json.loads(item["body"].decode())
            state["params"] = body.get("parameters")
            if state["trigger_status"] != 200:
                req.send_json({"message": "mock trigger failure"}, status=state["trigger_status"])
                return
            req.send_json({"id": "pipe-1", "number": 7})
        elif path == "/api/v2/pipeline/pipe-1":
            req.send_json(
                {
                    "id": "pipe-1",
                    "state": state["pipeline_state"],
                    "number": 7,
                    "project_slug": "gh/owner/repo",
                }
            )
        elif path == "/api/v2/pipeline/pipe-1/workflow":
            req.send_json(
                {
                    "items": [
                        {
                            "id": "wf-1",
                            "name": "desktop_release",
                            "status": state["workflow_status"],
                        }
                    ]
                }
            )
        elif path == "/api/v2/workflow/wf-1/job":
            jobs = []
            for number, name in enumerate(bidar_release.EXPECTED_JOBS, start=101):
                jobs.append(
                    {
                        "id": f"job-{number}",
                        "name": name,
                        "status": "success",
                        "job_number": number,
                    }
                )
            req.send_json({"items": jobs})
        elif path == "/api/v2/project/gh/owner/repo/102/artifacts":
            params = state["params"]
            base = state["base"]
            version = "D1"
            req.send_json(
                {
                    "items": [
                        {
                            "path": "artifacts/metadata.json",
                            "url": base + "/artifacts/metadata.json",
                        },
                        {
                            "path": f"dist/desktop/bidar-app.{version}.exe",
                            "url": base + f"/artifacts/bidar-app.{version}.exe",
                        },
                        {
                            "path": f"dist/desktop/bidar-app.{version}.exe.sha256",
                            "url": base + f"/artifacts/bidar-app.{version}.exe.sha256",
                        },
                    ]
                }
            )
        elif path == "/artifacts/metadata.json":
            params = state["params"]
            meta = {
                "version": "D1",
                "commit_sha": state["head"],
                "sha256": self.exe_sha,
                "size_bytes": self.exe_size,
                "pr_number": params["pr_number"],
                "release_id": params["release_id"],
                "requested_by": params["requested_by"],
                "triggered_at": params["triggered_at"],
                "built_at": "2026-12-22T11:55:00Z",
            }
            req.send_json(meta)
        elif path == "/artifacts/bidar-app.D1.exe":
            req.send_bytes(self.exe_payload, headers={"Content-Type": "application/octet-stream"})
        elif path == "/artifacts/bidar-app.D1.exe.sha256":
            sidecar = f"{self.exe_sha}  bidar-app.D1.exe\n".encode()
            req.send_bytes(sidecar, headers={"Content-Type": "text/plain"})
        elif path == "/api/desktop/releases":
            req.send_json({"ok": True, "latest": state["prod_latest"]})
        else:
            req.send_json({"message": "not found"}, 404)

    def _fake_deploy(self, app_dir, artifact_dir, meta, run_key):
        self.deploy_calls.append(
            {
                "app_dir": Path(app_dir),
                "artifact_dir": Path(artifact_dir),
                "meta": dict(meta),
                "run_key": run_key,
            }
        )
        exe = Path(artifact_dir) / f"bidar-app.{meta['version']}.exe"
        self.assertTrue(exe.is_file())
        self.assertEqual(sha256_file(exe), meta["sha256"])
        if self.server_state["deploy_fail"]:
            raise RuntimeError("mock local deploy failed; rollback attempted")
        self.server_state["prod_latest"] = meta["version"]

    def _fake_verify(self, meta, artifact_dir, *, base, github_repository=None):
        self.verify_calls.append(
            {
                "meta": dict(meta),
                "artifact_dir": Path(artifact_dir),
                "base": base,
                "github_repository": github_repository,
            }
        )
        exe = Path(artifact_dir) / f"bidar-app.{meta['version']}.exe"
        self.assertTrue(exe.is_file())
        self.assertEqual(meta["commit_sha"], self.head)
        return {"ok": True}

    def _run_cli(self, extra_args=None):
        args = [
            "release",
            "--repo",
            str(self.repo),
            "--remote",
            "origin",
            "--project-slug",
            "gh/owner/repo",
            "--api-base",
            self.server.base,
            "--production-url",
            self.server.base,
            "--requested-by",
            "vps-operator",
            "--app-dir",
            str(self.repo),
            "--token-file",
            str(self.token_file),
            "--trigger-key-file",
            str(self.hmac_file),
            "--interval",
            "0.01",
            "--timeout",
            "5",
        ]
        args.extend(extra_args or [])
        env = {
            "BIDAR_STATE_DIR": str(self.state_dir),
            "BIDAR_CONFIG_DIR": str(self.config_dir),
            "CIRCLECI_TOKEN": "",
            "BIDAR_TRIGGER_HMAC_KEY": "",
            "BIDAR_TRIGGER_HMAC_KEY_FILE": "",
            "GITHUB_TOKEN": "",
            "GH_TOKEN": "",
        }
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.dict(os.environ, env, clear=False),
            mock.patch.object(
                bidar_release.deploy_local, "deploy_local", side_effect=self._fake_deploy
            ),
            mock.patch.object(
                bidar_release.verify_production,
                "verify_production",
                side_effect=self._fake_verify,
            ),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            rc = bidar_release.main(args)
        return rc, stdout.getvalue(), stderr.getvalue()

    def test_full_release_cycle_and_idempotency(self):
        rc, out, err = self._run_cli(["--yes"])
        combined = out + err
        self.assertEqual(rc, 0, combined)
        self.assertIn("PASS release complete", out)
        self.assertEqual(self.server_state["trigger_count"], 1)
        params = self.server_state["params"]
        self.assertTrue(params["release_requested"])
        self.assertEqual(params["pr_number"], 1)
        self.assertEqual(params["pr_head_sha"], self.head)
        self.assertEqual(params["requested_by"], "vps-operator")
        release_auth.verify_trigger(
            self.KEY,
            release_id=params["release_id"],
            pr_number=params["pr_number"],
            pr_head_sha=params["pr_head_sha"],
            requested_by=params["requested_by"],
            triggered_at=params["triggered_at"],
            signature=params["trigger_signature"],
        )
        self.assertEqual(len(self.deploy_calls), 1)
        self.assertEqual(self.deploy_calls[0]["meta"]["version"], "D1")
        self.assertEqual(len(self.verify_calls), 1)
        self.assertEqual(self.verify_calls[0]["github_repository"], "gh/owner/repo")
        self.assertNotIn(self.TOKEN, combined)
        self.assertNotIn(self.KEY, combined)
        self.assertNotIn(params["trigger_signature"], combined)
        state_path = bidar_release.state_path_for(self.state_dir, self.repo)
        self.assertEqual(os.stat(state_path).st_mode & 0o777, 0o600)
        state_text = state_path.read_text()
        self.assertNotIn(self.TOKEN, state_text)
        self.assertNotIn(self.KEY, state_text)
        state = json.loads(state_text)
        self.assertEqual(state["pipeline_id"], "pipe-1")
        self.assertEqual(state["result"], "passed")
        self.assertEqual(state["pipeline_result"], "passed")
        self.assertEqual(state["deploy_status"], "passed")
        self.assertEqual(state["verify_status"], "passed")
        self.assertEqual(
            state["jobs"],
            {name: "success" for name in bidar_release.EXPECTED_JOBS},
        )

        rc2, out2, err2 = self._run_cli(["--yes"])
        self.assertEqual(rc2, 0, out2 + err2)
        self.assertEqual(self.server_state["trigger_count"], 1)
        self.assertEqual(len(self.deploy_calls), 1)
        self.assertEqual(len(self.verify_calls), 1)

    def test_deploy_failure_then_resume_without_duplicate_trigger(self):
        self.server_state["deploy_fail"] = True
        rc, out, err = self._run_cli(["--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("Local VPS deployment failed", err)
        self.assertEqual(self.server_state["trigger_count"], 1)
        self.assertEqual(len(self.deploy_calls), 1)
        self.assertEqual(len(self.verify_calls), 0)
        state = bidar_release.load_state(self.state_dir, self.repo)
        self.assertEqual(state["deploy_status"], "failed")
        self.assertEqual(state["verify_status"], "pending")
        self.assertEqual(state["pipeline_result"], "passed")
        self.assertEqual(state["result"], "failed")

        self.server_state["deploy_fail"] = False
        rc2, out2, err2 = self._run_cli(["--yes"])
        self.assertEqual(rc2, 0, out2 + err2)
        self.assertIn("resuming VPS-local deployment/verification", out2)
        self.assertEqual(self.server_state["trigger_count"], 1)
        self.assertEqual(len(self.deploy_calls), 2)
        self.assertEqual(len(self.verify_calls), 1)
        state2 = bidar_release.load_state(self.state_dir, self.repo)
        self.assertEqual(state2["result"], "passed")
        self.assertEqual(state2["deploy_status"], "passed")
        self.assertEqual(state2["verify_status"], "passed")

    def test_dry_run_makes_no_trigger_state_or_deploy_side_effects(self):
        rc, out, err = self._run_cli(["--dry-run"])
        combined = out + err
        self.assertEqual(rc, 0, combined)
        self.assertIn("trigger_signature: <redacted", out)
        self.assertEqual(self.server_state["trigger_count"], 0)
        self.assertEqual(len(self.deploy_calls), 0)
        self.assertEqual(len(self.verify_calls), 0)
        self.assertFalse(bidar_release.state_path_for(self.state_dir, self.repo).exists())
        self.assertNotIn(self.TOKEN, combined)
        self.assertNotIn(self.KEY, combined)

    def test_monotonic_guard_blocks_before_trigger_even_with_rerun(self):
        self.server_state["prod_latest"] = "D1"
        rc, out, err = self._run_cli(["--yes", "--rerun"])
        self.assertEqual(rc, 1)
        self.assertIn("Monotonic version guard", err)
        self.assertEqual(self.server_state["trigger_count"], 0)
        self.assertEqual(len(self.deploy_calls), 0)

    def test_trigger_uncertain_blocks_duplicate_without_rerun(self):
        self.server_state["trigger_status"] = 500
        rc, out, err = self._run_cli(["--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("trigger outcome is uncertain", err)
        self.assertEqual(self.server_state["trigger_count"], 1)
        state = bidar_release.load_state(self.state_dir, self.repo)
        self.assertEqual(state["status"], "trigger_uncertain")
        self.assertEqual(state["result"], "uncertain")
        self.assertIsNone(state["pipeline_id"])

        rc2, out2, err2 = self._run_cli(["--yes"])
        self.assertEqual(rc2, 1)
        self.assertIn("unconfirmed", err2)
        self.assertEqual(self.server_state["trigger_count"], 1)

    def test_status_reports_jobs_and_local_phases_without_secrets(self):
        rc, out, err = self._run_cli(["--yes"])
        self.assertEqual(rc, 0, out + err)
        status_args = [
            "status",
            "pipe-1",
            "--repo",
            str(self.repo),
            "--api-base",
            self.server.base,
            "--token-file",
            str(self.token_file),
        ]
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.dict(
                os.environ,
                {"BIDAR_STATE_DIR": str(self.state_dir), "BIDAR_CONFIG_DIR": str(self.config_dir)},
                clear=False,
            ),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            status_rc = bidar_release.main(status_args)
        status_out = stdout.getvalue()
        self.assertEqual(status_rc, 0, status_out + stderr.getvalue())
        self.assertIn("state=success", status_out)
        self.assertIn("Local VPS deploy: passed", status_out)
        self.assertIn("Local production verification: passed", status_out)
        self.assertIn("Local release result: passed", status_out)
        for name in bidar_release.EXPECTED_JOBS:
            self.assertIn(name, status_out)
        self.assertNotIn(self.TOKEN, status_out + stderr.getvalue())
        self.assertNotIn(self.KEY, status_out + stderr.getvalue())

    def test_release_tree_blocks_github_actions_bidar_cmd_and_sensitive_dirty_paths(self):
        bidar_release.validate_release_tree(self.repo, [])
        workflows = self.repo / ".github" / "workflows"
        workflows.mkdir(parents=True)
        (workflows / "evil.yml").write_text("name: evil\n", encoding="utf-8")
        try:
            with self.assertRaisesRegex(RuntimeError, "GitHub Actions workflow"):
                bidar_release.validate_release_tree(self.repo, [])
        finally:
            shutil.rmtree(self.repo / ".github", ignore_errors=True)
        cmd = self.repo / "platform" / "desktop" / "ci" / "bidar.cmd"
        cmd.write_text("@echo off\n", encoding="utf-8")
        try:
            with self.assertRaisesRegex(RuntimeError, "bidar.cmd"):
                bidar_release.validate_release_tree(self.repo, [])
        finally:
            cmd.unlink(missing_ok=True)
        with self.assertRaisesRegex(RuntimeError, "sensitive"):
            bidar_release.validate_release_tree(
                self.repo, [("??", "platform/api/.local/token.txt")]
            )


if __name__ == "__main__":
    unittest.main()
