#!/usr/bin/env python3
"""Deploy verified release artifacts locally on the production VPS.

The artifact has already been downloaded from CircleCI and verified against build
metadata. deploy_remote.sh performs the atomic placement, service restart, health
check, and automatic rollback on failure.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

_SECRET_ENV_NAMES = (
    "CIRCLECI_TOKEN",
    "BIDAR_TRIGGER_HMAC_KEY",
    "BIDAR_TRIGGER_HMAC_KEY_FILE",
    "GITHUB_TOKEN",
    "GH_TOKEN",
)


def validate_app_dir(path: str | Path) -> Path:
    raw = str(path)
    if not raw.startswith("/"):
        raise RuntimeError("Deploy app directory must be an absolute path")
    if ".." in raw or any(ch.isspace() for ch in raw):
        raise RuntimeError("Deploy app directory contains forbidden characters")
    app_dir = Path(raw)
    if not app_dir.is_dir():
        raise RuntimeError(f"Deploy app directory does not exist: {app_dir}")
    return app_dir


def _clean_env() -> dict[str, str]:
    env = os.environ.copy()
    for name in _SECRET_ENV_NAMES:
        env.pop(name, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def deploy_local(
    app_dir: str | Path,
    artifact_dir: str | Path,
    meta: dict,
    run_key: str,
) -> None:
    version = str(meta["version"])
    commit_sha = str(meta["commit_sha"]).lower()
    expected_sha = str(meta["sha256"]).lower()
    pr_number = int(meta["pr_number"])
    exe_name = f"bidar-app.{version}.exe"
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", run_key):
        raise RuntimeError("Invalid deployment run key")
    app_path = validate_app_dir(app_dir)
    exe_path = Path(artifact_dir) / exe_name
    sidecar_path = Path(str(exe_path) + ".sha256")
    if not exe_path.is_file() or not sidecar_path.is_file():
        raise RuntimeError(f"Verified release artifact is missing for {version}")
    script = Path(__file__).with_name("deploy_remote.sh")
    if not script.is_file():
        raise RuntimeError(f"Missing local deployment script: {script}")

    stage = Path(tempfile.mkdtemp(prefix=f"bidar-release-{version}-{run_key}-", dir="/tmp"))
    try:
        os.chmod(stage, 0o700)
        shutil.copy2(exe_path, stage / exe_name)
        shutil.copy2(sidecar_path, stage / (exe_name + ".sha256"))
        cmd = [
            "bash",
            str(script),
            str(app_path),
            str(stage),
            exe_name,
            version,
            commit_sha,
            expected_sha,
            str(pr_number),
            run_key,
        ]
        result = subprocess.run(cmd, check=False, env=_clean_env())
        if result.returncode != 0:
            raise RuntimeError(
                f"Local VPS deployment failed (deploy_remote.sh exit {result.returncode}); "
                "deploy_remote.sh attempted automatic rollback"
            )
    finally:
        shutil.rmtree(stage, ignore_errors=True)
