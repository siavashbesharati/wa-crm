#!/usr/bin/env python3
"""Bidar local release CLI: validate, commit/push with confirmation, trigger CircleCI, track jobs."""

from __future__ import annotations

import argparse
import fcntl
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import circleci_utils  # noqa: E402
from circleci_utils import CircleCiClient, CircleCiError, validate_project_slug  # noqa: E402
import deploy_local  # noqa: E402
import release_auth  # noqa: E402
import verify_pr_state as gate  # noqa: E402
import verify_production  # noqa: E402
import version_utils  # noqa: E402

EXPECTED_JOBS = (
    "authorize_pr",
    "build_windows",
    "test_windows",
    "release_gate",
    "release",
)
JOB_LABELS = {
    "authorize_pr": "PR authorization",
    "build_windows": "Windows build",
    "test_windows": "Windows executable tests",
    "release_gate": "Release gate",
    "release": "GitHub Release",
}
REQUIRED_FILES = (
    ".circleci/config.yml",
    "platform/desktop/ci/bidar",
    "platform/desktop/ci/release_auth.py",
    "platform/desktop/ci/circleci_utils.py",
    "platform/desktop/ci/version_utils.py",
    "platform/desktop/ci/verify_pr_state.py",
    "platform/desktop/ci/gh_utils.py",
    "platform/desktop/ci/build_windows.ps1",
    "platform/desktop/ci/test_windows_exe.ps1",
    "platform/desktop/ci/github_release.py",
    "platform/desktop/ci/deploy_local.py",
    "platform/desktop/ci/deploy_remote.sh",
    "platform/desktop/ci/verify_production.py",
    "platform/desktop/ci/bidar_release.py",
)
TRANSACTION_WORKFLOW_STATUSES = {
    "success",
    "failed",
    "error",
    "errored",
    "canceled",
    "cancelled",
    "unauthorized",
    "not_running",
    "not_run",
    "timedout",
    "infrastructure_fail",
}
SUCCESS_STATUS = "success"
ACTIVE_WORKFLOW_STATUSES = {"running", "queued", "on_hold", "created"}
TERMINAL_PIPELINE_STATUSES = {
    "success",
    "failed",
    "error",
    "errored",
    "canceled",
    "cancelled",
    "unauthorized",
}
FAILURE_JOB_STATUSES = {
    "failed",
    "error",
    "errored",
    "canceled",
    "cancelled",
    "timedout",
    "infrastructure_fail",
    "unauthorized",
}
FAILURE_HINTS = {
    "authorize_pr": (
        "The signed trigger or PR gate was rejected. Check that the trigger is <30 minutes old, "
        "the PR is approved and mergeable, targets master, and comes from a same-repo branch; "
        "then run 'bidar release' again."
    ),
    "build_windows": (
        "The Windows build failed. Inspect the CircleCI build job log, fix the commit, push it, "
        "get it approved, then run 'bidar release' again."
    ),
    "test_windows": (
        "Packaged Windows tests failed. Inspect the CircleCI test job log and session log tail, "
        "fix the commit, push it, get it approved, then run 'bidar release' again."
    ),
    "release_gate": (
        "The release gate failed because the PR is no longer approved/mergeable, its head changed, "
        "artifact metadata did not match, or the monotonic version guard rejected the version. "
        "Resolve the PR/version state and rerun 'bidar release'."
    ),
    "release": (
        "GitHub Release publication failed. Check tag collision, asset size limits, and the "
        "contents-write token in bidar-ci-release. Existing tags/assets are never overwritten."
    ),
}
_DEFAULT_PRODUCTION_URL = "https://bidar-app.ir"
_SECRET_VALUES: list[str] = []
_SENSITIVE_ENV_FOR_GIT = (
    "CIRCLECI_TOKEN",
    "BIDAR_TRIGGER_HMAC_KEY",
    "BIDAR_TRIGGER_HMAC_KEY_FILE",
)


class ReleaseCancelled(RuntimeError):
    pass


class TrackingTimeout(RuntimeError):
    pass


@dataclass
class Config:
    repo: Path
    branch: str
    remote: str
    project_slug: str
    token: str
    hmac_key: str
    requested_by: str
    api_base: str
    production_url: str
    config_dir: Path
    state_dir: Path
    app_dir: Path


def register_secret(value: str) -> None:
    if value and len(value) >= 4 and value not in _SECRET_VALUES:
        _SECRET_VALUES.append(value)


