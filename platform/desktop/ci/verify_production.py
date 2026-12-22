#!/usr/bin/env python3
"""Verify the live production deployment after the VPS local deploy finishes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_utils as gh  # noqa: E402
import verify_pr_state as gate  # noqa: E402
import version_utils  # noqa: E402

USER_AGENT = "bidar-vps-production-verify"


def write_summary(data: dict, out_dir: str | Path | None = None) -> None:
    raw = str(out_dir) if out_dir is not None else (os.environ.get("CI_ARTIFACTS_DIR") or "").strip()
    if not raw:
        return
    path = Path(raw)
    path.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        **data,
    }
    (path / "production-verification.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def base_url(raw: str | None = None) -> str:
    return version_utils.normalize_production_base_url(raw)


def request(url: str, *, headers: dict[str, str] | None = None, timeout: int = 60):
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Cache-Control": "no-cache",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    return urllib.request.urlopen(req, timeout=timeout)


def get_json(url: str, *, attempts: int = 12, delay: float = 5.0) -> dict:
    last = ""
    for attempt in range(attempts):
        try:
            with request(url, headers={"Accept": "application/json"}) as resp:
                if resp.status != 200:
                    last = f"HTTP {resp.status}"
                else:
                    data = json.loads(resp.read().decode("utf-8"))
                    if not isinstance(data, dict):
                        last = "non-object JSON"
                    else:
                        return data
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            last = str(exc)
        if attempt + 1 < attempts:
            time.sleep(delay)
    raise RuntimeError(f"GET {url} failed after retries: {last}")


def header_map(resp) -> dict[str, str]:
    return {k.lower(): v for k, v in resp.headers.items()}


def download_and_hash(url: str, dest: Path) -> tuple[str, int, dict[str, str]]:
    hasher = hashlib.sha256()
    total = 0
    limit = 512 * 1024 * 1024
    with request(url, timeout=300) as resp:
        status = resp.status
        if status != 200:
            raise RuntimeError(f"GET {url} returned HTTP {status}")
        resp_headers = header_map(resp)
        expected_len = resp_headers.get("content-length")
        if expected_len is not None and not expected_len.isdigit():
            raise RuntimeError(f"GET {url} returned invalid Content-Length {expected_len!r}")
        with dest.open("wb") as handle:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise RuntimeError(f"GET {url} exceeded {limit} bytes")
                hasher.update(chunk)
                handle.write(chunk)
        if expected_len is not None and int(expected_len) != total:
            raise RuntimeError(f"GET {url} truncated: got {total}, expected {expected_len}")
    return hasher.hexdigest(), total, resp_headers


def check_download_headers(label: str, headers: dict[str, str], expected_size: int, exe_name: str) -> None:
    cache = headers.get("cache-control", "")
    if "no-store" not in cache.lower():
        raise RuntimeError(f"{label}: Cache-Control is missing no-store ({cache!r})")
    if headers.get("x-content-type-options", "").lower() != "nosniff":
        raise RuntimeError(f"{label}: X-Content-Type-Options must be nosniff")
    content_length = headers.get("content-length")
    if content_length is None or not content_length.isdigit():
        raise RuntimeError(f"{label}: Content-Length is missing or invalid ({content_length!r})")
    if int(content_length) != expected_size:
        raise RuntimeError(f"{label}: Content-Length {content_length} != {expected_size}")
    disposition = headers.get("content-disposition", "")
    if disposition and exe_name not in disposition:
        raise RuntimeError(f"{label}: Content-Disposition does not name {exe_name}: {disposition!r}")


def check_deployed_frontend_version(base: str, version: str) -> dict:
    with request(base + "/", timeout=60) as resp:
        if resp.status != 200:
            raise RuntimeError(f"GET {base}/ returned HTTP {resp.status}")
        html = resp.read(5 * 1024 * 1024).decode("utf-8", errors="replace")
    version_quoted = re.compile(r"""["']""" + re.escape(version) + r"""["']""")
    version_boundary = re.compile(r"(?<![A-Za-z0-9])" + re.escape(version) + r"(?![0-9])")
    chunks = sorted(
        set(
            re.findall(
                r"""(?:src|href)=["'](/_next/static/[^"'<> ]+\.js)["']""",
                html,
            )
        )
    )
    if not chunks:
        raise RuntimeError("Production homepage did not reference any Next.js JavaScript chunks")
    if version_quoted.search(html) or version_boundary.search(re.sub(r"<[^>]+>", " ", html)):
        return {"source": "/", "chunks_checked": 0, "found": True}
    for chunk in chunks[:40]:
        url = base + chunk
        with request(url, timeout=60) as resp:
            if resp.status != 200:
                raise RuntimeError(f"GET {url} returned HTTP {resp.status}")
            raw = resp.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise RuntimeError(f"Frontend chunk {chunk} exceeds 8 MiB")
        text = raw.decode("utf-8", errors="replace")
        if version_quoted.search(text) or version_boundary.search(text):
            return {"source": chunk, "chunks_checked": len(chunks), "found": True}
    raise RuntimeError(
        f"Deployed frontend bundle does not contain expected version {version} "
        f"(checked {len(chunks)} chunks from {base}/)"
    )


