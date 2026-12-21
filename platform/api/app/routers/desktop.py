"""Published desktop builds — the download a customer clicks.

Files are dropped into a directory by the operator (`platform/desktop/build-payload.sh` on this
VPS, or `platform/desktop/build.ps1` on a Windows box) and never written by the API. Nothing here
generates or signs a build; it only lists what is on disk, streams it, and hands out the script
that installs it.

Public on purpose: the artifact is meant for anyone holding the link, and a desktop build carries
no server secret (EDITION=desktop gets its JWT/connector keys from %LOCALAPPDATA%\\Bidar on first
run). Access control, if it is ever needed, belongs in front of this (a licence check at
activation), not in a directory listing.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

from app.config import get_settings

logger = logging.getLogger("desktop_releases")
router = APIRouter(prefix="/desktop", tags=["desktop"])

RELEASES_DIR_ENV = "BIDAR_RELEASES_DIR"
_DEFAULT_DIR = "/var/lib/bidar/releases"

# New exe releases use bidar-app.vN.exe; legacy timestamped names stay readable.
_APP_ARTIFACT = re.compile(
    r"^bidar-app\.(?P<version>[vD][0-9]+(?:\.[0-9]+)*)\.(?P<ext>exe)$"
)
_ARTIFACT = re.compile(
    r"^bidar-desktop-(?P<version>[0-9][0-9A-Za-z.\-]{0,31})-win-x64-(?P<stamp>\d{8}-\d{4})\.(?P<ext>exe|zip)$"
)

_MEDIA_TYPES = {"exe": "application/x-msdownload", "zip": "application/zip"}


def releases_dir() -> Path:
    raw = (os.environ.get(RELEASES_DIR_ENV) or "").strip()
    return Path(raw or _DEFAULT_DIR)


# (path -> (mtime, size, sha256)); hashing a 100 MB zip on every page view is not acceptable.
_HASH_CACHE: dict[str, tuple[int, int, str]] = {}


def _sha256(path: Path) -> str:
    key = str(path)
    stat = path.stat()
    cached = _HASH_CACHE.get(key)
    if cached and cached[0] == int(stat.st_mtime) and cached[1] == stat.st_size:
        return cached[2]
    sidecar = Path(str(path) + ".sha256")
    digest = ""
    if sidecar.is_file():
        digest = sidecar.read_text(encoding="utf-8").strip().split()[0].lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            digest = ""
    if not digest:
        hasher = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                hasher.update(chunk)
        digest = hasher.hexdigest()
    _HASH_CACHE[key] = (int(stat.st_mtime), stat.st_size, digest)
    return digest


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.lstrip("vD").split("."))


def _release_sort_key(item: dict) -> tuple:
    if not item["stamp"]:  # bidar-app.* releases carry no stamp; legacy bidar-desktop-* do
        return (1, _version_key(item["version"]), item["built_at"], item["kind"] == "exe")
    return (0, (), item["stamp"], item["kind"] == "exe")


def _artifacts() -> list[dict]:
    root = releases_dir()
    if not root.is_dir():
        return []
    items = []
    for entry in sorted(root.iterdir()):
        app_match = _APP_ARTIFACT.match(entry.name)
        legacy_match = None if app_match else _ARTIFACT.match(entry.name)
        match = app_match or legacy_match
        if not match or not entry.is_file():
            continue
        items.append(
            {
                "version": match.group("version"),
                "filename": entry.name,
                "kind": match.group("ext"),
                "stamp": "" if app_match else legacy_match.group("stamp"),
                "size_bytes": entry.stat().st_size,
                "built_at": int(entry.stat().st_mtime),
                "sha256": _sha256(entry),
                "download_url": f"/api/desktop/download/{match.group('version')}",
            }
        )
    # New-format releases win over legacy ones, v2 over v1, then newest build time; an exe beats
    # a zip built in the same minute because the customer wants the double-clickable file.
    items.sort(key=_release_sort_key, reverse=True)
    return items


def _resolve(version: str) -> Path:
    """Never build a path from the URL: pick a name out of the already-validated listing."""
    root = releases_dir()
    items = _artifacts()
    if version == "latest":
        chosen = items[0]["filename"] if items else ""
    else:
        chosen = next((i["filename"] for i in items if i["version"] == version), "")
    if not chosen:
        raise HTTPException(status_code=404, detail="نسخه‌ای منتشر نشده است" if not items else "نسخه پیدا نشد")
    target = (root / chosen).resolve()
    if not target.is_relative_to(root.resolve()) or not target.is_file():
        raise HTTPException(status_code=404, detail="فایل پیدا نشد")
    return target


@router.get("/releases")
def list_releases():
    items = _artifacts()
    return {
        "ok": True,
        "count": len(items),
        "latest": items[0]["version"] if items else "",
        "releases": items,
        "server_time": int(time.time()),
    }


@router.get("/download/{version}")
def download(version: str):
    path = _resolve(version)
    return FileResponse(
        path,
        media_type=_MEDIA_TYPES.get(path.suffix.lstrip("."), "application/octet-stream"),
        filename=path.name,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            # Without this, a browser that has the file cached from a previous version keeps
            # serving the old exe after the operator drops a new one under the same name.
            "Accept-Ranges": "bytes",
        },
    )


# ------------------------------------------------------------- one-command install
# The customer pastes a single line into cmd; this is what that line fetches. It installs into
# %LOCALAPPDATA%\Bidar\bidar while the database and the per-install secrets live in
# %LOCALAPPDATA%\Bidar, so re-running it (the update path) can never take customer data with it.
# ASCII only on purpose: it is piped through `iex`, and a mangled byte can break the parse.
_CUSTOMER_SCRIPT = """# Bidar - install / update, Windows 10+, no admin rights, nothing else to install.
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -lt 5) { throw 'Windows 10 or newer is required' }
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$base = '__BIDAR_BASE__'
$root = Join-Path $env:LOCALAPPDATA 'Bidar'
$app = Join-Path $root 'bidar'
$cmd = Join-Path $app 'bidar.cmd'
$stamp = Join-Path $root 'installed.txt'

