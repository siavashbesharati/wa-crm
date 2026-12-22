"""Small GitHub REST/GraphQL helper shared by the CircleCI scripts.

Only the Python standard library is used so the Linux CI jobs need no extra packages.
Never print tokens; errors include only the HTTP status and GitHub's message.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

API = (os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")
UPLOADS_API = (os.environ.get("GITHUB_UPLOADS_URL") or "https://uploads.github.com").rstrip("/")
API_VERSION = "2022-11-28"
USER_AGENT = "bidar-circleci-pipeline"


class ApiError(RuntimeError):
    def __init__(self, method: str, url: str, status: int, message: str, payload: Any = None):
        self.status = status
        self.message = message
        self.payload = payload
        super().__init__(f"{method} {url} -> HTTP {status}: {message}")


def token() -> str:
    value = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if not value:
        raise RuntimeError("GITHUB_TOKEN (or GH_TOKEN) is required")
    return value


def owner_repo() -> tuple[str, str]:
    combined = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if combined and "/" in combined:
        owner, repo = combined.split("/", 1)
        return owner, repo
    owner = (os.environ.get("CIRCLE_PROJECT_USERNAME") or "").strip()
    repo = (os.environ.get("CIRCLE_PROJECT_REPONAME") or "").strip()
    if owner and repo:
        return owner, repo
    raise RuntimeError("Cannot determine repository (set CIRCLE_PROJECT_USERNAME/CIRCLE_PROJECT_REPONAME)")


def _url(path: str) -> str:
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return API + "/" + path.lstrip("/")


def request_json(
    method: str,
    path: str,
    *,
    body: Any = None,
    token_value: str | None = None,
    allow_not_found: bool = False,
    timeout: int = 45,
) -> tuple[int, Any]:
    url = _url(path)
    data = None
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": USER_AGENT,
    }
    auth = token_value if token_value is not None else token()
    if auth:
        headers["Authorization"] = f"Bearer {auth}"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            payload = json.loads(raw.decode("utf-8")) if raw else None
            return resp.status, payload
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except Exception:
            payload = None
        message = ""
        if isinstance(payload, dict):
            message = str(payload.get("message") or "")
        if allow_not_found and exc.code == 404:
            return 404, payload
        raise ApiError(method, url, exc.code, message or exc.reason, payload) from None


def graphql(query: str, variables: dict[str, Any], *, token_value: str | None = None) -> dict[str, Any]:
    _, payload = request_json(
        "POST",
        "/graphql",
        body={"query": query, "variables": variables},
        token_value=token_value,
    )
    if not isinstance(payload, dict):
        raise RuntimeError("GraphQL returned an invalid response")
    errors = payload.get("errors")
    if errors:
        raise RuntimeError(f"GraphQL error: {errors}")
    return payload.get("data") or {}


def validate_pr_structure(
    pr: dict[str, Any],
    *,
    owner: str,
    repo: str,
    expected_sha: str,
) -> None:
    full = f"{owner}/{repo}".lower()
    if pr.get("state") != "open":
        raise RuntimeError(f"PR state is {pr.get('state')!r}, expected open")
    if pr.get("draft"):
        raise RuntimeError("Draft PRs cannot be released")
    base = pr.get("base") or {}
    head = pr.get("head") or {}
    base_repo = (base.get("repo") or {}).get("full_name") or ""
    head_repo = (head.get("repo") or {}).get("full_name") or ""
    if base.get("ref") != "master":
        raise RuntimeError(f"PR targets {base.get('ref')!r}, only master is allowed")
    if base_repo.lower() != full:
        raise RuntimeError(f"PR base repository is {base_repo!r}, expected {full}")
    if head_repo.lower() != full:
        raise RuntimeError(f"Fork PRs are not allowed (head repo {head_repo!r})")
    if (head.get("repo") or {}).get("fork"):
        raise RuntimeError("Fork PRs are not allowed")
    head_sha = str(head.get("sha") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{40}", expected_sha):
        raise RuntimeError("PR_HEAD_SHA must be a 40-character lowercase commit SHA")
    if head_sha != expected_sha:
        raise RuntimeError(
            f"PR head is {head_sha or '<missing>'}, but this pipeline was requested for {expected_sha}; "
            "run 'bidar release' again on the current PR head"
        )


def get_pr(owner: str, repo: str, number: int) -> dict[str, Any]:
    _, payload = request_json("GET", f"/repos/{owner}/{repo}/pulls/{number}")
    if not isinstance(payload, dict):
        raise RuntimeError("Unexpected pull request response")
    return payload


def assert_pr_approved_and_mergeable(
    owner: str,
    repo: str,
    number: int,
    expected_sha: str,
    *,
    attempts: int = 15,
    delay: float = 2.0,
) -> dict[str, Any]:
    query = """
    query($owner: String!, $name: String!, $number: Int!) {
      repository(owner: $owner, name: $name) {
        pullRequest(number: $number) {
          state
          isDraft
          mergeable
          mergeStateStatus
          reviewDecision
          headRefOid
          baseRefName
          headRepository { nameWithOwner }
          baseRepository { nameWithOwner }
        }
      }
    }
    """
    last_reason = "no response"
    for attempt in range(attempts):
        data = graphql(query, {"owner": owner, "name": repo, "number": number})
        pr = (data.get("repository") or {}).get("pullRequest")
        if not isinstance(pr, dict):
            raise RuntimeError("Pull request not found for approval gate")
        full = f"{owner}/{repo}".lower()
        state = str(pr.get("state") or "")
        draft = bool(pr.get("isDraft"))
        mergeable = str(pr.get("mergeable") or "")
        merge_state = str(pr.get("mergeStateStatus") or "")
        decision = str(pr.get("reviewDecision") or "")
        head_sha = str(pr.get("headRefOid") or "").lower()
        base_ref = str(pr.get("baseRefName") or "")
        head_repo = str((pr.get("headRepository") or {}).get("nameWithOwner") or "").lower()
        base_repo = str((pr.get("baseRepository") or {}).get("nameWithOwner") or "").lower()
        reasons = []
        if state != "OPEN":
            reasons.append(f"state={state}")
        if draft:
            reasons.append("draft")
        if base_ref != "master":
            reasons.append(f"base={base_ref}")
        if head_repo != full or base_repo != full:
            reasons.append(f"repo={head_repo}->{base_repo}")
        if head_sha != expected_sha:
            reasons.append(f"head={head_sha}")
        if decision != "APPROVED":
            reasons.append(f"reviewDecision={decision or 'NONE'}")
        if mergeable == "CONFLICTING" or merge_state in {"DIRTY", "DRAFT"}:
            reasons.append(f"mergeable={mergeable}/{merge_state}")
        if reasons:
            raise RuntimeError("PR gate failed: " + "; ".join(reasons))
        if mergeable == "UNKNOWN" or merge_state == "UNKNOWN":
            last_reason = f"GitHub is still computing mergeability ({mergeable}/{merge_state})"
        elif mergeable == "MERGEABLE":
            return pr
        else:
            raise RuntimeError("PR gate failed: mergeable=%s/%s" % (mergeable, merge_state))
        if attempt + 1 < attempts:
            time.sleep(delay)
    raise RuntimeError("PR gate failed: " + last_reason)


def get_release_by_tag(owner: str, repo: str, tag: str) -> dict[str, Any] | None:
    encoded = urllib.parse.quote(tag, safe="")
    status, payload = request_json(
        "GET", f"/repos/{owner}/{repo}/releases/tags/{encoded}", allow_not_found=True
    )
    if status == 404:
        return None
    if not isinstance(payload, dict):
        raise RuntimeError("Unexpected release response")
    return payload


def get_tag_commit(owner: str, repo: str, tag: str) -> str | None:
    encoded = urllib.parse.quote(tag, safe="")
    status, ref = request_json(
        "GET", f"/repos/{owner}/{repo}/git/ref/tags/{encoded}", allow_not_found=True
    )
    if status == 404 or not isinstance(ref, dict):
        return None
    obj = ref.get("object") or {}
    seen = 0
    while obj.get("type") == "tag":
        seen += 1
        if seen > 5:
            raise RuntimeError("Tag peeling exceeded depth limit")
        _, tag_obj = request_json("GET", f"/repos/{owner}/{repo}/git/tags/{obj.get('sha')}")
        if not isinstance(tag_obj, dict):
            raise RuntimeError("Unexpected annotated tag response")
        obj = tag_obj.get("object") or {}
    if obj.get("type") != "commit":
        return None
    return str(obj.get("sha") or "").lower() or None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_stream(url: str, *, token_value: str | None = None, accept: str = "*/*", timeout: int = 120):
    """Open a URL and follow redirects without forwarding Authorization across hosts."""
    opener = urllib.request.build_opener(_NoRedirect)
    current = url
    auth = token_value if token_value is not None else token()
    send_auth = bool(auth)
    original_host = urllib.parse.urlsplit(url).netloc
    for _ in range(6):
        headers = {"Accept": accept, "User-Agent": USER_AGENT}
        if send_auth and auth:
            headers["Authorization"] = f"Bearer {auth}"
        req = urllib.request.Request(current, headers=headers, method="GET")
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                location = exc.headers.get("Location")
                exc.close()
                if not location:
                    raise RuntimeError(f"Redirect without Location from {current}") from None
                nxt = urllib.parse.urljoin(current, location)
                if urllib.parse.urlsplit(nxt).netloc != original_host:
                    # Cross-host redirect (GitHub asset storage). Drop the bearer token.
                    send_auth = False
                current = nxt
                continue
            exc.close()
            raise
    raise RuntimeError(f"Too many redirects opening {url}")


def hash_stream(resp, *, limit: int = 512 * 1024 * 1024) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total = 0
    while True:
        chunk = resp.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise RuntimeError(f"Downloaded stream exceeds {limit} bytes")
        hasher.update(chunk)
    return hasher.hexdigest(), total


def hash_file(path: str | Path) -> str:
    hasher = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def asset_sha256(owner: str, repo: str, asset: dict[str, Any]) -> str:
    digest = str(asset.get("digest") or "").lower()
    if digest.startswith("sha256:"):
        value = digest.split(":", 1)[1]
        if re.fullmatch(r"[0-9a-f]{64}", value):
            return value
    asset_id = asset.get("id")
    if not asset_id:
        raise RuntimeError("Release asset has no id")
    url = f"{API}/repos/{owner}/{repo}/releases/assets/{asset_id}"
    with open_stream(url, accept="application/octet-stream") as resp:
        value, _ = hash_stream(resp)
    return value


def upload_asset(upload_url: str, name: str, path: str | Path, *, token_value: str | None = None) -> dict[str, Any]:
    base = upload_url.split("{", 1)[0]
    if "{?" not in upload_url:
        parsed = urllib.parse.urlsplit(base)
        base = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    url = base + "?" + urllib.parse.urlencode({"name": name})
    auth = token_value if token_value is not None else token()
    size = Path(path).stat().st_size
    import http.client

    parsed = urllib.parse.urlsplit(url)
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(parsed.netloc, timeout=300)
    try:
        target = parsed.path + ("?" + parsed.query if parsed.query else "")
        conn.putrequest("POST", target)
        conn.putheader("Authorization", f"Bearer {auth}")
        conn.putheader("Accept", "application/vnd.github+json")
        conn.putheader("X-GitHub-Api-Version", API_VERSION)
        conn.putheader("User-Agent", USER_AGENT)
        conn.putheader("Content-Type", "application/octet-stream")
        conn.putheader("Content-Length", str(size))
        conn.endheaders()
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                conn.send(chunk)
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status not in (200, 201):
            message = raw.decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"Asset upload {name} failed: HTTP {resp.status} {message}")
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        if not isinstance(payload, dict):
            raise RuntimeError("Unexpected asset upload response")
        return payload
    finally:
        conn.close()


def verify_release_readonly(
    owner: str,
    repo: str,
    version: str,
    expected_sha: str,
    expected_commit: str,
    *,
    expected_size: int | None = None,
) -> dict[str, Any]:
    tag = f"desktop-{version}"
    release = get_release_by_tag(owner, repo, tag)
    if not release:
        raise RuntimeError(f"GitHub Release {tag} does not exist")
    if release.get("draft"):
        raise RuntimeError(f"GitHub Release {tag} is still a draft")
    tag_commit = get_tag_commit(owner, repo, tag)
    if tag_commit != expected_commit.lower():
        raise RuntimeError(
            f"Git tag {tag} points to {tag_commit or '<missing>'}, expected {expected_commit}"
        )
    assets = {str(a.get("name")): a for a in (release.get("assets") or [])}
    exe_name = f"bidar-app.{version}.exe"
    sidecar_name = exe_name + ".sha256"
    for name in (exe_name, sidecar_name):
        if name not in assets:
            raise RuntimeError(f"GitHub Release {tag} is missing asset {name}")
    exe_asset = assets[exe_name]
    if expected_size is not None and int(exe_asset.get("size") or 0) != int(expected_size):
        raise RuntimeError(
            f"GitHub Release asset {exe_name} size {exe_asset.get('size')} != expected {expected_size}"
        )
    digest = str(exe_asset.get("digest") or "").lower()
    if digest.startswith("sha256:"):
        if digest.split(":", 1)[1] != expected_sha.lower():
            raise RuntimeError(f"GitHub Release asset {exe_name} digest does not match build artifact")
    else:
        actual_hash = asset_sha256(owner, repo, exe_asset)
        if actual_hash != expected_sha.lower():
            raise RuntimeError(
                f"GitHub Release asset {exe_name} sha256 {actual_hash} does not match build artifact"
            )
    sidecar_asset = assets[sidecar_name]
    sidecar_id = sidecar_asset.get("id")
    if not sidecar_id:
        raise RuntimeError(f"GitHub Release asset {sidecar_name} has no id")
    sidecar_url = f"{API}/repos/{owner}/{repo}/releases/assets/{sidecar_id}"
    with open_stream(sidecar_url, accept="application/octet-stream") as resp:
        sidecar_raw = resp.read(4096)
    sidecar_parts = sidecar_raw.decode("utf-8", errors="replace").strip().split()
    if (
        len(sidecar_parts) < 2
        or sidecar_parts[0].lower() != expected_sha.lower()
        or sidecar_parts[1] != exe_name
    ):
        raise RuntimeError(f"GitHub Release asset {sidecar_name} content is invalid")
    return {
        "tag": tag,
        "release_id": release.get("id"),
        "tag_commit": tag_commit,
        "assets": sorted(assets),
    }


def find_release_asset(release: dict[str, Any], name: str) -> dict[str, Any] | None:
    for asset in release.get("assets") or []:
        if asset.get("name") == name:
            return asset
    return None
