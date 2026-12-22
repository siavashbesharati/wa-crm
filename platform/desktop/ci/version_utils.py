"""Shared release-version ordering and fail-closed monotonic version guard."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_PRODUCTION_BASE_URL = "https://bidar-app.ir"
USER_AGENT = "bidar-release-version-guard"

_RELEASE_VERSION = re.compile(r"^D[0-9]+$")
_NUMERIC_VERSION = re.compile(r"^[vD]?([0-9]+(?:\.[0-9]+)*)$")


class VersionGuardError(RuntimeError):
    pass


def validate_release_version(value: str) -> str:
    text = str(value or "").strip()
    if not _RELEASE_VERSION.fullmatch(text):
        raise VersionGuardError(f"Invalid release version {value!r}; expected D<commit-count>")
    return text


def version_key(value: str) -> tuple[int, ...]:
    text = str(value or "").strip()
    match = _NUMERIC_VERSION.fullmatch(text)
    if not match:
        raise VersionGuardError(f"Invalid production latest version {value!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def compare_versions(candidate: str, latest: str | None) -> str:
    """Return 'new' only when candidate is strictly newer than production latest."""
    candidate = validate_release_version(candidate)
    if latest is None or not str(latest).strip():
        return "new"
    candidate_key = version_key(candidate)
    latest_key = version_key(str(latest).strip())
    if candidate_key > latest_key:
        return "new"
    if candidate_key == latest_key:
        return "same"
    return "older"


def assert_monotonic_newer(candidate: str, latest: str | None) -> None:
    status = compare_versions(candidate, latest)
    if status == "new":
        return
    if status == "same":
        raise VersionGuardError(
            f"Monotonic version guard: production already reports latest {latest}; "
            f"{candidate} is not newer. Duplicate release blocked; --rerun cannot bypass this guard."
        )
    raise VersionGuardError(
        f"Monotonic version guard: {candidate} is older than production latest {latest}. "
        "Refusing to release an out-of-date version."
    )


def normalize_production_base_url(raw: str | None = None) -> str:
    value = (
        raw
        or os.environ.get("BIDAR_PRODUCTION_URL")
        or os.environ.get("PRODUCTION_BASE_URL")
        or DEFAULT_PRODUCTION_BASE_URL
    )
    value = str(value).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(value)
    if parsed.username or parsed.password:
        raise VersionGuardError("Production base URL must not contain credentials")
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise VersionGuardError("Production base URL must be an http(s) URL")
    if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise VersionGuardError("Production base URL must use https")
    return value


def fetch_production_latest(base_url: str, *, timeout: int = 15) -> str:
    """Read /api/desktop/releases and return latest, failing closed on any error."""
    url = normalize_production_base_url(base_url).rstrip("/") + "/api/desktop/releases"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "Cache-Control": "no-cache",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                raise VersionGuardError(
                    f"Monotonic version guard: production latest request returned HTTP {resp.status}"
                )
            raw = resp.read(2 * 1024 * 1024)
    except VersionGuardError:
        raise
    except urllib.error.HTTPError as exc:
        raise VersionGuardError(
            f"Monotonic version guard: production latest request returned HTTP {exc.code}"
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise VersionGuardError(
            f"Monotonic version guard: cannot read production latest release: {exc}"
        ) from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise VersionGuardError(
            "Monotonic version guard: production latest response is not valid JSON"
        ) from None
    if not isinstance(payload, dict):
        raise VersionGuardError("Monotonic version guard: production latest response is invalid")
    if payload.get("ok") is not True:
        raise VersionGuardError("Monotonic version guard: production releases endpoint is not ok")
    if "latest" not in payload or not isinstance(payload.get("latest"), str):
        raise VersionGuardError("Monotonic version guard: production response is missing latest")
    latest = payload["latest"].strip()
    if latest:
        version_key(latest)
    return latest
