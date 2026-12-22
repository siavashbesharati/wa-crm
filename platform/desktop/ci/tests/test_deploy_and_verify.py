"""Local mock tests for VPS-local deploy, deploy_remote rollback, and production verification."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy_local  # noqa: E402
import verify_production  # noqa: E402
from support import LocalHTTPServer, make_exe, make_metadata, sha256_file  # noqa: E402


class DeployLocalTests(unittest.TestCase):
    def _meta(self, tmp: Path):
        exe = tmp / "bidar-app.D42.exe"
        digest, size = make_exe(exe, size=1024, marker=b"A")
        meta = make_metadata(
            version="D42",
            commit_sha="b" * 40,
            sha256=digest,
            size_bytes=size,
        )
        return tmp, exe, meta

    def test_stages_artifact_strips_secrets_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            artifact_dir, _, meta = self._meta(tmp)

            def fake_run(cmd, check, env):
                self.assertFalse(check)
                self.assertEqual(cmd[:2], ["bash", str(Path(deploy_local.__file__).with_name("deploy_remote.sh"))])
                self.assertEqual(cmd[2], str(tmp))
                self.assertRegex(cmd[3], r"^/tmp/bidar-release-D42-run123-")
                self.assertEqual(cmd[4], "bidar-app.D42.exe")
                self.assertEqual(cmd[5], "D42")
                self.assertEqual(cmd[6], meta["commit_sha"])
                self.assertEqual(cmd[7], meta["sha256"])
                self.assertEqual(cmd[8], "7")
                self.assertEqual(cmd[9], "run123")
                stage = Path(cmd[3])
                self.assertTrue((stage / "bidar-app.D42.exe").is_file())
                self.assertTrue((stage / "bidar-app.D42.exe.sha256").is_file())
                for secret in deploy_local._SECRET_ENV_NAMES:
                    self.assertNotIn(secret, env)
                self.assertEqual(env.get("GIT_TERMINAL_PROMPT"), "0")
                self.assertEqual(env.get("SAFE_VAR"), "kept")
                return subprocess.CompletedProcess(cmd, 0)

            env = {name: "secret-value" for name in deploy_local._SECRET_ENV_NAMES}
            env["SAFE_VAR"] = "kept"
            with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(
                deploy_local.subprocess, "run", side_effect=fake_run
            ):
                deploy_local.deploy_local(tmp, artifact_dir, meta, "run123")
            self.assertFalse(list(Path("/tmp").glob("bidar-release-D42-run123-*")))

    def test_failure_and_validation(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            artifact_dir, _, meta = self._meta(tmp)
            with self.assertRaisesRegex(RuntimeError, "Invalid deployment run key"):
                deploy_local.deploy_local(tmp, artifact_dir, meta, "bad key")
            with mock.patch.object(
                deploy_local.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 1),
            ):
                with self.assertRaisesRegex(RuntimeError, "rollback"):
                    deploy_local.deploy_local(tmp, artifact_dir, meta, "run456")
            with self.assertRaisesRegex(RuntimeError, "missing"):
                deploy_local.deploy_local(tmp, tmp / "missing", meta, "run789")
            with self.assertRaisesRegex(RuntimeError, "absolute"):
                deploy_local.deploy_local("relative", artifact_dir, meta, "run789")


class DeployRemoteShellTests(unittest.TestCase):
    SCRIPT = Path(deploy_local.__file__).with_name("deploy_remote.sh")

    def _setup_sandbox(self, tmp: Path):
        app = tmp / "app"
        remote = tmp / "remote.git"
        stubs = tmp / "bin"
        stubs.mkdir()
        docker_log = tmp / "docker.log"
        deploy_log = tmp / "deploy.log"

        subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "master", str(app)], check=True)
        for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid")):
            subprocess.run(["git", "-C", str(app), "config", key, value], check=True)
        (app / "platform" / "desktop" / "releases").mkdir(parents=True)
        (app / "platform" / "desktop" / "releases" / ".gitkeep").write_text("")
        (app / "platform" / "desktop" / "fetch-release.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
        (app / "platform" / "desktop" / "deploy-server.sh").write_text(
            "#!/usr/bin/env bash\n"
            "if [ \"${BIDAR_TEST_FAIL_DEPLOY:-0}\" = \"1\" ]; then\n"
            "  echo deploy-failed >&2\n"
            "  exit 1\n"
            "fi\n"
            "echo deployed >> \"$BIDAR_TEST_DEPLOY_LOG\"\n"
        )
        (app / "file.txt").write_text("one\n")
        subprocess.run(["git", "-C", str(app), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(app), "commit", "-q", "-m", "first"], check=True)
        prev_head = subprocess.run(
            ["git", "-C", str(app), "rev-parse", "HEAD"], check=True, text=True, capture_output=True
        ).stdout.strip()

        subprocess.run(["git", "-C", str(app), "checkout", "-q", "-b", "feature"], check=True)
        (app / "file.txt").write_text("two\n")
        subprocess.run(["git", "-C", str(app), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(app), "commit", "-q", "-m", "second"], check=True)
        new_head = subprocess.run(
            ["git", "-C", str(app), "rev-parse", "HEAD"], check=True, text=True, capture_output=True
        ).stdout.strip()
        version = "D" + subprocess.run(
            ["git", "-C", str(app), "rev-list", "--count", new_head],
            check=True,
            text=True,
            capture_output=True,
        ).stdout.strip()
        subprocess.run(["git", "-C", str(app), "checkout", "-q", "master"], check=True)
        subprocess.run(["git", "-C", str(app), "remote", "add", "origin", str(remote)], check=True)
        subprocess.run(["git", "-C", str(app), "push", "-q", "origin", "master"], check=True)
        subprocess.run(["git", "-C", str(app), "push", "-q", "origin", "feature"], check=True)
        subprocess.run(
            ["git", f"--git-dir={remote}", "update-ref", "refs/pull/1/head", new_head], check=True
        )
        subprocess.run(["git", "-C", str(app), "fetch", "-q", "origin"], check=True)

        docker_stub = stubs / "docker"
        docker_stub.write_text(
            "#!/usr/bin/env bash\n"
            "echo \"$*\" >> \"$DOCKER_LOG\"\n"
            "if [ \"$1\" = image ] && [ \"$2\" = inspect ] && [ \"$3\" = -f ]; then\n"
            "  echo sha256:old-image\n"
            "fi\n"
            "exit 0\n"
        )
        docker_stub.chmod(0o755)
        curl_stub = stubs / "curl"
        curl_stub.write_text("#!/usr/bin/env bash\nprintf '%s' '{\"ok\":true,\"read_only\":false}'\n")
        curl_stub.chmod(0o755)

        stage = Path(tempfile.mkdtemp(prefix=f"bidar-release-{version}-test-", dir="/tmp"))
        exe_name = f"bidar-app.{version}.exe"
        payload = b"fake-exe-for-rollback-test"
        exe = stage / exe_name
        exe.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        (stage / (exe_name + ".sha256")).write_text(f"{digest}  {exe_name}\n")
        return {
            "app": app,
            "stubs": stubs,
            "stage": stage,
            "exe_name": exe_name,
            "version": version,
            "sha": digest,
            "new_head": new_head,
            "prev_head": prev_head,
            "docker_log": docker_log,
            "deploy_log": deploy_log,
        }

    def _run(self, sandbox: dict, *, fail: bool = False):
        env = os.environ.copy()
        env["PATH"] = str(sandbox["stubs"]) + os.pathsep + env.get("PATH", "")
        env["DOCKER_LOG"] = str(sandbox["docker_log"])
        env["BIDAR_TEST_DEPLOY_LOG"] = str(sandbox["deploy_log"])
        env["BIDAR_TEST_FAIL_DEPLOY"] = "1" if fail else "0"
        env["BIDAR_HEALTH_URL"] = "http://127.0.0.1:9/api/health"
        cmd = [
            "bash",
            str(self.SCRIPT),
            str(sandbox["app"]),
            str(sandbox["stage"]),
            sandbox["exe_name"],
            sandbox["version"],
            sandbox["new_head"],
            sandbox["sha"],
            "1",
            "runtest",
        ]
        return subprocess.run(cmd, env=env, text=True, capture_output=True, timeout=60)

    def test_success_places_release_and_syntax(self):
        syntax = subprocess.run(["bash", "-n", str(self.SCRIPT)], capture_output=True)
        self.assertEqual(syntax.returncode, 0)
        with tempfile.TemporaryDirectory() as raw:
            sandbox = self._setup_sandbox(Path(raw))
            result = self._run(sandbox)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS deploy", result.stdout)
            release = sandbox["app"] / "platform" / "desktop" / "releases" / sandbox["exe_name"]
            self.assertTrue(release.is_file())
            self.assertEqual(sha256_file(release), sandbox["sha"])
            head = subprocess.run(
                ["git", "-C", str(sandbox["app"]), "rev-parse", "HEAD"],
                check=True,
                text=True,
                capture_output=True,
            ).stdout.strip()
            self.assertEqual(head, sandbox["new_head"])
            self.assertFalse(sandbox["stage"].exists())

    def test_failure_rolls_back_checkout_and_quarantines_release(self):
        with tempfile.TemporaryDirectory() as raw:
            sandbox = self._setup_sandbox(Path(raw))
            result = self._run(sandbox, fail=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("restoring previous release", result.stderr)
            self.assertIn("Restored server checkout", result.stderr)
            self.assertIn("Rollback health check passed", result.stderr)
            head = subprocess.run(
                ["git", "-C", str(sandbox["app"]), "rev-parse", "HEAD"],
                check=True,
                text=True,
                capture_output=True,
            ).stdout.strip()
            self.assertEqual(head, sandbox["prev_head"])
            releases = sandbox["app"] / "platform" / "desktop" / "releases"
            self.assertFalse((releases / sandbox["exe_name"]).exists())
            quarantine = list((sandbox["app"] / ".build" / "ci-rollback").iterdir())
            self.assertEqual(len(quarantine), 1)
            self.assertTrue((quarantine[0] / sandbox["exe_name"]).is_file())
            log = sandbox["docker_log"].read_text()
            self.assertIn("compose up -d --no-deps --force-recreate api web", log)
            self.assertFalse(sandbox["stage"].exists())


class ProductionVerifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.artifact_dir = Path(cls.tmp.name) / "dist" / "desktop"
        cls.exe = cls.artifact_dir / "bidar-app.D42.exe"
        cls.sha, cls.size = make_exe(cls.exe)
        cls.payload = cls.exe.read_bytes()
        cls.meta = make_metadata(
            version="D42",
            commit_sha="b" * 40,
            sha256=cls.sha,
            size_bytes=cls.size,
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _handler(self, state):
        exe_name = "bidar-app.D42.exe"
        size = self.size
        sha = self.sha
        payload = self.payload

        def handler(req, item):
            path = req.path
            if path == "/api/health":
                req.send_json(
                    {
                        "ok": True,
                        "read_only": False,
                        "edition": "hosted",
                        "schema_version": 12,
                    }
                )
            elif path == "/api/desktop/releases":
                state["release_calls"] = state.get("release_calls", 0) + 1
                latest = state.get("latest", "D42")
                req.send_json(
                    {
                        "ok": True,
                        "latest": latest,
                        "count": 1,
                        "releases": [
                            {
                                "version": "D42",
                                "filename": exe_name,
                                "sha256": sha,
                                "size_bytes": size,
                                "download_url": "/api/desktop/download/D42",
                            }
                        ],
                    }
                )
            elif path in ("/api/desktop/download/D42", "/api/desktop/download/latest"):
                if state.get("corrupt_download"):
                    req.send_bytes(b"corrupt", status=200)
                    return
                headers = {
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                    "Content-Disposition": f'attachment; filename="{exe_name}"',
                    "Content-Type": "application/octet-stream",
                }
                if state.get("missing_nosniff"):
                    headers.pop("X-Content-Type-Options")
                req.send_bytes(payload, headers=headers)
            elif path == "/":
                req.send_bytes(
                    b'<html><body><script src="/_next/static/chunks/app.js"></script></body></html>',
                    headers={"Content-Type": "text/html"},
                )
            elif path == "/_next/static/chunks/app.js":
                req.send_bytes(b'const release={"version":"D42"};', headers={"Content-Type": "application/javascript"})
            else:
                req.send_bytes(b"not found", status=404)

        return handler

    def test_verify_production_success_and_optional_github_crosscheck(self):
        state = {}
        with (
            LocalHTTPServer(self._handler(state)) as server,
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "", "GH_TOKEN": ""}, clear=False),
            mock.patch("sys.stdout"),
        ):
            result = verify_production.verify_production(
                self.meta,
                self.artifact_dir,
                base=server.base,
                attempts=2,
                delay=0.01,
                github_repository="gh/owner/repo",
            )
        self.assertTrue(result["ok"])
        self.assertFalse(result["github_release_verified"])
        self.assertIsNone(result["github_release"])
        self.assertEqual(result["downloads"]["version"]["sha256"], self.sha)
        self.assertEqual(result["downloads"]["latest"]["size_bytes"], self.size)

        with (
            LocalHTTPServer(self._handler({})) as server,
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}, clear=False),
            mock.patch.object(
                verify_production.gh,
                "verify_release_readonly",
                return_value={"tag": "desktop-D42", "assets": ["a"]},
            ) as verify_gh,
            mock.patch("sys.stdout"),
        ):
            result = verify_production.verify_production(
                self.meta,
                self.artifact_dir,
                base=server.base,
                attempts=2,
                delay=0.01,
                github_repository="gh/owner/repo",
            )
        self.assertTrue(result["ok"])
        self.assertTrue(result["github_release_verified"])
        verify_gh.assert_called_once_with(
            "owner", "repo", "D42", self.sha, "b" * 40, expected_size=self.size
        )

    def test_verify_production_rejects_mismatches(self):
        with (
            LocalHTTPServer(self._handler({"latest": "D41"})) as server,
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "", "GH_TOKEN": ""}, clear=False),
            mock.patch("sys.stdout"),
        ):
            with self.assertRaisesRegex(RuntimeError, "latest release"):
                verify_production.verify_production(
                    self.meta,
                    self.artifact_dir,
                    base=server.base,
                    attempts=1,
                    delay=0.01,
                )
        with (
            LocalHTTPServer(self._handler({"corrupt_download": True})) as server,
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "", "GH_TOKEN": ""}, clear=False),
            mock.patch("sys.stdout"),
        ):
            with self.assertRaises(Exception):
                verify_production.verify_production(
                    self.meta,
                    self.artifact_dir,
                    base=server.base,
                    attempts=1,
                    delay=0.01,
                )
        with (
            LocalHTTPServer(self._handler({"missing_nosniff": True})) as server,
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "", "GH_TOKEN": ""}, clear=False),
            mock.patch("sys.stdout"),
        ):
            with self.assertRaisesRegex(RuntimeError, "X-Content-Type-Options"):
                verify_production.verify_production(
                    self.meta,
                    self.artifact_dir,
                    base=server.base,
                    attempts=1,
                    delay=0.01,
                )


if __name__ == "__main__":
    unittest.main()