New-Item -ItemType Directory -Force -Path $root | Out-Null

try { $rel = Invoke-RestMethod -Uri "$base/api/desktop/releases" -UseBasicParsing }
catch { throw "cannot reach $base - check your internet connection" }
if (-not $rel.count) { throw 'no build is published yet' }

$latest = "$($rel.latest)"
$have = ''
if (Test-Path $stamp) { $have = ((Get-Content $stamp -Raw) -as [string]).Trim() }
if ($have -eq $latest -and (Test-Path $cmd)) {
    Write-Host "Bidar $latest is already installed - starting."
    & $cmd
    return
}

$row = $rel.releases | Where-Object { $_.version -eq $latest } | Select-Object -First 1
$zip = Join-Path $env:TEMP 'bidar-win-x64.zip'
$mb = [math]::Round(($row.size_bytes / 1MB), 1)
Write-Host "Downloading Bidar $latest ($mb MB)..."
Invoke-WebRequest -Uri "$base$($row.download_url)" -OutFile $zip -UseBasicParsing

$want = "$($row.sha256)".ToLower()
if ($want.Length -eq 64) {
    $got = (Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $want) {
        Remove-Item $zip -Force -ErrorAction SilentlyContinue
        throw "downloaded file failed its checksum ($got)"
    }
}

Write-Host 'Installing...'
Get-Process python, pythonw -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like "$app*" } | Stop-Process -Force -ErrorAction SilentlyContinue
if (Test-Path $app) { Remove-Item -LiteralPath $app -Recurse -Force }
Expand-Archive -LiteralPath $zip -DestinationPath $root -Force
Set-Content -LiteralPath $stamp -Value $latest -Encoding ASCII
Remove-Item $zip -Force -ErrorAction SilentlyContinue

try {
    $ws = New-Object -ComObject WScript.Shell
    $lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'Bidar.lnk'))
    $lnk.TargetPath = $cmd
    $lnk.WorkingDirectory = $app
    $lnk.Description = 'Bidar'
    $lnk.Save()
} catch { }

Write-Host "Bidar $latest is ready - starting. Look for Bidar in the Start Menu."
& $cmd
"""

_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]*(:[0-9]{2,5})?$")


def _install_base(request: Request) -> str:
    configured = (get_settings().public_base_url or "").strip().rstrip("/")
    if configured.startswith("https://") and "localhost" not in configured:
        return configured
    # Dev fallback only. Host is client-supplied, so it is shape-checked here and PUBLIC_BASE_URL
    # is what a real deployment must set; otherwise a poisoned header rewrites the install script.
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    host = (request.headers.get("host") or "").strip()
    if proto not in ("http", "https") or not _HOST_RE.match(host):
        raise HTTPException(status_code=500, detail="PUBLIC_BASE_URL is not configured")
    return f"{proto}://{host}"


@router.get("/install.ps1", include_in_schema=False)
def install_script(request: Request) -> PlainTextResponse:
    base = _install_base(request)
    body = _CUSTOMER_SCRIPT.replace("__BIDAR_BASE__", base)
    one_line = f'powershell -NoProfile -ExecutionPolicy Bypass -Command "iwr {base}/api/desktop/install.ps1 -UseBasicParsing | iex"'
    return PlainTextResponse(
        body,
        media_type="text/plain; charset=utf-8",
        headers={"X-Bidar-Install-Command": one_line, "Cache-Control": "no-store"},
    )
