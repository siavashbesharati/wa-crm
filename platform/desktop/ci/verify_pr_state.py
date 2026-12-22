#!/usr/bin/env python3
"""Authorization and PR approval/mergeability gates for the CircleCI pipeline.

Modes:
  authorize     verify the signed VPS release trigger and PR shape/approval before building
  release-gate  require approved + mergeable PR, unchanged head, matching artifact metadata,
                and a version strictly newer than production latest
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_utils as gh  # noqa: E402
import release_auth  # noqa: E402
import version_utils  # noqa: E402


def env_int(name: str) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not re.fullmatch(r"[0-9]+", raw):
        raise RuntimeError(f"{name} must be set to a positive integer")
    value = int(raw)
    if value <= 0:
        raise RuntimeError(f"{name} must be positive")
    return value


def env_str(name: str) -> str:
    value = (os.environ.get(name) or "").strip()
    if not value:
        raise RuntimeError(f"{name} is required")
    return value


def write_summary(name: str, data: dict) -> None:
    out_dir = os.environ.get("CI_ARTIFACTS_DIR") or "ci-artifacts"
    path = Path(out_dir)
    path.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        **data,
    }
    (path / name).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def require_master() -> None:
    branch = (os.environ.get("CIRCLE_BRANCH") or "").strip()
    if branch != "master":
        raise RuntimeError(f"Refusing to run trusted pipeline job on branch {branch!r}; master required")


def load_metadata(path: str | Path | None = None) -> dict:
    metadata_path = Path(path) if path is not None else Path(os.environ.get("METADATA_PATH") or "artifacts/metadata.json")
    if not metadata_path.is_file():
        raise RuntimeError(f"Build metadata is missing: {metadata_path}")
    try:
        data = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Build metadata is unreadable or invalid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise RuntimeError("Build metadata is invalid")
    version = version_utils.validate_release_version(data.get("version"))
    commit = str(data.get("commit_sha") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise RuntimeError("Build metadata commit_sha is invalid")
    sha = str(data.get("sha256") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise RuntimeError("Build metadata sha256 is invalid")
    data["version"] = version
    data["commit_sha"] = commit
    data["sha256"] = sha
    try:
        pr_number = int(data.get("pr_number") or 0)
    except (TypeError, ValueError):
        pr_number = 0
    if pr_number <= 0:
        raise RuntimeError("Build metadata pr_number is invalid")
    data["pr_number"] = pr_number
    data["release_id"] = release_auth.validate_release_id(data.get("release_id"))
    data["requested_by"] = release_auth.normalize_requested_by(data.get("requested_by"))
    data["triggered_at"] = release_auth.validate_timestamp(data.get("triggered_at"))
    if "built_at" in data and not isinstance(data.get("built_at"), str):
        data["built_at"] = str(data.get("built_at"))
    return data


def verify_artifact_matches_metadata(meta: dict, artifact_dir: str | Path | None = None) -> Path:
    exe_name = f"bidar-app.{meta['version']}.exe"
    base_dir = Path(artifact_dir) if artifact_dir is not None else Path("dist/desktop")
    exe_path = base_dir / exe_name
    sidecar = Path(str(exe_path) + ".sha256")
    if not exe_path.is_file() or not sidecar.is_file():
        raise RuntimeError(f"Built artifact or sidecar missing for {exe_name}")
    size = exe_path.stat().st_size
    if size < 40 * 1024 * 1024:
        raise RuntimeError(f"Built artifact is too small ({size} bytes)")
    actual = gh.hash_file(exe_path)
    if actual != meta["sha256"]:
        raise RuntimeError("Built artifact SHA-256 does not match build metadata")
    sidecar_parts = sidecar.read_text(encoding="utf-8").strip().split()
    sidecar_hash = (sidecar_parts or [""])[0].lower()
    if sidecar_hash != meta["sha256"]:
        raise RuntimeError("Sidecar checksum does not match build metadata")
    if len(sidecar_parts) < 2 or sidecar_parts[1] != exe_name:
        raise RuntimeError("Sidecar filename does not match built artifact")
    if meta.get("size_bytes") is not None:
        try:
            declared_size = int(meta["size_bytes"])
        except (TypeError, ValueError):
            raise RuntimeError("Build metadata size_bytes is invalid") from None
        if declared_size != size:
            raise RuntimeError("Build metadata size_bytes does not match artifact")
    return exe_path


def verify_metadata_params(meta: dict, params: dict | None = None) -> None:
    def get_value(name: str) -> str:
        if params is not None:
            return str(params.get(name) or "").strip()
        return (os.environ.get(name) or "").strip()

    raw_pr = get_value("PR_NUMBER")
    if not re.fullmatch(r"[0-9]+", raw_pr):
        raise RuntimeError("PR_NUMBER must be set to a positive integer")
    pr_number = int(raw_pr)
    if pr_number <= 0:
        raise RuntimeError("PR_NUMBER must be positive")
    head_sha = get_value("PR_HEAD_SHA").lower()
    release_id = release_auth.validate_release_id(get_value("RELEASE_ID"))
    requested_by = release_auth.normalize_requested_by(get_value("REQUESTED_BY"))
    triggered_at = release_auth.validate_timestamp(get_value("TRIGGERED_AT"))
    if meta["pr_number"] != pr_number:
        raise RuntimeError(f"Metadata PR #{meta['pr_number']} != pipeline PR #{pr_number}")
    if meta["commit_sha"] != head_sha:
        raise RuntimeError("Metadata commit does not match pipeline PR_HEAD_SHA")
    if meta["release_id"] != release_id:
        raise RuntimeError("Metadata release_id does not match pipeline RELEASE_ID")
    if meta["requested_by"] != requested_by:
        raise RuntimeError("Metadata requested_by does not match pipeline REQUESTED_BY")
    if meta["triggered_at"] != triggered_at:
        raise RuntimeError("Metadata triggered_at does not match pipeline TRIGGERED_AT")


def _monotonic_gate(meta: dict) -> str:
    base = (os.environ.get("PRODUCTION_BASE_URL") or version_utils.DEFAULT_PRODUCTION_BASE_URL).strip()
    latest = version_utils.fetch_production_latest(base)
    version_utils.assert_monotonic_newer(meta["version"], latest)
    print(
        f"PASS monotonic version guard: {meta['version']} is newer than production latest "
        f"{latest or '<none>'}"
    )
    return latest


def run_authorize(owner: str, repo: str) -> None:
    require_master()
    pr_number = env_int("PR_NUMBER")
    head_sha = env_str("PR_HEAD_SHA").lower()
    release_id = release_auth.validate_release_id(env_str("RELEASE_ID"))
    requested_by = release_auth.normalize_requested_by(env_str("REQUESTED_BY"))
    triggered_at = release_auth.validate_timestamp(env_str("TRIGGERED_AT"))
    signature = env_str("TRIGGER_SIGNATURE")
    key = env_str("BIDAR_TRIGGER_HMAC_KEY")
    release_auth.verify_trigger(
        key,
        release_id=release_id,
        pr_number=pr_number,
        pr_head_sha=head_sha,
        requested_by=requested_by,
        triggered_at=triggered_at,
        signature=signature,
    )
    pr = gh.get_pr(owner, repo, pr_number)
    gh.validate_pr_structure(pr, owner=owner, repo=repo, expected_sha=head_sha)
    gate = gh.assert_pr_approved_and_mergeable(owner, repo, pr_number, head_sha)
    print(
        f"PASS authorize: signed trigger {release_id} by {requested_by}; "
        f"PR #{pr_number} head {head_sha} approved and mergeable"
    )
    write_summary(
        "authorization.json",
        {
            "ok": True,
            "release_id": release_id,
            "pr_number": pr_number,
            "pr_head_sha": head_sha,
            "requested_by": requested_by,
            "triggered_at": triggered_at,
            "review_decision": gate.get("reviewDecision"),
            "mergeable": gate.get("mergeable"),
            "merge_state_status": gate.get("mergeStateStatus"),
        },
    )


def run_pr_gate(owner: str, repo: str) -> None:
    require_master()
    meta = load_metadata()
    verify_metadata_params(meta)
    verify_artifact_matches_metadata(meta)
    production_latest = _monotonic_gate(meta)
    pr_number = meta["pr_number"]
    head_sha = meta["commit_sha"]
    pr = gh.get_pr(owner, repo, pr_number)
    gh.validate_pr_structure(pr, owner=owner, repo=repo, expected_sha=head_sha)
    gate = gh.assert_pr_approved_and_mergeable(owner, repo, pr_number, head_sha)
    print(
        f"PASS release-gate: PR #{pr_number} approved and mergeable at {head_sha}; "
        f"version {meta['version']} artifact sha256 {meta['sha256']}"
    )
    write_summary(
        "release-gate.json",
        {
            "ok": True,
            "pr_number": pr_number,
            "pr_head_sha": head_sha,
            "version": meta["version"],
            "sha256": meta["sha256"],
            "production_latest": production_latest,
            "review_decision": gate.get("reviewDecision"),
            "mergeable": gate.get("mergeable"),
            "merge_state_status": gate.get("mergeStateStatus"),
        },
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("authorize", "release-gate"), required=True)
    args = parser.parse_args()
    owner, repo = gh.owner_repo()
    if args.mode == "authorize":
        run_authorize(owner, repo)
    else:
        run_pr_gate(owner, repo)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
