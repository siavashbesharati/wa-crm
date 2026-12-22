#!/usr/bin/env python3
"""Create or idempotently update the desktop-D<n> GitHub Release.

Safety rules:
  - An existing tag/release pointing at a different commit is never overwritten.
  - An existing asset with a different size/hash is never overwritten.
  - Re-running the same commit with the identical artifact is a no-op/safe update.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_utils as gh  # noqa: E402
import verify_pr_state as gate  # noqa: E402


def write_summary(data: dict) -> None:
    out_dir = os.environ.get("CI_ARTIFACTS_DIR") or "ci-artifacts"
    path = Path(out_dir)
    path.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        **data,
    }
    (path / "release.json").write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def wait_for_tag_commit(owner: str, repo: str, tag: str, expected: str) -> None:
    last = None
    for _ in range(5):
        last = gh.get_tag_commit(owner, repo, tag)
        if last == expected:
            return
        time.sleep(1)
    raise RuntimeError(f"Release tag {tag} resolves to {last or '<missing>'}, expected {expected}")


def ensure_asset(
    owner: str,
    repo: str,
    release: dict,
    upload_url: str,
    name: str,
    path: Path,
    expected_hash: str,
) -> str:
    local_size = path.stat().st_size
    existing = gh.find_release_asset(release, name)
    if existing:
        existing_size = int(existing.get("size") or 0)
        if existing_size != local_size:
            raise RuntimeError(
                f"Asset {name} already exists with size {existing_size} != {local_size}; "
                "refusing to overwrite an existing release asset"
            )
        existing_hash = gh.asset_sha256(owner, repo, existing)
        if existing_hash != expected_hash:
            raise RuntimeError(
                f"Asset {name} already exists with sha256 {existing_hash} != {expected_hash}; "
                "refusing to overwrite an existing release asset"
            )
        print(f"PASS release asset already present and identical: {name} ({expected_hash})")
        return "unchanged"
    uploaded = gh.upload_asset(upload_url, name, path)
    if int(uploaded.get("size") or 0) != local_size:
        raise RuntimeError(f"Uploaded asset {name} has unexpected size {uploaded.get('size')}")
    digest = str(uploaded.get("digest") or "").lower()
    if digest.startswith("sha256:"):
        uploaded_hash = digest.split(":", 1)[1]
    else:
        uploaded_hash = gh.asset_sha256(owner, repo, uploaded)
    if uploaded_hash != expected_hash:
        raise RuntimeError(f"Uploaded asset {name} checksum mismatch: {uploaded_hash} != {expected_hash}")
    print(f"PASS uploaded release asset: {name} ({expected_hash})")
    return "uploaded"


def main() -> int:
    gate.require_master()
    meta = gate.load_metadata()
    gate.verify_metadata_params(meta)
    exe_path = gate.verify_artifact_matches_metadata(meta)
    version = meta["version"]
    commit_sha = meta["commit_sha"]
    exe_name = exe_path.name
    sidecar_path = Path(str(exe_path) + ".sha256")
    if not re.fullmatch(r"D[0-9]+", version):
        raise RuntimeError(f"Invalid release version {version!r}")
    if not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
        raise RuntimeError("Invalid commit SHA")
    owner, repo = gh.owner_repo()
    token_value = gh.token()
    tag = f"desktop-{version}"
    title = f"Bidar {version} — Windows"
    workflow_id = (os.environ.get("CIRCLE_WORKFLOW_ID") or "").strip()
    notes = (
        f"Automated Windows build for commit {commit_sha} (PR #{meta['pr_number']}).\n\n"
        f"- Version: `{version}`\n"
        f"- SHA-256: `{meta['sha256']}`\n"
        f"- CircleCI workflow: `{workflow_id or 'unknown'}`\n\n"
        "The Windows executable was built, smoke-tested, and checksum-verified from this exact commit "
        "before publication.\n\n"
        "Double-click to run. Data lives in `%LOCALAPPDATA%\\Bidar`."
    )

    existing = gh.get_release_by_tag(owner, repo, tag)
    action = "unchanged"
    if existing:
        if existing.get("draft"):
            raise RuntimeError(f"GitHub Release {tag} exists as a draft; refusing to overwrite")
        tag_commit = gh.get_tag_commit(owner, repo, tag)
        if tag_commit != commit_sha:
            raise RuntimeError(
                f"GitHub tag {tag} already points to {tag_commit or '<missing>'}, not {commit_sha}; "
                "refusing to overwrite a release for a different commit"
            )
        release_id = existing.get("id")
        if not release_id:
            raise RuntimeError("Existing GitHub Release has no id")
        _, release = gh.request_json(
            "PATCH",
            f"/repos/{owner}/{repo}/releases/{release_id}",
            body={"name": title, "body": notes, "make_latest": "true"},
            token_value=token_value,
        )
        if not isinstance(release, dict):
            raise RuntimeError("Unexpected GitHub Release update response")
        action = "updated"
        print(f"Using existing GitHub Release {tag} at commit {commit_sha}")
    else:
        tag_commit = gh.get_tag_commit(owner, repo, tag)
        if tag_commit is not None and tag_commit != commit_sha:
            raise RuntimeError(
                f"Git tag {tag} already points to {tag_commit}, not {commit_sha}; refusing to overwrite"
            )
        _, release = gh.request_json(
            "POST",
            f"/repos/{owner}/{repo}/releases",
            body={
                "tag_name": tag,
                "target_commitish": commit_sha,
                "name": title,
                "body": notes,
                "draft": False,
                "prerelease": False,
                "make_latest": "true",
            },
            token_value=token_value,
        )
        if not isinstance(release, dict):
            raise RuntimeError("Unexpected GitHub Release create response")
        action = "created"
        print(f"Created GitHub Release {tag} for commit {commit_sha}")

    wait_for_tag_commit(owner, repo, tag, commit_sha)
    upload_url = str(release.get("upload_url") or "")
    if not upload_url:
        raise RuntimeError("GitHub Release response did not include upload_url")
    sidecar_hash = gh.hash_file(sidecar_path)
    exe_state = ensure_asset(owner, repo, release, upload_url, exe_name, exe_path, meta["sha256"])
    sidecar_state = ensure_asset(
        owner, repo, release, upload_url, sidecar_path.name, sidecar_path, sidecar_hash
    )
    if action == "created" and exe_state == "unchanged" and sidecar_state == "unchanged":
        action = "reused"
    print(
        f"PASS release: {tag} commit {commit_sha} assets {exe_name} ({exe_state}) "
        f"{sidecar_path.name} ({sidecar_state})"
    )
    write_summary(
        {
            "ok": True,
            "tag": tag,
            "release_id": release.get("id"),
            "commit_sha": commit_sha,
            "version": version,
            "sha256": meta["sha256"],
            "exe_name": exe_name,
            "exe_state": exe_state,
            "sidecar_state": sidecar_state,
            "action": action,
            "html_url": release.get("html_url"),
        }
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
