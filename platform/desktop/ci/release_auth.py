"""Signed local trigger authorization for CircleCI release pipelines.

The VPS `bidar release` command signs a small set of pipeline parameters with a
dedicated HMAC key. The key exists only on the Linux VPS and in the restricted
`bidar-ci-trigger` CircleCI context used by the authorize job.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import datetime, timezone

MIN_KEY_CHARS = 32
MAX_AGE_SECONDS = 1800
MAX_FUTURE_SECONDS = 300

_RELEASE_ID = re.compile(r"^[0-9a-f]{32}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_REQUESTER = re.compile(r"^[A-Za-z0-9._@ -]{1,80}$")
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_SIGNATURE = re.compile(r"^[0-9a-f]{64}$")


def validate_key(key: str) -> None:
    if not isinstance(key, str) or len(key) < MIN_KEY_CHARS:
        raise RuntimeError(
            f"BIDAR_TRIGGER_HMAC_KEY must be at least {MIN_KEY_CHARS} characters; "
            "configure it in the bidar-ci-trigger context and on the Linux VPS"
        )


def normalize_requested_by(value: str) -> str:
    text = str(value or "").strip()
    if not _REQUESTER.fullmatch(text):
        raise RuntimeError(
            "requested_by must be 1-80 characters of letters, digits, '.', '_', '@', '-' or spaces"
        )
    return text


def validate_release_id(value: str) -> str:
    text = str(value or "").strip().lower()
    if not _RELEASE_ID.fullmatch(text):
        raise RuntimeError("release_id must be a 32-character lowercase hex id")
    return text


def _parse_timestamp(value: str) -> datetime:
    text = str(value or "").strip()
    if not _TIMESTAMP.fullmatch(text):
        raise RuntimeError("triggered_at must use UTC format YYYY-MM-DDTHH:MM:SSZ")
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def validate_timestamp(value: str) -> str:
    text = str(value or "").strip()
    _parse_timestamp(text)
    return text


def canonical_payload(
    *,
    release_id: str,
    pr_number: int,
    pr_head_sha: str,
    requested_by: str,
    triggered_at: str,
) -> bytes:
    release_id = validate_release_id(release_id)
    if not isinstance(pr_number, int) or pr_number <= 0:
        raise RuntimeError("pr_number must be a positive integer")
    pr_head_sha = str(pr_head_sha or "").strip().lower()
    if not _SHA.fullmatch(pr_head_sha):
        raise RuntimeError("pr_head_sha must be a 40-character lowercase commit SHA")
    requested_by = normalize_requested_by(requested_by)
    _parse_timestamp(triggered_at)
    payload = {
        "pr_head_sha": pr_head_sha,
        "pr_number": pr_number,
        "release_id": release_id,
        "requested_by": requested_by,
        "triggered_at": str(triggered_at).strip(),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_trigger(
    key: str,
    *,
    release_id: str,
    pr_number: int,
    pr_head_sha: str,
    requested_by: str,
    triggered_at: str,
) -> str:
    validate_key(key)
    payload = canonical_payload(
        release_id=release_id,
        pr_number=pr_number,
        pr_head_sha=pr_head_sha,
        requested_by=requested_by,
        triggered_at=triggered_at,
    )
    return hmac.new(key.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_trigger(
    key: str,
    *,
    release_id: str,
    pr_number: int,
    pr_head_sha: str,
    requested_by: str,
    triggered_at: str,
    signature: str,
    now: datetime | None = None,
) -> None:
    validate_key(key)
    signature = str(signature or "").strip().lower()
    if not _SIGNATURE.fullmatch(signature):
        raise RuntimeError("trigger_signature is missing or malformed")
    parsed_at = _parse_timestamp(triggered_at)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    age = (current - parsed_at).total_seconds()
    if age > MAX_AGE_SECONDS:
        raise RuntimeError(
            f"release trigger signature expired ({int(age)}s old; max {MAX_AGE_SECONDS}s); "
            "run 'bidar release' again"
        )
    if age < -MAX_FUTURE_SECONDS:
        raise RuntimeError("release trigger timestamp is too far in the future")
    payload = canonical_payload(
        release_id=release_id,
        pr_number=pr_number,
        pr_head_sha=pr_head_sha,
        requested_by=requested_by,
        triggered_at=triggered_at,
    )
    expected = hmac.new(key.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise RuntimeError("release trigger signature is invalid")