def sanitize_text(value: str) -> str:
    text = str(value)
    for secret in _SECRET_VALUES:
        text = text.replace(secret, "***")
    return re.sub(r"(https?://)[^/@\s]+@", r"\1***@", text)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def config_dir() -> Path:
    override = (os.environ.get("BIDAR_CONFIG_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "bidar"


def state_dir() -> Path:
    override = (os.environ.get("BIDAR_STATE_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    xdg = (os.environ.get("XDG_STATE_HOME") or "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "state"
    return base / "bidar"


def _secure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _read_private_file(path: Path, label: str) -> str | None:
    if not path.is_file():
        return None
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise RuntimeError(
            f"{label} {path} is accessible by other users (mode {oct(mode)}); "
            f"run 'chmod 600 {path}' and retry"
        )
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise RuntimeError(f"Cannot read {label} {path}: {exc}") from None


def _read_cli_yml_token() -> str | None:
    raw_path = (os.environ.get("CIRCLECI_CLI_CONFIG") or "").strip()
    path = Path(raw_path).expanduser() if raw_path else Path.home() / ".circleci" / "cli.yml"
    if not path.is_file():
        return None
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise RuntimeError(
            f"CircleCI CLI config {path} is accessible by other users (mode {oct(mode)}); "
            f"run 'chmod 600 {path}' and retry"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Cannot read CircleCI CLI config {path}: {exc}") from None
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = re.match(r"^\s*token\s*:\s*(.+?)\s*$", line)
        if not match:
            continue
        value = match.group(1).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if value:
            return value.strip()
    return None


def load_token(args: argparse.Namespace) -> str:
    token = ""
    token_file_arg = (getattr(args, "token_file", None) or "").strip()
    if token_file_arg:
        token_file = Path(token_file_arg).expanduser()
        value = _read_private_file(token_file, "CircleCI token file")
        if not value:
            raise RuntimeError(f"CircleCI token file is missing or empty: {token_file}")
        token = value
    if not token:
        env_token = (os.environ.get("CIRCLECI_TOKEN") or "").strip()
        if env_token:
            token = env_token
    if not token:
        value = _read_private_file(config_dir() / "circleci-token", "CircleCI token file")
        if value:
            token = value
    if not token:
        value = _read_cli_yml_token()
        if value:
            token = value
    if not token:
        raise RuntimeError(
            "CircleCI API token is not configured. Run 'circleci auth login' (or "
            "'circleci setup' on older CLI releases), or save a personal API token in "
            f"{config_dir() / 'circleci-token'} (chmod 600), or set CIRCLECI_TOKEN for this shell. "
            "Never pass tokens on the command line."
        )
    if not re.fullmatch(r"\S+", token):
        raise RuntimeError("CircleCI API token has an invalid format")
    register_secret(token)
    return token


def load_hmac_key(args: argparse.Namespace) -> str:
    key = (os.environ.get("BIDAR_TRIGGER_HMAC_KEY") or "").strip()
    if not key:
        key_path_arg = (
            getattr(args, "trigger_key_file", None)
            or os.environ.get("BIDAR_TRIGGER_HMAC_KEY_FILE")
            or ""
        ).strip()
        key_path = (
            Path(key_path_arg).expanduser()
            if key_path_arg
            else config_dir() / "trigger-hmac"
        )
        value = _read_private_file(key_path, "trigger HMAC key file")
        if not value:
            raise RuntimeError(
                "BIDAR_TRIGGER_HMAC_KEY is not configured. Save the same key used in the "
                f"CircleCI 'bidar-ci-trigger' context in {config_dir() / 'trigger-hmac'} "
                "(chmod 600), or set BIDAR_TRIGGER_HMAC_KEY for this shell."
            )
        key = value
    release_auth.validate_key(key)
    register_secret(key)
    return key


def api_base_value(args: argparse.Namespace) -> str:
    raw = (
        getattr(args, "api_base", None)
        or os.environ.get("CIRCLECI_API_BASE")
        or circleci_utils.DEFAULT_API_BASE
    ).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.username or parsed.password:
        raise RuntimeError("CircleCI API base must not contain credentials")
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise RuntimeError("CircleCI API base must be an http(s) URL")
    if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise RuntimeError("CircleCI API base must use https except for localhost tests")
    return raw


def production_url_value(args: argparse.Namespace) -> str:
    raw = (
        getattr(args, "production_url", None)
        or os.environ.get("BIDAR_PRODUCTION_URL")
        or os.environ.get("PRODUCTION_BASE_URL")
        or _DEFAULT_PRODUCTION_URL
    ).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.username or parsed.password:
        raise RuntimeError("Production base URL must not contain credentials")
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise RuntimeError("Production base URL must be an http(s) URL")
    if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise RuntimeError("Production base URL must use https")
    return raw


def deploy_app_dir_value(args: argparse.Namespace, repo: Path) -> Path:
    raw = (
        getattr(args, "app_dir", None)
        or os.environ.get("BIDAR_DEPLOY_APP_DIR")
        or str(repo)
    ).strip()
    if not raw.startswith("/"):
        raise RuntimeError("Deployment app directory must be an absolute path")
    if ".." in raw or any(ch.isspace() for ch in raw):
        raise RuntimeError("Deployment app directory contains forbidden characters")
    path = Path(raw).resolve()
    if not path.is_dir():
        raise RuntimeError(f"Deployment app directory does not exist: {path}")
    return path


def requested_by_value(args: argparse.Namespace, repo: Path) -> str:
    explicit = (getattr(args, "requested_by", None) or os.environ.get("BIDAR_REQUESTED_BY") or "").strip()
    if explicit:
        return release_auth.normalize_requested_by(explicit)
    name = ""
    rc, out, _ = git_command(repo, "config", "--get", "user.name")
    if rc == 0:
        name = out.strip()
    if not name:
        try:
            name = getpass.getuser()
        except Exception:
            name = "operator"
    try:
        return release_auth.normalize_requested_by(name)
    except RuntimeError:
        raise RuntimeError(
            "Could not derive a valid requested_by from git user.name/OS user; "
            "pass --requested-by with 1-80 characters of letters, digits, '.', '_', '@', '-' or spaces"
        ) from None


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    for name in _SENSITIVE_ENV_FOR_GIT:
        env.pop(name, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def git_command(repo: Path, *args: str, timeout: int = 120, input_text: str | None = None):
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            input=input_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_git_env(),
        )
    except FileNotFoundError:
        raise RuntimeError("git executable was not found in PATH") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"git {' '.join(args)} timed out after {timeout}s") from None
    except OSError as exc:
        raise RuntimeError(f"git {' '.join(args)} failed to start: {exc}") from None
    return result.returncode, result.stdout, result.stderr


def git(repo: Path, *args: str, check: bool = True, timeout: int = 120, strip: bool = True) -> str:
    rc, out, err = git_command(repo, *args, timeout=timeout)
    if check and rc != 0:
        detail = sanitize_text((err or out or "").strip())[:600]
        raise RuntimeError(f"git {' '.join(args)} failed (exit {rc}): {detail}")
    return out.strip() if strip else out


def discover_repo(path_value: str) -> Path:
    path = Path(path_value).expanduser()
    if not path.exists():
        raise RuntimeError(f"Repository path does not exist: {path}")
    rc, out, err = git_command(path, "rev-parse", "--show-toplevel")
    if rc != 0:
        raise RuntimeError(
            f"{path} is not a git working tree: {sanitize_text((err or out).strip())[:300]}"
        )
    return Path(out.strip()).resolve()


def current_branch(repo: Path) -> str:
    branch = git(repo, "branch", "--show-current").strip()
    if not branch:
        raise RuntimeError("Detached HEAD is not allowed for a release; check out the PR branch")
    if branch == "master":
        raise RuntimeError(
            "Refusing to release from master; releases must come from an approved same-repo PR "
            "branch targeting master. Check out the PR branch, push it, and get it approved."
        )
    return branch


def ensure_remote(repo: Path, remote: str) -> None:
    if not remote or not re.fullmatch(r"[A-Za-z0-9._-]+", remote):
        raise RuntimeError(f"Invalid remote name: {remote!r}")
    remotes = {line.strip() for line in git(repo, "remote").splitlines() if line.strip()}
    if remote not in remotes:
        raise RuntimeError(f"Git remote {remote!r} does not exist in this repository")


def remote_url(repo: Path, remote: str) -> str:
    return git(repo, "remote", "get-url", remote).strip()


def github_slug_from_remote(url: str) -> str | None:
    raw = url.strip()
    patterns = (
        r"^(?:git@|ssh://git@)?github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$",
        r"^https?://(?:[^@/\s]+@)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$",
    )
    for pattern in patterns:
        match = re.match(pattern, raw)
        if not match:
            continue
        owner, name = match.group(1), match.group(2)
        if owner in {".", ".."} or name in {".", ".."}:
            return None
        return validate_project_slug(f"gh/{owner}/{name}")
    return None


def load_project_slug(args: argparse.Namespace, repo: Path, remote: str, cfg_dir: Path) -> str:
    derived = github_slug_from_remote(remote_url(repo, remote))
    explicit = (getattr(args, "project_slug", None) or os.environ.get("CIRCLECI_PROJECT_SLUG") or "").strip()
    if not explicit:
        slug_file = cfg_dir / "project-slug"
        if slug_file.is_file():
            explicit = slug_file.read_text(encoding="utf-8").strip()
    if explicit:
        slug = validate_project_slug(explicit)
        if derived and slug.lower() != derived.lower():
            raise RuntimeError(
                f"CircleCI project slug {slug} does not match the GitHub remote {derived}; "
                "refusing to trigger a pipeline against a different repository"
            )
        return slug
    if derived:
        return derived
    raise RuntimeError(
        f"Cannot derive CircleCI project slug from remote {remote!r}; pass "
        "--project-slug gh/<owner>/<repo> or set CIRCLECI_PROJECT_SLUG"
    )


def is_sensitive_path(path: str) -> bool:
    p = path.replace("\\", "/")
    if re.search(r"(^|/)\.env($|\.)", p) and not re.search(r"\.env(\.local)?\.example$", p):
        return True
    if re.search(r"(^|/)platform/api/\.local/", p):
        return True
    if re.search(r"\.(pem|key|p12|pfx)$", p, re.IGNORECASE):
        return True
    if re.search(r"(^|/)id_(rsa|ed25519)$", p):
        return True
    return False


def dirty_entries(repo: Path) -> list[tuple[str, str]]:
    raw = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", strip=False)
    parts = raw.split("\0")
    entries: list[tuple[str, str]] = []
    index = 0
    while index < len(parts):
        entry = parts[index]
        index += 1
        if not entry or len(entry) < 4:
            continue
        status = entry[:2]
        path = entry[3:]
        paths = [path]
        if "R" in status or "C" in status:
            if index < len(parts):
                other = parts[index]
                index += 1
                if other:
                    paths.append(other)
        for item in paths:
            entries.append((status, item))
    return entries


def validate_tracked_secrets(repo: Path) -> int:
    raw = git(repo, "ls-files", "-z", strip=False)
    tracked = [path for path in raw.split("\0") if path]
    bad = sorted({path for path in tracked if is_sensitive_path(path)})
    if bad:
        raise RuntimeError("Sensitive files are tracked in git: " + ", ".join(bad[:20]))
    return len(tracked)


def validate_release_tree(repo: Path, dirty: list[tuple[str, str]]) -> None:
    tracked_count = validate_tracked_secrets(repo)
    bad_dirty = sorted({path for _, path in dirty if is_sensitive_path(path)})
    if bad_dirty:
        raise RuntimeError(
            "Refusing to stage/commit sensitive-looking paths: " + ", ".join(bad_dirty[:20])
        )
    missing = [rel for rel in REQUIRED_FILES if not (repo / rel).is_file()]
    if missing:
        raise RuntimeError("Required release files are missing: " + ", ".join(missing))
    ci_dir = repo / "platform" / "desktop" / "ci"
    for path in sorted(ci_dir.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        try:
            compile(source, str(path), "exec")
        except SyntaxError as exc:
            raise RuntimeError(f"Python syntax error in {path.relative_to(repo)}: {exc}") from None
    config_path = repo / ".circleci" / "config.yml"
    config_text = config_path.read_text(encoding="utf-8")
    config_lower = config_text.lower()
    for marker in (
        "release_requested",
        "trigger_signature",
        "bidar-ci-trigger",
        "bidar-desktop-production",
        "windows-server-2022",
    ):
        if marker not in config_lower:
            raise RuntimeError(f".circleci/config.yml is missing required release marker: {marker}")
    for forbidden in (
        "comment_id",
        "commenter",
        "run-ci",
        "github actions",
        "bidar-ci-vps",
        "deploy_vps",
        "vps_ssh_key",
    ):
        if forbidden in config_lower:
            raise RuntimeError(
                ".circleci/config.yml still contains removed GitHub Actions/comment or "
                f"CircleCI VPS deploy marker: {forbidden}"
            )
    if (ci_dir / "bidar.cmd").exists():
        raise RuntimeError(
            "Windows operator launcher platform/desktop/ci/bidar.cmd must not be present; "
            "the release operator runs on the Linux VPS"
        )
    workflows_dir = repo / ".github" / "workflows"
    if workflows_dir.exists():
        files = sorted(path for path in workflows_dir.rglob("*") if path.is_file())
        if files:
            names = ", ".join(str(path.relative_to(repo)) for path in files[:10])
            raise RuntimeError(f"GitHub Actions workflow files are still present: {names}")
    bash = shutil.which("bash")
    if bash:
        deploy_script = repo / "platform" / "desktop" / "ci" / "deploy_remote.sh"
        result = subprocess.run(
            [bash, "-n", str(deploy_script)],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_git_env(),
        )
        if result.returncode != 0:
            raise RuntimeError(
                "deploy_remote.sh failed bash syntax check: "
                + sanitize_text((result.stderr or result.stdout).strip())[:400]
            )
    print(
        f"PASS pre-release validation: {tracked_count} tracked files, no sensitive paths, "
        "CI scripts compile, CircleCI config checked, no GitHub Actions workflows"
    )


def ensure_full_history(repo: Path) -> None:
    shallow = git(repo, "rev-parse", "--is-shallow-repository").strip().lower()
    if shallow == "true":
        raise RuntimeError(
            "Repository is a shallow clone; full git history is required for D<commit-count> versioning. "
            "Run 'git fetch --unshallow origin' and retry."
        )


def ensure_git_identity(repo: Path) -> None:
    rc_name, name, _ = git_command(repo, "config", "--get", "user.name")
    rc_email, email, _ = git_command(repo, "config", "--get", "user.email")
    if rc_name != 0 or not name.strip() or rc_email != 0 or not email.strip():
        raise RuntimeError(
            "git user.name and user.email must be configured before committing; set them with "
            "'git config user.name ...' and 'git config user.email ...'"
        )


def confirm(question: str, assume_yes: bool) -> None:
    if assume_yes:
        print(f"{question} [auto-confirmed by --yes]")
        return
    if not sys.stdin.isatty():
        raise RuntimeError(
            "Interactive confirmation is required but stdin is not a TTY; rerun with --yes "
            "if you intentionally want to confirm non-interactively."
        )
    answer = input(f"{question} [y/N] ").strip().lower()
    if answer not in {"y", "yes"}:
        raise ReleaseCancelled("declined by operator")


def commit_changes(repo: Path, branch: str, args: argparse.Namespace, dirty: list[tuple[str, str]]) -> None:
    print("Working tree has uncommitted changes:")
    short = git(repo, "status", "--short", strip=False)
    if short:
        print(short.rstrip())
    if args.dry_run:
        print("[dry-run] would request confirmation, stage all changes, and commit them")
        return
    ensure_git_identity(repo)
    message = (args.message or "").strip()
    if args.message is not None and not message:
        raise RuntimeError("--message must not be empty")
    if not message:
        message = f"Prepare desktop release from {branch}"
    if len(dirty) > 20:
        print(f"... {len(dirty) - 20} more status entries")
    confirm(
        f"Commit all changes on '{branch}' with message {message!r}?",
        args.yes,
    )
    git(repo, "add", "-A")
    staged_raw = git(repo, "diff", "--cached", "--name-only", "-z", strip=False)
    staged = [path for path in staged_raw.split("\0") if path]
    bad = sorted({path for path in staged if is_sensitive_path(path)})
    if bad:
        raise RuntimeError("Refusing to commit sensitive-looking staged paths: " + ", ".join(bad[:20]))
    git(repo, "commit", "-m", message, timeout=300)
    remaining = dirty_entries(repo)
    if remaining:
        raise RuntimeError(
            "Working tree is still dirty after commit (a hook may have modified files); "
            "refusing to push or release"
        )
    print(f"PASS committed {git(repo, 'rev-parse', '--short', 'HEAD')}")


def head_sha(repo: Path) -> str:
    sha = git(repo, "rev-parse", "HEAD").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RuntimeError("Cannot determine a valid HEAD commit")
    return sha


def version_for_commit(repo: Path) -> str:
    ensure_full_history(repo)
    count = git(repo, "rev-list", "--count", "HEAD").strip()
    if not re.fullmatch(r"[0-9]+", count) or int(count) <= 0:
        raise RuntimeError(f"Cannot compute commit-count version: {count!r}")
    return f"D{count}"


def remote_ref_sha(repo: Path, remote: str, ref: str) -> str | None:
    out = git(repo, "ls-remote", remote, ref, timeout=180)
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1] == ref and re.fullmatch(r"[0-9a-fA-F]{40}", parts[0]):
            return parts[0].lower()
    return None


def sync_and_verify_push(
    repo: Path,
    remote: str,
    branch: str,
    args: argparse.Namespace,
    head: str,
) -> bool:
    remote_sha = remote_ref_sha(repo, remote, f"refs/heads/{branch}")
    if remote_sha == head:
        print(f"PASS remote {remote}/{branch} is already at {head[:12]}")
        return False
    if remote_sha is not None:
        probe_rc, _, _ = git_command(repo, "cat-file", "-e", f"{remote_sha}^{{commit}}")
        if probe_rc != 0:
            git(repo, "fetch", "--no-tags", remote, f"refs/heads/{branch}", timeout=300)
        ancestor_rc, _, _ = git_command(repo, "merge-base", "--is-ancestor", remote_sha, head)
        if ancestor_rc != 0:
            raise RuntimeError(
                f"Remote branch {remote}/{branch} has commits not contained in local HEAD; "
                "pull/rebase locally and retry. Force push is not supported."
            )
    if args.dry_run:
        print(f"[dry-run] would push {head[:12]} to {remote}/{branch}")
        return True
    confirm(f"Push commit {head[:12]} to {remote}/{branch}?", args.yes)
    git(repo, "push", remote, f"HEAD:refs/heads/{branch}", timeout=600)
    pushed = remote_ref_sha(repo, remote, f"refs/heads/{branch}")
    if pushed != head:
        raise RuntimeError(
            f"Push verification failed: remote {remote}/{branch} is {pushed or '<missing>'}, "
            f"expected {head}"
        )
    print(f"PASS pushed {head[:12]} to {remote}/{branch}")
    return True


def resolve_pr(repo: Path, remote: str, head: str, pr_option: int | None) -> int:
    if pr_option is not None:
        if pr_option <= 0:
            raise RuntimeError("--pr must be a positive pull request number")
        pr_sha = remote_ref_sha(repo, remote, f"refs/pull/{pr_option}/head")
        if pr_sha is None:
            raise RuntimeError(f"PR #{pr_option} was not found on {remote} (missing refs/pull/{pr_option}/head)")
        if pr_sha != head:
            raise RuntimeError(
                f"PR #{pr_option} head is {pr_sha}, but local HEAD is {head}; push the PR branch "
                "or select the PR that matches this commit"
            )
        return pr_option
    out = git(repo, "ls-remote", remote, "refs/pull/*/head", timeout=180)
    matches: set[int] = set()
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or parts[0].lower() != head:
            continue
        match = re.fullmatch(r"refs/pull/([0-9]+)/head", parts[1])
        if match:
            matches.add(int(match.group(1)))
    if len(matches) == 1:
        return next(iter(matches))
    if len(matches) > 1:
        joined = ", ".join(f"#{number}" for number in sorted(matches))
        raise RuntimeError(f"Multiple PRs ({joined}) point to commit {head[:12]}; pass --pr")
    raise RuntimeError(
        f"No pull request ref on {remote} points to committed HEAD {head[:12]}; "
        "open a PR targeting master (same repo, non-draft) and get it approved, then rerun."
    )


def state_path_for(directory: Path, repo: Path) -> Path:
    key = hashlib.sha256(str(repo).encode("utf-8")).hexdigest()[:16]
    return directory / f"repo-{key}.json"


def _atomic_private_write(path: Path, text: str) -> None:
    _secure_private_dir(path.parent)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def load_state(directory: Path, repo: Path) -> dict | None:
    path = state_path_for(directory, repo)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read local release state {path}: {exc}") from None
    if not isinstance(data, dict):
        raise RuntimeError(f"Local release state {path} is invalid")
    return data


def save_state(directory: Path, repo: Path, record: dict) -> None:
    path = state_path_for(directory, repo)
    record["updated_at"] = utc_now()
    _atomic_private_write(path, json.dumps(record, indent=2, sort_keys=True) + "\n")


def pipeline_ui_url(api_base: str, project_slug: str, pipeline_number, workflow_id: str | None) -> str:
    if "circleci.com" in api_base:
        base = "https://app.circleci.com"
    else:
        base = api_base.rstrip("/")
    url = f"{base}/pipelines/{project_slug}/{pipeline_number}"
    if workflow_id:
        url += f"/workflows/{workflow_id}"
    return url


def choose_workflow(workflows: list[dict]) -> dict | None:
    if not workflows:
        return None
    for workflow in workflows:
        if str(workflow.get("name") or "") == "desktop_release":
            return workflow
    return workflows[0]


def latest_job_map(jobs: list[dict]) -> dict[str, dict]:
    mapping: dict[str, dict] = {}
    for job in jobs:
        name = str(job.get("name") or "")
        if not name:
            continue

        def sort_key(item: dict):
            try:
                number = int(item.get("job_number") or 0)
            except (TypeError, ValueError):
                number = 0
            return (number, str(item.get("started_at") or ""))

        previous = mapping.get(name)
        if previous is None or sort_key(job) >= sort_key(previous):
            mapping[name] = job
    return mapping


def job_status(job: dict | None) -> str:
    if not job:
        return "missing"
    return str(job.get("status") or "unknown").lower()


def ordered_job_names(job_map: dict[str, dict]) -> list[str]:
    known = [name for name in EXPECTED_JOBS if name in job_map]
    extra = sorted(name for name in job_map if name not in EXPECTED_JOBS)
    return known + extra


def print_report(
    pipeline_id: str,
    url: str,
    version: str | None,
    head: str | None,
    pr_number: int | None,
    workflow_status: str,
    job_map: dict[str, dict],
    ok: bool,
) -> None:
    print("")
    print("Pipeline result")
    print(f"  pipeline:     {pipeline_id}")
    if url:
        print(f"  url:          {url}")
    if version:
        print(f"  version:      {version}")
    if head:
        print(f"  commit:       {head}")
    if pr_number:
        print(f"  pr:           #{pr_number}")
    print(f"  workflow:     {workflow_status or 'unknown'}")
    for name in EXPECTED_JOBS:
        status = job_status(job_map.get(name))
        print(f"  {JOB_LABELS[name]:<25} {name:<18} {status}")
    for name in ordered_job_names(job_map):
        if name not in EXPECTED_JOBS:
            print(f"  {'Additional job':<25} {name:<18} {job_status(job_map.get(name))}")
    if ok:
        print(
            f"PASS CircleCI pipeline: {version or 'unknown version'} built, tested, and "
            "GitHub Release published; VPS-local deployment and production verification follow"
        )
        return
    print(
        f"FAIL release pipeline {pipeline_id} (workflow status: {workflow_status or 'unknown'})"
    )
    failed_names = [
        name
        for name in EXPECTED_JOBS
        if job_status(job_map.get(name)) in FAILURE_JOB_STATUSES
    ]
    if not failed_names:
        failed_names = [
            name
            for name in ordered_job_names(job_map)
            if job_status(job_map.get(name)) in FAILURE_JOB_STATUSES
        ]
    if failed_names:
        for name in failed_names:
            hint = FAILURE_HINTS.get(name)
            if hint:
                print(f"Recovery ({name}): {hint}")
    else:
        print(
            "Recovery: inspect the CircleCI workflow and job logs; no job reported a recognized "
            "failure status, so verify the workflow result before retrying."
        )
    if url:
        print(f"Inspect logs: {url}")


def update_tracking_state(
    state_record: dict | None,
    state_path: Path | None,
    *,
    pipeline_id: str,
    pipeline_number,
    project_slug: str,
    workflow_id: str | None,
    workflow_status: str,
    pipeline_status: str,
    job_map: dict[str, dict],
    final: bool = False,
    ok: bool | None = None,
) -> None:
    if state_record is None:
        return
    changed = False
    updates = {
        "pipeline_id": pipeline_id,
        "pipeline_number": pipeline_number,
        "project_slug": project_slug,
        "workflow_id": workflow_id,
        "workflow_status": workflow_status,
        "status": pipeline_status or workflow_status,
        "jobs": {name: job_status(job_map.get(name)) for name in ordered_job_names(job_map)},
    }
    for key, value in updates.items():
        if value not in (None, "", {}) and state_record.get(key) != value:
            state_record[key] = value
            changed = True
    if final:
        pipeline_result = "passed" if ok else "failed"
        if state_record.get("pipeline_result") != pipeline_result:
            state_record["pipeline_result"] = pipeline_result
            changed = True
        if ok and state_record.get("deploy_status") == "passed" and state_record.get("verify_status") == "passed":
            result = "passed"
        elif ok:
            result = "pipeline_passed"
        else:
            result = "failed"
        if state_record.get("result") != result:
            state_record["result"] = result
            changed = True
        finished = utc_now()
        if state_record.get("finished_at") != finished:
            state_record["finished_at"] = finished
            changed = True
    if changed and state_path is not None:
        state_record["updated_at"] = utc_now()
        _atomic_private_write(state_path, json.dumps(state_record, indent=2, sort_keys=True) + "\n")


def track_pipeline(
    client: CircleCiClient,
    pipeline_id: str,
    *,
    project_slug: str,
    pipeline_number,
    version: str | None,
    head: str | None,
    pr_number: int | None,
    interval: float,
    timeout: float,
    state_record: dict | None = None,
    state_path: Path | None = None,
) -> bool:
    if interval <= 0:
        raise RuntimeError("--interval must be greater than zero")
    if timeout <= 0:
        raise RuntimeError("--timeout must be greater than zero")
    started = time.monotonic()
    last_pipeline_status: str | None = None
    last_workflow_status: str | None = None
    seen_jobs: dict[str, str] = {}
    retry_errors = 0
    workflow_id: str | None = (state_record or {}).get("workflow_id")
    workflow_name = "desktop_release"
    if state_record is not None and state_record.get("workflow_name"):
        workflow_name = str(state_record.get("workflow_name"))
    print(f"Tracking CircleCI pipeline {pipeline_id} ...")
    while True:
        elapsed = time.monotonic() - started
        try:
            pipeline = client.get_pipeline(pipeline_id)
            workflows = client.get_workflows(pipeline_id)
            workflow = choose_workflow(workflows)
            job_map: dict[str, dict] = {}
            if workflow is not None:
                workflow_id = str(workflow.get("id") or workflow_id or "")
                workflow_name = str(workflow.get("name") or workflow_name)
                if workflow_id:
                    job_map = latest_job_map(client.get_workflow_jobs(workflow_id))
            retry_errors = 0
        except CircleCiError as exc:
            if exc.status in (401, 403):
                raise RuntimeError(f"CircleCI authentication/permission error while tracking: {exc}") from None
            retry_errors += 1
            print(f"[{elapsed:5.0f}s] CircleCI API error (attempt {retry_errors}): {sanitize_text(str(exc))}")
            if retry_errors >= 10 or (exc.status == 404 and retry_errors >= 5):
                raise RuntimeError(
                    f"CircleCI tracking failed: {sanitize_text(str(exc))}"
                ) from None
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                raise TrackingTimeout(
                    f"Timed out tracking pipeline {pipeline_id}. Resume with: bidar status {pipeline_id} --watch"
                ) from None
            time.sleep(max(0.01, min(interval, remaining)))
            continue
        elapsed = time.monotonic() - started
        pipeline_status = str(pipeline.get("state") or "").lower()
        pipeline_number = pipeline.get("number") or pipeline_number
        project_slug = str(pipeline.get("project_slug") or project_slug)
        workflow_status = str(workflow.get("status") or "").lower() if workflow else ""
        url = pipeline_ui_url(api_base=client.api_base, project_slug=project_slug, pipeline_number=pipeline_number, workflow_id=workflow_id)
        if pipeline_status and pipeline_status != last_pipeline_status:
            print(f"[{elapsed:5.0f}s] pipeline {pipeline_id}: {pipeline_status}")
            last_pipeline_status = pipeline_status
        if workflow is not None and workflow_status != last_workflow_status:
            print(f"[{elapsed:5.0f}s] workflow {workflow_name}: {workflow_status}")
            last_workflow_status = workflow_status
        for name in ordered_job_names(job_map):
            status = job_status(job_map.get(name))
            if seen_jobs.get(name) != status:
                print(f"[{elapsed:5.0f}s] {name}: {status}")
                seen_jobs[name] = status
        update_tracking_state(
            state_record,
            state_path,
            pipeline_id=pipeline_id,
            pipeline_number=pipeline_number,
            project_slug=project_slug,
            workflow_id=workflow_id,
            workflow_status=workflow_status,
            pipeline_status=pipeline_status,
            job_map=job_map,
        )
        if workflow is not None and workflow_status in TRANSACTION_WORKFLOW_STATUSES:
            ok = workflow_status == SUCCESS_STATUS and all(
                job_status(job_map.get(name)) == SUCCESS_STATUS for name in EXPECTED_JOBS
            )
            if workflow_status == SUCCESS_STATUS and not ok:
                print("ERROR: CircleCI workflow reported success but expected jobs did not all succeed")
            update_tracking_state(
                state_record,
                state_path,
                pipeline_id=pipeline_id,
                pipeline_number=pipeline_number,
                project_slug=project_slug,
                workflow_id=workflow_id,
                workflow_status=workflow_status,
                pipeline_status=pipeline_status,
                job_map=job_map,
                final=True,
                ok=ok,
            )
            print_report(
                pipeline_id=pipeline_id,
                url=url,
                version=version,
                head=head,
                pr_number=pr_number,
                workflow_status=workflow_status,
                job_map=job_map,
                ok=ok,
            )
            return ok
        if workflow is None and pipeline_status in TERMINAL_PIPELINE_STATUSES:
            ok = False
            if pipeline_status == SUCCESS_STATUS:
                print("ERROR: pipeline reached success state without a visible workflow")
            update_tracking_state(
                state_record,
                state_path,
                pipeline_id=pipeline_id,
                pipeline_number=pipeline_number,
                project_slug=project_slug,
                workflow_id=workflow_id,
                workflow_status=workflow_status or pipeline_status,
                pipeline_status=pipeline_status,
                job_map=job_map,
                final=True,
                ok=ok,
            )
            print_report(
                pipeline_id=pipeline_id,
                url=url,
                version=version,
                head=head,
                pr_number=pr_number,
                workflow_status=workflow_status or pipeline_status,
                job_map=job_map,
                ok=ok,
            )
            return False
        if elapsed >= timeout:
            raise TrackingTimeout(
                f"Timed out after {int(timeout)}s tracking pipeline {pipeline_id}. "
                f"Resume with: bidar status {pipeline_id} --watch"
            )
        remaining = timeout - elapsed
        time.sleep(max(0.01, min(interval, remaining)))


class ReleaseLock:
    """Serialize local VPS release operations for one repository."""

    def __init__(self, directory: Path, repo: Path):
        key = hashlib.sha256(str(repo).encode("utf-8")).hexdigest()[:16]
        self.directory = directory
        self.path = directory / f"repo-{key}.lock"
        self.fd: int | None = None

    def __enter__(self) -> "ReleaseLock":
        _secure_private_dir(self.directory)
        fd = os.open(str(self.path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise RuntimeError(
                "Another 'bidar release' operation is already running for this repository"
            ) from None
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        self.fd = fd
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.fd is not None:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)
                self.fd = None


def _normalize_artifact_path(value: str) -> str:
    text = str(value or "").replace("\\", "/")
    while text.startswith("/"):
        text = text[1:]
    return text


def _select_artifact(items: list[dict], expected_path: str) -> dict:
    norm_expected = _normalize_artifact_path(expected_path)
    exact = [item for item in items if _normalize_artifact_path(item.get("path")) == norm_expected]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise RuntimeError(f"CircleCI returned duplicate artifacts for {norm_expected}")
    suffix = [
        item
        for item in items
        if _normalize_artifact_path(item.get("path")).endswith("/" + norm_expected)
    ]
    if len(suffix) == 1:
        return suffix[0]
    if len(suffix) > 1:
        raise RuntimeError(f"CircleCI returned ambiguous artifacts for {norm_expected}")
    raise RuntimeError(f"CircleCI build artifact is missing: {norm_expected}")


def _successful_pipeline_context(client: CircleCiClient, cfg: Config, pipeline_id: str) -> tuple[dict[str, dict], int]:
    pipeline = client.get_pipeline(pipeline_id)
    pipeline_slug = str(pipeline.get("project_slug") or cfg.project_slug)
    if pipeline_slug.lower() != cfg.project_slug.lower():
        raise RuntimeError(
            f"Pipeline {pipeline_id} belongs to {pipeline_slug}, expected {cfg.project_slug}"
        )
    workflows = client.get_workflows(pipeline_id)
    workflow = choose_workflow(workflows)
    if workflow is None:
        raise RuntimeError(f"Pipeline {pipeline_id} has no visible release workflow")
    workflow_status = str(workflow.get("status") or "").lower()
    if workflow_status != SUCCESS_STATUS:
        raise RuntimeError(
            f"Pipeline {pipeline_id} workflow status is {workflow_status or 'unknown'}, expected success"
        )
    workflow_id = str(workflow.get("id") or "")
    if not workflow_id:
        raise RuntimeError(f"Pipeline {pipeline_id} workflow id is missing")
    job_map = latest_job_map(client.get_workflow_jobs(workflow_id))
    failed = [
        name for name in EXPECTED_JOBS if job_status(job_map.get(name)) != SUCCESS_STATUS
    ]
    if failed:
        details = ", ".join(f"{name}={job_status(job_map.get(name))}" for name in failed)
        raise RuntimeError(f"CircleCI pipeline {pipeline_id} is not fully successful: {details}")
    build_job = job_map["build_windows"]
    try:
        job_number = int(build_job.get("job_number") or 0)
    except (TypeError, ValueError):
        job_number = 0
    if job_number <= 0:
        raise RuntimeError("CircleCI build_windows job has no valid job_number")
    return job_map, job_number


def _download_verified_bundle(
    client: CircleCiClient,
    cfg: Config,
    state_record: dict,
    dest_dir: Path,
) -> tuple[dict, Path]:
    pipeline_id = str(state_record.get("pipeline_id") or "")
    if not pipeline_id:
        raise RuntimeError("Cannot download artifacts without a tracked pipeline id")
    _, job_number = _successful_pipeline_context(client, cfg, pipeline_id)
    version = str(state_record.get("version") or "")
    head = str(state_record.get("pr_head_sha") or "")
    params = {
        "PR_NUMBER": str(state_record.get("pr_number") or ""),
        "PR_HEAD_SHA": head,
        "RELEASE_ID": str(state_record.get("release_id") or ""),
        "REQUESTED_BY": str(state_record.get("requested_by") or ""),
        "TRIGGERED_AT": str(state_record.get("triggered_at") or ""),
    }
    items = client.get_job_artifacts(cfg.project_slug, job_number)
    meta_item = _select_artifact(items, "artifacts/metadata.json")
    exe_rel = f"dist/desktop/bidar-app.{version}.exe"
    sidecar_rel = exe_rel + ".sha256"
    exe_item = _select_artifact(items, exe_rel)
    sidecar_item = _select_artifact(items, sidecar_rel)

    metadata_path = dest_dir / "metadata.json"
    client.download_artifact(meta_item["url"], metadata_path, max_bytes=1024 * 1024)
    meta = gate.load_metadata(metadata_path)
    gate.verify_metadata_params(meta, params=params)
    if meta["version"] != version:
        raise RuntimeError(f"Artifact metadata version {meta['version']} != expected {version}")
    if meta["commit_sha"] != head:
        raise RuntimeError("Artifact metadata commit does not match requested PR head")

    artifact_dir = dest_dir / "dist" / "desktop"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    exe_path = artifact_dir / f"bidar-app.{meta['version']}.exe"
    sidecar_path = Path(str(exe_path) + ".sha256")
    client.download_artifact(exe_item["url"], exe_path, max_bytes=512 * 1024 * 1024)
    client.download_artifact(sidecar_item["url"], sidecar_path, max_bytes=64 * 1024)
    gate.verify_artifact_matches_metadata(meta, artifact_dir)
    print(
        f"PASS downloaded and verified CircleCI artifacts for {version}: "
        f"sha256={meta['sha256']} size={exe_path.stat().st_size}"
    )
    return meta, artifact_dir


def _orchestrate_deploy_verify(
    client: CircleCiClient,
    cfg: Config,
    args: argparse.Namespace,
    state_record: dict,
    *,
    dry_run: bool = False,
) -> int:
    version = str(state_record.get("version") or "")
    version_utils.validate_release_version(version)
    deploy_status = str(state_record.get("deploy_status") or "pending")
    latest = version_utils.fetch_production_latest(cfg.production_url)
    if deploy_status == "passed":
        status = version_utils.compare_versions(version, latest)
        if status == "older":
            raise version_utils.VersionGuardError(
                f"Production latest is {latest}, newer than deployed version {version}"
            )
        if status != "same":
            raise RuntimeError(
                f"Production latest is {latest or '<none>'}, expected already-deployed {version}; "
                "refusing to verify an inconsistent deployment"
            )
        print(
            f"PASS production already reports {version}; resuming production verification "
            "without redeploying"
        )
    else:
        version_utils.assert_monotonic_newer(version, latest)
        print(
            f"PASS monotonic version guard: production latest {latest or '<none>'}; "
            f"{version} is newer"
        )
    if dry_run:
        if deploy_status == "passed":
            print("[dry-run] would download verified pipeline artifacts and run production verification")
        else:
            print(
                "[dry-run] would download verified pipeline artifacts, deploy locally on the VPS "
                "with rollback protection, and verify production"
            )
        return 0

    with tempfile.TemporaryDirectory(prefix="bidar-artifacts-") as tmp:
        tmp_path = Path(tmp)
        os.chmod(tmp_path, 0o700)
        meta, artifact_dir = _download_verified_bundle(client, cfg, state_record, tmp_path)
        if deploy_status != "passed":
            state_record["deploy_status"] = "running"
            state_record["deploy_error"] = None
            state_record["result"] = "deploying"
            save_state(cfg.state_dir, cfg.repo, state_record)
            run_key = f"{version}-{str(state_record.get('release_id') or 'run')[:12]}-{int(time.time())}"
            try:
                deploy_local.deploy_local(cfg.app_dir, artifact_dir, meta, run_key)
            except Exception as exc:
                message = sanitize_text(str(exc))[:500]
                state_record["deploy_status"] = "failed"
                state_record["deploy_error"] = message
                state_record["result"] = "failed"
                state_record["finished_at"] = utc_now()
                save_state(cfg.state_dir, cfg.repo, state_record)
                raise RuntimeError(f"Local VPS deployment failed: {message}") from None
            state_record["deploy_status"] = "passed"
            state_record["deploy_error"] = None
            save_state(cfg.state_dir, cfg.repo, state_record)
            print(f"PASS local VPS deployment completed for {version} at {meta['commit_sha']}")

        state_record["verify_status"] = "running"
        state_record["verify_error"] = None
        state_record["result"] = "verifying"
        save_state(cfg.state_dir, cfg.repo, state_record)
        try:
            verify_production.verify_production(
                meta,
                artifact_dir,
                base=cfg.production_url,
                github_repository=cfg.project_slug,
            )
        except Exception as exc:
            message = sanitize_text(str(exc))[:500]
            state_record["verify_status"] = "failed"
            state_record["verify_error"] = message
            state_record["result"] = "failed"
            state_record["finished_at"] = utc_now()
            save_state(cfg.state_dir, cfg.repo, state_record)
            raise RuntimeError(f"Production verification failed: {message}") from None
        state_record["verify_status"] = "passed"
        state_record["verify_error"] = None
        state_record["pipeline_result"] = state_record.get("pipeline_result") or "passed"
        state_record["result"] = "passed"
        state_record["finished_at"] = utc_now()
        save_state(cfg.state_dir, cfg.repo, state_record)
    print(
        f"PASS release complete: {version} built and tested on CircleCI, deployed locally on the "
        "VPS, and verified in production"
    )
    return 0


def load_release_config(args: argparse.Namespace, repo: Path, remote: str) -> Config:
    cfg_dir = config_dir()
    state = state_dir()
    token = load_token(args)
    hmac_key = load_hmac_key(args)
    project_slug = load_project_slug(args, repo, remote, cfg_dir)
    requested_by = requested_by_value(args, repo)
    api_base = api_base_value(args)
    prod_url = production_url_value(args)
    app_dir = deploy_app_dir_value(args, repo)
    return Config(
        repo=repo,
        branch=current_branch(repo),
        remote=remote,
        project_slug=project_slug,
        token=token,
        hmac_key=hmac_key,
        requested_by=requested_by,
        api_base=api_base,
        production_url=prod_url,
        config_dir=cfg_dir,
        state_dir=state,
        app_dir=app_dir,
    )


def _run_release_locked(args: argparse.Namespace, repo: Path, branch: str, cfg: Config) -> int:
    dirty = dirty_entries(repo)
    validate_release_tree(repo, dirty)
    client = CircleCiClient(cfg.token, api_base=cfg.api_base)
    if not args.dry_run:
        try:
            me = client.get_me()
        except CircleCiError as exc:
            raise RuntimeError(
                f"CircleCI preflight failed with the configured token/API base: {exc}"
            ) from None
        login = me.get("login") or me.get("name") or ""
        if login:
            print(f"PASS CircleCI authentication preflight: {login}")
    if dirty:
        commit_changes(repo, branch, args, dirty)
        if args.dry_run:
            print("[dry-run] no commit, push, or CircleCI trigger was performed")
            return 0
    else:
        print("PASS working tree is clean")
    head = head_sha(repo)
    version = version_for_commit(repo)
    print(f"  version:      {version} ({head[:12]})")
    push_needed = sync_and_verify_push(repo, cfg.remote, branch, args, head)
    if args.dry_run and push_needed:
        print("[dry-run] PR resolution and signed trigger preview require the pushed commit")
        return 0
    pr_number = resolve_pr(repo, cfg.remote, head, args.pr)
    print(f"PASS resolved PR #{pr_number} at {head[:12]}")
    tag_ref = f"refs/tags/desktop-{version}"
    tag_sha = remote_ref_sha(repo, cfg.remote, tag_ref)
    if tag_sha is not None and tag_sha != head:
        raise RuntimeError(
            f"Remote tag desktop-{version} already points to {tag_sha}, not {head}; "
            "this version cannot be reused. Inspect remote history/tag; force-push is not allowed."
        )
    state_path = state_path_for(cfg.state_dir, repo)
    state_record = load_state(cfg.state_dir, repo)

    if state_record and state_record.get("pipeline_id"):
        existing_pid = str(state_record["pipeline_id"])
        try:
            existing_pipeline = client.get_pipeline(existing_pid)
        except CircleCiError as exc:
            if exc.status == 404:
                existing_pipeline = None
                state_record["status"] = "missing"
                state_record["result"] = "missing"
                save_state(cfg.state_dir, repo, state_record)
            else:
                raise RuntimeError(
                    f"Cannot check existing pipeline {existing_pid} before triggering a duplicate: {exc}"
                ) from None
        if existing_pipeline is not None:
            existing_status = str(existing_pipeline.get("state") or "").lower()
            same_target = (
                state_record.get("pr_head_sha") == head
                and state_record.get("version") == version
            )
            if existing_status not in TERMINAL_PIPELINE_STATUSES:
                if not args.rerun:
                    if same_target:
                        print(
                            f"Active pipeline {existing_pid} is still {existing_status}; "
                            "attaching to it instead of triggering a duplicate."
                        )
                        if args.dry_run:
                            print("[dry-run] would attach to the active pipeline")
                            return 0
                        ok = track_pipeline(
                            client,
                            existing_pid,
                            project_slug=cfg.project_slug,
                            pipeline_number=state_record.get("pipeline_number"),
                            version=state_record.get("version"),
                            head=state_record.get("pr_head_sha"),
                            pr_number=state_record.get("pr_number"),
                            interval=args.interval,
                            timeout=args.timeout,
                            state_record=state_record,
                            state_path=state_path,
                        )
                        if not ok:
                            return 1
                        return _orchestrate_deploy_verify(client, cfg, args, state_record)
                    raise RuntimeError(
                        f"Another pipeline {existing_pid} is still active for commit "
                        f"{state_record.get('pr_head_sha')}; wait for it (bidar status {existing_pid}) "
                        "or use --rerun if you intentionally want another pipeline."
                    )
                print(
                    f"WARN pipeline {existing_pid} is still {existing_status}; --rerun will "
                    "trigger an additional pipeline"
                )
            elif existing_status == SUCCESS_STATUS and not args.rerun and same_target:
                complete = (
                    state_record.get("result") == "passed"
                    and state_record.get("deploy_status") == "passed"
                    and state_record.get("verify_status") == "passed"
                )
                if complete:
                    print(
                        f"Local state shows release {version} for pipeline {existing_pid} already "
                        "completed (built, tested, released, deployed, and verified). No duplicate "
                        "release was triggered."
                    )
                    return 0
                print(
                    f"Local state shows pipeline {existing_pid} already succeeded for {version} at "
                    f"{head[:12]}; resuming VPS-local deployment/verification without triggering a duplicate."
                )
                if args.dry_run:
                    return _orchestrate_deploy_verify(client, cfg, args, state_record, dry_run=True)
                ok = track_pipeline(
                    client,
                    existing_pid,
                    project_slug=cfg.project_slug,
                    pipeline_number=state_record.get("pipeline_number"),
                    version=state_record.get("version"),
                    head=state_record.get("pr_head_sha"),
                    pr_number=state_record.get("pr_number"),
                    interval=args.interval,
                    timeout=args.timeout,
                    state_record=state_record,
                    state_path=state_path,
                )
                if not ok:
                    return 1
                return _orchestrate_deploy_verify(client, cfg, args, state_record)
            elif existing_status == SUCCESS_STATUS and args.rerun and same_target:
                print(
                    f"WARN pipeline {existing_pid} already succeeded for this commit; --rerun will "
                    "request another pipeline (monotonic version guard and all gates still apply)"
                )

    latest = version_utils.fetch_production_latest(cfg.production_url)
    version_utils.assert_monotonic_newer(version, latest)
    print(
        f"PASS monotonic version guard: production latest {latest or '<none>'}; "
        f"{version} is newer"
    )
    if tag_sha is not None and tag_sha == head:
        if not args.rerun:
            raise RuntimeError(
                f"Tag desktop-{version} already exists at this commit, but no resumable successful "
                "local pipeline state was found. Inspect CircleCI/local state and use "
                "'bidar release --rerun' only to intentionally trigger a new pipeline; the monotonic "
                "version guard still applies."
            )
        print(f"WARN tag desktop-{version} already exists at this commit; continuing because --rerun was given")
    if state_record and not state_record.get("pipeline_id"):
        previous_status = str(state_record.get("status") or "").lower()
        if (
            previous_status in {"triggering", "trigger_uncertain"}
            and state_record.get("pr_head_sha") == head
            and not args.rerun
        ):
            raise RuntimeError(
                "A previous CircleCI trigger attempt for this commit is unconfirmed "
                f"(release_id {state_record.get('release_id')}). A pipeline may have been created. "
                "Inspect CircleCI for this commit/release id before retrying; use "
                "'bidar release --rerun' only after confirming no pipeline exists."
            )
        if previous_status in {"triggering", "trigger_uncertain"} and state_record.get("pr_head_sha") == head:
            print("WARN previous trigger attempt is unconfirmed; --rerun will trigger another pipeline")

    release_id = secrets.token_hex(16)
    triggered_at = utc_now()
    signature = release_auth.sign_trigger(
        cfg.hmac_key,
        release_id=release_id,
        pr_number=pr_number,
        pr_head_sha=head,
        requested_by=cfg.requested_by,
        triggered_at=triggered_at,
    )
    parameters = {
        "release_requested": True,
        "release_id": release_id,
        "pr_number": pr_number,
        "pr_head_sha": head,
        "requested_by": cfg.requested_by,
        "triggered_at": triggered_at,
        "trigger_signature": signature,
    }
    print("Release trigger parameters:")
    print("  release_requested: true")
    print(f"  release_id:        {release_id}")
    print(f"  pr_number:         {pr_number}")
    print(f"  pr_head_sha:       {head}")
    print(f"  requested_by:      {cfg.requested_by}")
    print(f"  triggered_at:      {triggered_at}")
    if args.dry_run:
        print("  trigger_signature: <redacted; 64 hex chars>")
        print("[dry-run] validation passed; no commit, push, CircleCI trigger, deploy, or state write was performed")
        return 0
    confirm(
        f"Trigger CircleCI release pipeline for {version} (PR #{pr_number}, commit {head[:12]})?",
        args.yes,
    )
    state_record = {
        "repo": str(repo),
        "branch": branch,
        "remote": cfg.remote,
        "project_slug": cfg.project_slug,
        "pipeline_id": None,
        "pipeline_number": None,
        "release_id": release_id,
        "pr_number": pr_number,
        "pr_head_sha": head,
        "version": version,
        "requested_by": cfg.requested_by,
        "triggered_at": triggered_at,
        "status": "triggering",
        "result": "pending",
        "pipeline_result": None,
        "workflow_id": None,
        "workflow_name": "desktop_release",
        "workflow_status": "",
        "jobs": {},
        "deploy_status": "pending",
        "deploy_error": None,
        "verify_status": "pending",
        "verify_error": None,
        "started_at": utc_now(),
        "finished_at": None,
    }
    save_state(cfg.state_dir, repo, state_record)
    try:
        response = client.trigger_pipeline(cfg.project_slug, "master", parameters)
    except CircleCiError as exc:
        rejected = exc.status is not None and 400 <= exc.status < 500 and exc.status != 408
        state_record["trigger_error"] = sanitize_text(str(exc))[:400]
        if rejected:
            state_record["status"] = "trigger_rejected"
            state_record["result"] = "failed"
            save_state(cfg.state_dir, repo, state_record)
            raise RuntimeError(
                f"CircleCI rejected the pipeline trigger: {sanitize_text(str(exc))}. Verify the "
                "project slug, token, and CircleCI project settings before retrying."
            ) from None
        state_record["status"] = "trigger_uncertain"
        state_record["result"] = "uncertain"
        save_state(cfg.state_dir, repo, state_record)
        raise RuntimeError(
            f"CircleCI trigger outcome is uncertain: {sanitize_text(str(exc))}. A pipeline may "
            f"have been created under release_id {release_id}. Inspect CircleCI for commit {head[:12]} "
            "before retrying; use 'bidar release --rerun' only after confirming no pipeline exists."
        ) from None
    except BaseException as exc:
        state_record["status"] = "trigger_uncertain"
        state_record["result"] = "uncertain"
        state_record["trigger_error"] = sanitize_text(str(exc))[:400] or "interrupted"
        save_state(cfg.state_dir, repo, state_record)
        if isinstance(exc, KeyboardInterrupt):
            raise
        raise RuntimeError(
            f"CircleCI trigger outcome is uncertain: {sanitize_text(str(exc)) or 'interrupted'}. "
            f"A pipeline may have been created under release_id {release_id}. Inspect CircleCI for "
            "commit " + head[:12] + " before retrying; use 'bidar release --rerun' only after "
            "confirming no pipeline exists."
        ) from None
    pipeline_id = str(response.get("id") or "")
    if not pipeline_id:
        state_record["status"] = "trigger_uncertain"
        state_record["result"] = "uncertain"
        state_record["trigger_error"] = "trigger response did not contain a pipeline id"
        save_state(cfg.state_dir, repo, state_record)
        raise RuntimeError(
            "CircleCI trigger response did not contain a pipeline id; outcome is uncertain. "
            "Inspect CircleCI before retrying and use --rerun only after confirming no pipeline exists."
        )
    pipeline_number = response.get("number")
    print(f"PASS triggered CircleCI pipeline {pipeline_id}")
    print(
        "  url: "
        + pipeline_ui_url(cfg.api_base, cfg.project_slug, pipeline_number, None)
    )
    state_record["pipeline_id"] = pipeline_id
    state_record["pipeline_number"] = pipeline_number
    state_record["status"] = "triggered"
    state_record["result"] = "pending"
    state_record["trigger_error"] = None
    save_state(cfg.state_dir, repo, state_record)
    try:
        ok = track_pipeline(
            client,
            pipeline_id,
            project_slug=cfg.project_slug,
            pipeline_number=pipeline_number,
            version=version,
            head=head,
            pr_number=pr_number,
            interval=args.interval,
            timeout=args.timeout,
            state_record=state_record,
            state_path=state_path,
        )
    except KeyboardInterrupt:
        print(
            f"\nInterrupted; pipeline state is saved. Resume with: bidar status {pipeline_id} --watch",
            file=sys.stderr,
        )
        return 130
    if not ok:
        return 1
    return _orchestrate_deploy_verify(client, cfg, args, state_record)


def run_release(args: argparse.Namespace) -> int:
    if args.pr is not None and args.pr <= 0:
        raise RuntimeError("--pr must be a positive pull request number")
    repo = discover_repo(args.repo)
    branch = current_branch(repo)
    ensure_remote(repo, args.remote)
    cfg = load_release_config(args, repo, args.remote)
    print("Bidar release (Linux VPS operator)")
    print(f"  repo:         {repo}")
    print(f"  deploy_dir:   {cfg.app_dir}")
    print(f"  branch:       {branch}")
    print(f"  remote:       {cfg.remote}")
    print(f"  project:      {cfg.project_slug}")
    print(f"  requested_by: {cfg.requested_by}")
    with ReleaseLock(cfg.state_dir, repo):
        return _run_release_locked(args, repo, branch, cfg)


def run_status(args: argparse.Namespace) -> int:
    state = state_dir()
    token = load_token(args)
    api_base = api_base_value(args)
    repo: Path | None = None
    try:
        repo = discover_repo(args.repo)
    except RuntimeError:
        repo = None
    pipeline_id = (args.pipeline_id or "").strip()
    state_record: dict | None = None
    state_path: Path | None = None
    if repo is not None:
        state_path = state_path_for(state, repo)
        try:
            existing_state = load_state(state, repo)
        except RuntimeError:
            existing_state = None
        if not pipeline_id and existing_state and existing_state.get("pipeline_id"):
            pipeline_id = str(existing_state["pipeline_id"])
        if existing_state and pipeline_id and str(existing_state.get("pipeline_id")) == pipeline_id:
            state_record = existing_state
    if not pipeline_id:
        raise RuntimeError(
            "No pipeline id was given and no tracked local release state was found; "
            "use 'bidar status <pipeline-id>'"
        )
    client = CircleCiClient(token, api_base=api_base)
    if args.watch:
        if state_record is None and repo is not None and state_path is not None:
            state_record = {
                "repo": str(repo),
                "project_slug": (os.environ.get("CIRCLECI_PROJECT_SLUG") or "").strip(),
                "pipeline_id": pipeline_id,
                "branch": "",
                "pr_head_sha": None,
                "pr_number": None,
                "version": None,
                "status": "tracking",
                "result": "pending",
                "workflow_id": None,
                "workflow_name": "desktop_release",
                "workflow_status": "",
                "jobs": {},
            }
        ok = track_pipeline(
            client,
            pipeline_id,
            project_slug=(state_record or {}).get("project_slug") or "",
            pipeline_number=(state_record or {}).get("pipeline_number"),
            version=(state_record or {}).get("version"),
            head=(state_record or {}).get("pr_head_sha"),
            pr_number=(state_record or {}).get("pr_number"),
            interval=args.interval,
            timeout=args.timeout,
            state_record=state_record,
            state_path=state_path,
        )
        return 0 if ok else 1
    try:
        pipeline = client.get_pipeline(pipeline_id)
        workflows = client.get_workflows(pipeline_id)
        workflow = choose_workflow(workflows)
        workflow_id = str(workflow.get("id") or "") if workflow else None
        job_map = latest_job_map(client.get_workflow_jobs(workflow_id)) if workflow_id else {}
    except CircleCiError as exc:
        raise RuntimeError(f"CircleCI status request failed: {exc}") from None
    pipeline_status = str(pipeline.get("state") or "unknown").lower()
    workflow_status = str(workflow.get("status") or "unknown").lower() if workflow else "missing"
    project_slug = str(pipeline.get("project_slug") or (state_record or {}).get("project_slug") or "")
    pipeline_number = pipeline.get("number") or (state_record or {}).get("pipeline_number")
    url = pipeline_ui_url(api_base, project_slug, pipeline_number, workflow_id)
    print(f"Pipeline {pipeline_id}: state={pipeline_status}")
    if url:
        print(f"URL: {url}")
    if workflow:
        print(f"Workflow {workflow.get('name') or 'desktop_release'}: status={workflow_status}")
    else:
        print("Workflow: not created yet")
    print("Jobs:")
    for name in EXPECTED_JOBS:
        print(f"  {JOB_LABELS[name]:<25} {name:<18} {job_status(job_map.get(name))}")
    for name in ordered_job_names(job_map):
        if name not in EXPECTED_JOBS:
            print(f"  {'Additional job':<25} {name:<18} {job_status(job_map.get(name))}")
    if state_record:
        deploy_status = state_record.get("deploy_status")
        verify_status = state_record.get("verify_status")
        if deploy_status:
            print(f"Local VPS deploy: {deploy_status}")
        if verify_status:
            print(f"Local production verification: {verify_status}")
        if state_record.get("result"):
            print(f"Local release result: {state_record.get('result')}")
    if workflow and workflow_status in TRANSACTION_WORKFLOW_STATUSES:
        ok = workflow_status == SUCCESS_STATUS and all(
            job_status(job_map.get(name)) == SUCCESS_STATUS for name in EXPECTED_JOBS
        )
        if ok:
            return 0
        return 1
    if workflow is None and pipeline_status in TERMINAL_PIPELINE_STATUSES:
        return 0 if pipeline_status == SUCCESS_STATUS else 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bidar",
        description="Bidar desktop release controller for the Linux VPS (CircleCI API v2, no GitHub Actions)",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    release = sub.add_parser("release", help="validate, commit/push with confirmation, trigger/track CircleCI, deploy locally on VPS, verify production")
    release.add_argument("--repo", default=".", help="repository path (default: current directory)")
    release.add_argument("--remote", default="origin", help="git remote (default: origin)")
    release.add_argument("--pr", type=int, default=None, help="pull request number (auto-detected from refs/pull/*/head)")
    release.add_argument("-m", "--message", default=None, help="commit message when the working tree is dirty")
    release.add_argument("-y", "--yes", action="store_true", help="auto-confirm commit, push, and pipeline trigger")
    release.add_argument("--dry-run", action="store_true", help="validate and print the plan without committing, pushing, triggering, deploying, or writing state")
    release.add_argument("--rerun", action="store_true", help="intentionally trigger another pipeline despite existing state/tag checks; never bypasses security gates or the monotonic version guard")
    release.add_argument("--project-slug", default=None, help="CircleCI project slug gh/<owner>/<repo>")
    release.add_argument("--api-base", default=None, help="CircleCI API base URL (default: https://circleci.com)")
    release.add_argument("--production-url", default=None, help="production base URL for monotonic guard and verification")
    release.add_argument("--app-dir", default=None, help="VPS deployment checkout directory (default: repository path or BIDAR_DEPLOY_APP_DIR)")
    release.add_argument("--requested-by", default=None, help="operator identity stored in the signed trigger")
    release.add_argument("--token-file", default=None, help="path to a mode-600 file containing the CircleCI API token")
    release.add_argument("--trigger-key-file", default=None, help="path to a mode-600 file containing BIDAR_TRIGGER_HMAC_KEY")
    release.add_argument("--timeout", type=float, default=3600.0, help="pipeline tracking timeout in seconds (default: 3600)")
    release.add_argument("--interval", type=float, default=10.0, help="polling interval in seconds (default: 10)")
    status = sub.add_parser("status", help="show or watch CircleCI pipeline and job statuses")
    status.add_argument("pipeline_id", nargs="?", default=None, help="CircleCI pipeline id (default: local tracked state)")
    status.add_argument("--repo", default=".", help="repository path used to find local tracked state")
    status.add_argument("--watch", action="store_true", help="poll until the workflow reaches a terminal state")
    status.add_argument("--api-base", default=None, help="CircleCI API base URL")
    status.add_argument("--token-file", default=None, help="path to a mode-600 file containing the CircleCI API token")
    status.add_argument("--timeout", type=float, default=3600.0, help="watch timeout in seconds (default: 3600)")
    status.add_argument("--interval", type=float, default=10.0, help="polling interval in seconds (default: 10)")
    return parser


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < (3, 10):
        print("ERROR: Bidar release CLI requires Python 3.10 or newer", file=sys.stderr)
        return 1
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "release":
            return run_release(args)
        if args.command == "status":
            return run_status(args)
        raise RuntimeError(f"Unknown command: {args.command}")
    except ReleaseCancelled as exc:
        print(f"ABORTED: {sanitize_text(str(exc))}")
        return 2
    except TrackingTimeout as exc:
        print(f"TIMEOUT: {sanitize_text(str(exc))}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"ERROR: {sanitize_text(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