def verify_production(
    meta: dict,
    artifact_dir: str | Path,
    *,
    base: str,
    attempts: int = 12,
    delay: float = 5.0,
    github_repository: str | None = None,
) -> dict:
    exe_path = gate.verify_artifact_matches_metadata(meta, artifact_dir)
    version = meta["version"]
    commit_sha = meta["commit_sha"]
    expected_sha = meta["sha256"]
    expected_size = exe_path.stat().st_size
    normalized_base = base_url(base)
    results: dict = {
        "ok": False,
        "version": version,
        "commit_sha": commit_sha,
        "expected_sha256": expected_sha,
        "artifact_size_bytes": expected_size,
        "base_url": normalized_base,
    }

    health = get_json(normalized_base + "/api/health", attempts=attempts, delay=delay)
    if health.get("ok") is not True:
        raise RuntimeError(f"Production health is not ok: {health}")
    if health.get("read_only"):
        raise RuntimeError("Production API reports read_only=true")
    if health.get("edition") == "desktop":
        raise RuntimeError("Production API is running the desktop edition")
    print(f"PASS production health: ok=true edition={health.get('edition')} schema={health.get('schema_version')}")
    results["health"] = health

    releases = get_json(normalized_base + "/api/desktop/releases", attempts=attempts, delay=delay)
    if releases.get("ok") is not True:
        raise RuntimeError("Production releases endpoint did not return ok=true")
    if releases.get("latest") != version:
        raise RuntimeError(
            f"Production latest release is {releases.get('latest')!r}, expected {version!r}"
        )
    entries = releases.get("releases") or []
    entry = next((item for item in entries if item.get("version") == version), None)
    if not isinstance(entry, dict):
        raise RuntimeError(f"Production releases list does not contain {version}")
    exe_name = f"bidar-app.{version}.exe"
    if entry.get("filename") != exe_name:
        raise RuntimeError(f"Production release filename {entry.get('filename')!r} != {exe_name!r}")
    if str(entry.get("sha256") or "").lower() != expected_sha:
        raise RuntimeError("Production release listing SHA-256 does not match build artifact")
    if int(entry.get("size_bytes") or -1) != expected_size:
        raise RuntimeError("Production release listing size does not match build artifact")
    if entry.get("download_url") != f"/api/desktop/download/{version}":
        raise RuntimeError(f"Unexpected production download URL {entry.get('download_url')!r}")
    print(f"PASS production release listing: latest={version} sha256={expected_sha} size={expected_size}")
    results["releases"] = {
        "latest": releases.get("latest"),
        "count": releases.get("count"),
        "entry": entry,
    }

    tmp_dir = Path(tempfile.mkdtemp(prefix="bidar-vps-verify-"))
    try:
        os.chmod(tmp_dir, 0o700)
        version_dest = tmp_dir / exe_name
        version_url = normalized_base + f"/api/desktop/download/{version}"
        got_version_sha, got_version_size, version_headers = download_and_hash(version_url, version_dest)
        check_download_headers("version download", version_headers, expected_size, exe_name)
        if got_version_size != expected_size:
            raise RuntimeError(f"Version download size {got_version_size} != {expected_size}")
        if got_version_sha != expected_sha:
            raise RuntimeError(
                f"Version download SHA-256 {got_version_sha} != build artifact {expected_sha}"
            )
        print(f"PASS production version download: /api/desktop/download/{version} matches {expected_sha}")

        latest_dest = tmp_dir / ("latest-" + exe_name)
        latest_url = normalized_base + "/api/desktop/download/latest"
        got_latest_sha, got_latest_size, latest_headers = download_and_hash(latest_url, latest_dest)
        check_download_headers("latest download", latest_headers, expected_size, exe_name)
        if got_latest_size != expected_size:
            raise RuntimeError(f"Latest download size {got_latest_size} != {expected_size}")
        if got_latest_sha != expected_sha:
            raise RuntimeError(
                f"Latest download SHA-256 {got_latest_sha} != build artifact {expected_sha}"
            )
        print(f"PASS production latest download: /api/desktop/download/latest matches {expected_sha}")
        results["downloads"] = {
            "version": {
                "url": version_url,
                "sha256": got_version_sha,
                "size_bytes": got_version_size,
            },
            "latest": {
                "url": latest_url,
                "sha256": got_latest_sha,
                "size_bytes": got_latest_size,
            },
        }
    finally:
        import shutil

        shutil.rmtree(tmp_dir, ignore_errors=True)

    frontend = check_deployed_frontend_version(normalized_base, version)
    print(f"PASS deployed frontend version: {version} found in {frontend['source']}")
    results["frontend_version"] = frontend

    github_info = None
    if (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip():
        if github_repository:
            slug = str(github_repository).strip()
            if slug.startswith("gh/"):
                slug = slug[3:]
            if "/" not in slug:
                raise RuntimeError("Invalid GitHub repository for release verification")
            owner, repo = slug.split("/", 1)
        else:
            owner, repo = gh.owner_repo()
        github_info = gh.verify_release_readonly(
            owner,
            repo,
            version,
            expected_sha,
            commit_sha,
            expected_size=expected_size,
        )
        print(f"PASS GitHub Release: {github_info['tag']} at commit {commit_sha} assets verified")
    else:
        print(
            "SKIP GitHub Release cross-check on VPS: GITHUB_TOKEN is not set; "
            "the CircleCI release job already verified the published assets."
        )
    results["github_release"] = github_info
    results["github_release_verified"] = github_info is not None
    results["ok"] = True
    print(f"PASS production verification complete for {version} ({commit_sha})")
    return results


def main() -> int:
    meta = gate.load_metadata(os.environ.get("METADATA_PATH") or "artifacts/metadata.json")
    gate.verify_metadata_params(meta)
    artifact_dir = os.environ.get("ARTIFACT_DIR") or "dist/desktop"
    base = base_url(os.environ.get("PRODUCTION_BASE_URL"))
    results = verify_production(meta, artifact_dir, base=base)
    write_summary(results)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
