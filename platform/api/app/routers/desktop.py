"""Published desktop builds — the download a customer clicks.

Files are dropped into a directory by the operator (`platform/desktop/build-payload.sh` on this
VPS, or `platform/desktop/build.ps1` on a Windows box) and never written by the API. Nothing here
generates or signs a build; it only lists what is on disk, streams it, and hands out the script
that installs it.

Public on purpose: the artifact is meant for anyone holding the link, and a desktop build carries
no server secret (EDITION=desktop gets its JWT/connector keys from %LOCALAPPDATA%\\Bidar on first
run). Access control, if it is ever needed, belongs in front of this (the allowlist in
app/services/entitlements.py decides what a number may use, never who may download a file),
not in a directory listing.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import requests
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import desktop_data_dir, get_settings
from app.database import get_db

logger = logging.getLogger("desktop_releases")
router = APIRouter(prefix="/desktop", tags=["desktop"])

RELEASES_DIR_ENV = "BIDAR_RELEASES_DIR"
_DEFAULT_DIR = "/var/lib/bidar/releases"

# The customer artifact is the Inno Setup installer: one double-click, an uninstall entry, and a
# program folder under Program Files. bidar-desktop-*.zip is the same payload in a zip (internal
# testing, machines that will not run an installer) and bidar-app.*.exe is the older frozen single
# file, whose self-updater still needs to find an exe of its own line.
_APP_ARTIFACT = re.compile(
    r"^bidar-app\.(?P<version>[vD][0-9]+(?:\.[0-9]+)*)\.(?P<ext>exe)$"
)
_ARTIFACT = re.compile(
    r"^bidar-desktop-(?P<version>[0-9][0-9A-Za-z.\-]{0,31})-win-x64-(?P<stamp>\d{8}-\d{4})\.(?P<ext>exe|zip)$"
)
_SETUP_ARTIFACT = re.compile(
    r"^bidar-setup-(?P<version>[vD]?[0-9][0-9A-Za-z.\-]{0,31})-win-x64-(?P<stamp>\d{8}-\d{4})\.exe$"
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
    # Digits only: this sorts a public listing, so a name like 1.2-rc has to rank rather than raise.
    parts = []
    for piece in version.lstrip("vD").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits[:9]) if digits else 0)
    return tuple(parts)


# The installer is what a customer should be handed, so it heads the list; the frozen bidar-app.*
# single file follows, and the older timestamped bidar-desktop-* line sits below both. Within a
# family its own version number decides, then the build time — and at one and the same version an
# installer outranks the zip it was wrapped from, because the payload was built first by definition.
_FAMILY = {"setup": 2, "app": 1, "legacy": 0}
_KIND_WEIGHT = {"setup": 2, "exe": 1, "zip": 0}


def _release_sort_key(item: dict) -> tuple:
    return (
        _FAMILY[item["family"]],
        _version_key(item["version"]),
        item["built_at"],
        _KIND_WEIGHT[item["kind"]],
    )


def _artifacts() -> list[dict]:
    root = releases_dir()
    if not root.is_dir():
        return []
    items = []
    for entry in sorted(root.iterdir()):
        setup_match = _SETUP_ARTIFACT.match(entry.name)
        app_match = None if setup_match else _APP_ARTIFACT.match(entry.name)
        legacy_match = None if (setup_match or app_match) else _ARTIFACT.match(entry.name)
        match = setup_match or app_match or legacy_match
        if not match or not entry.is_file():
            continue
        if setup_match:
            kind, family = "setup", "setup"
        elif app_match:
            kind, family = "exe", "app"
        else:
            kind, family = match.group("ext"), "legacy"
        items.append(
            {
                "version": match.group("version"),
                "filename": entry.name,
                "kind": kind,
                "family": family,
                "stamp": "" if app_match else match.group("stamp"),
                "size_bytes": entry.stat().st_size,
                "built_at": int(entry.stat().st_mtime),
                "sha256": _sha256(entry),
                # The version alone cannot address a download once one build ships in two formats:
                # the payload zip and the installer wrapped around it share a number by design.
                "download_url": f"/api/desktop/download/{match.group('version')}?kind={kind}",
            }
        )
    items.sort(key=_release_sort_key, reverse=True)
    return items


def _resolve(version: str, kind: str = "") -> Path:
    """Never build a path from the URL: pick a name out of the already-validated listing.

    `kind` narrows it to one format, because a payload zip and the installer built from it carry the
    same version number. An unknown kind simply matches nothing and 404s.
    """
    root = releases_dir()
    items = _artifacts()
    if kind:
        items = [i for i in items if i["kind"] == kind]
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
def download(version: str, kind: str = Query(default="", pattern="^(setup|exe|zip)?$")):
    path = _resolve(version, kind)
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
# The customer pastes a single line into cmd; this is what that line fetches. When an installer is
# published it runs that, and the code lands under %ProgramFiles%\\Bidar; otherwise it unpacks the
# payload zip into %LOCALAPPDATA%\\Bidar\\bidar. Either way the database, the channel sessions and the
# per-install secrets stay in %LOCALAPPDATA%\\Bidar, so re-running the line (the update path) can
# never take customer data with it, and neither can an uninstall.
# ASCII only on purpose: it is piped through `iex`, and a mangled byte can break the parse.
_CUSTOMER_SCRIPT = """# Bidar - install / update, Windows 10+. Prefers the published installer, else the payload zip.
# Python and Node travel inside the download, so nothing has to be installed on the machine first.
$ErrorActionPreference = 'Stop'
# The progress bar Invoke-WebRequest draws is slower than the transfer itself, and over a few hundred
# megabytes it is enough to make a customer think the line has hung.
$ProgressPreference = 'SilentlyContinue'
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

# An installer wins when there is one: it owns its own upgrade, stops the running processes by path,
# puts the code under Program Files and leaves the data folder alone. A zip is still taken when that
# is all that is published, which is the internal-test and no-admin-wants-an-installer path.
$row = $rel.releases | Where-Object { $_.kind -eq 'setup' } | Select-Object -First 1
$via = 'setup'
if (-not $row) {
    $row = $rel.releases | Where-Object { $_.kind -eq 'zip' } | Select-Object -First 1
    $via = 'zip'
}
if (-not $row) { throw 'no build is published yet' }
$built = "$($row.filename)"

# Where the launcher ends up depends on which of the two was installed. The setup may also have gone
# per-user ({autopf} with no admin), so all four places are asked.
function Find-BidarLauncher {
    $places = @(
        (Join-Path $env:ProgramFiles 'Bidar\\bidar.cmd'),
        (Join-Path ${env:ProgramFiles(x86)} 'Bidar\\bidar.cmd'),
        (Join-Path $env:LOCALAPPDATA 'Programs\\Bidar\\bidar.cmd'),
        (Join-Path $env:LOCALAPPDATA 'Bidar\\bidar\\bidar.cmd')
    )
    return ($places | Where-Object { Test-Path $_ } | Select-Object -First 1)
}

# Stopping the code that is about to be replaced, by full path, and only the three names the payload
# runs. Get-Process is not used: reading .Path off a process this session cannot query throws, and with
# Stop as the preference one inaccessible system process ends the whole install instead of being
# skipped. Get-CimInstance keeps that failure inside the cmdlet, where SilentlyContinue can eat it.
function Stop-BidarCode([string]$dir) {
    if (-not $dir) { return }
    $prefix = $dir.TrimEnd('\\') + '\\'
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe' OR Name='node.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, 'OrdinalIgnoreCase') } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 1200
}
$launch = Find-BidarLauncher
$have = ''
if (Test-Path $stamp) { $have = ((Get-Content $stamp -Raw) -as [string]).Trim() }
if ($have -eq $built -and $launch) {
    Write-Host "Bidar $built is already installed - starting."
    & $launch
    return
}

# Expand-Archive rejects a file it cannot see as a zip, and Windows judges an installer by its
# extension too, so the download keeps the name of whatever format was chosen.
$ext = 'exe'
if ($via -eq 'zip') { $ext = 'zip' }
$file = Join-Path $env:TEMP "bidar-win-x64-$($row.version).$ext"
$mb = [math]::Round(($row.size_bytes / 1MB), 1)
Write-Host "Downloading Bidar $built ($mb MB)..."
Invoke-WebRequest -Uri "$base$($row.download_url)" -OutFile $file -UseBasicParsing

$want = "$($row.sha256)".ToLower()
if ($want.Length -eq 64) {
    $got = (Get-FileHash -Path $file -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $want) {
        Remove-Item $file -Force -ErrorAction SilentlyContinue
        throw "downloaded file failed its checksum ($got)"
    }
}

if ($via -eq 'setup') {
    # A machine that came from the zip layout runs its code out of $app, which the installer does
    # not own and therefore cannot stop. Left alone, it keeps its channels open beside the new copy.
    Stop-BidarCode $app
    Write-Host "Installing (a UAC prompt is expected) - your data in $root is left untouched."
    $flags = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-')
    $p = Start-Process -FilePath $file -ArgumentList $flags -Wait -PassThru
    $code = $p.ExitCode
    if ($code -eq 1 -or $code -eq 3 -or $code -eq 5 -or $code -eq 6) {
        # All four mean the elevation answer was never given. The installer is built with
        # PrivilegesRequiredOverridesAllowed, but /VERYSILENT suppresses the dialog that offers another
        # way, so the switch is the other way: the same file installs into this user's own Program
        # folder. Refusing the prompt must not be the end of an update.
        Write-Host "Setup did not get administrator rights (code $code) - installing per-user instead."
        $flags += '/CURRENTUSER'
        $p = Start-Process -FilePath $file -ArgumentList $flags -Wait -PassThru
        $code = $p.ExitCode
    }
    if ($null -ne $code -and $code -ne 0) {
        throw "the installer stopped with code $code - $file is left in place if you would rather run it by hand"
    }
    Remove-Item $file -Force -ErrorAction SilentlyContinue
    $launch = Find-BidarLauncher
    if (-not $launch) { throw 'the installer reported success but no bidar.cmd was found' }
} else {
    Write-Host 'Installing...'
    # node is among the names the helper stops because the WhatsApp connector is its own child process
    # and would otherwise hold files open straight through the Remove-Item below.
    Stop-BidarCode $app
    if (Test-Path $app) { Remove-Item -LiteralPath $app -Recurse -Force }
    Expand-Archive -LiteralPath $file -DestinationPath $root -Force
    Remove-Item $file -Force -ErrorAction SilentlyContinue
    $launch = $cmd
}
Set-Content -LiteralPath $stamp -Value $built -Encoding ASCII

if ($via -eq 'zip') {
    # The installer makes its own shortcut, and it is the one Add/Remove Programs knows about.
    try {
        $ws = New-Object -ComObject WScript.Shell
        $lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'Bidar.lnk'))
        $lnk.TargetPath = $cmd
        $lnk.WorkingDirectory = $app
        $lnk.Description = 'Bidar'
        $lnk.Save()
    } catch { }
}

Write-Host "Bidar $built is ready - starting. Look for Bidar in the Start Menu."
& $launch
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


# ------------------------------------------------------------- self-update (frozen exe only)
# The packaged exe updates itself: download the newest release from the update server into the
# data dir, verify its checksum, then a detached helper waits for this process to exit, swaps
# the exe file and relaunches it. Only meaningful when frozen (sys.executable is the exe).
_UPDATE_SERVER_ENV = "BIDAR_UPDATE_SERVER"
_UPDATE_SERVER_DEFAULT = "https://bidar-app.ir"

_UPDATE_LOCK = threading.Lock()
_UPDATE_STATE: dict = {
    "state": "idle",  # idle | checking | downloading | ready | restarting | failed
    "version": "",
    "error": "",
    "received": 0,
    "total": 0,
    "path": "",
}


def _update_server() -> str:
    return (os.environ.get(_UPDATE_SERVER_ENV) or _UPDATE_SERVER_DEFAULT).rstrip("/")


def _exe_version() -> str:
    if getattr(sys, "frozen", False):
        match = _APP_ARTIFACT.match(Path(sys.executable).name)
        if match:
            return match.group("version")
    return ""


def _is_newer(candidate: str, current: str) -> bool:
    if not candidate:
        return False
    if not current:
        return True
    try:
        return _version_key(candidate) > _version_key(current)
    except ValueError:
        return False


def _fetch_latest_release() -> dict:
    response = requests.get(f"{_update_server()}/api/desktop/releases", timeout=15)
    response.raise_for_status()
    data = response.json()
    # Not "the latest release, if it is an exe": the installer is the customer artifact now and it
    # outranks an exe at the same version, so a frozen build that compared itself to "latest" would
    # refuse a perfectly good new exe. Take the newest bidar-app.* build — an exe is the only thing a
    # frozen install can swap in, and the older bidar-desktop-*.exe line carries no connectors, so
    # installing one over a working build would leave the channels dead. Servers that predate the
    # app naming have no such row and fall back to the first exe, as they always did.
    rows = [i for i in (data.get("releases") or []) if i.get("kind") == "exe"]
    for item in rows:
        if str(item.get("filename") or "").startswith("bidar-app."):
            return item
    if rows:
        return rows[0]
    raise HTTPException(status_code=502, detail="no exe release on the update server")


def _download_worker(release: dict) -> None:
    dest_dir = desktop_data_dir() / "downloads"
    dest = dest_dir / release["filename"]
    tmp = dest.with_suffix(dest.suffix + ".part")
    total = int(release.get("size_bytes") or 0)
    hasher = hashlib.sha256()
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        with _UPDATE_LOCK:
            _UPDATE_STATE["total"] = total
        response = requests.get(
            f"{_update_server()}{release['download_url']}", stream=True, timeout=60
        )
        response.raise_for_status()
        with tmp.open("wb") as fh:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                fh.write(chunk)
                hasher.update(chunk)
                with _UPDATE_LOCK:
                    _UPDATE_STATE["received"] += len(chunk)
        want = (release.get("sha256") or "").lower()
        digest = hasher.hexdigest()
        if want and digest != want:
            raise RuntimeError("دانلود ناموفق: checksum فایل درست نیست")
        if total and tmp.stat().st_size != total:
            raise RuntimeError("دانلود ناقص بود")
        tmp.replace(dest)
        with _UPDATE_LOCK:
            _UPDATE_STATE.update(state="ready", path=str(dest), version=release["version"])
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        with _UPDATE_LOCK:
            _UPDATE_STATE.update(state="failed", error=str(exc) or "download failed")


class _InstallBody(BaseModel):
    version: str = ""
    current: str = ""


@router.post("/update/install")
def install_update(body: _InstallBody | None = None) -> dict:
    if not getattr(sys, "frozen", False):
        raise HTTPException(status_code=400, detail="بروزرسانی فقط در نسخه دسکتاپ است")
    from app.services import entitlement_keeper

    held = entitlement_keeper.state()
    if not held.get("updates"):
        raise HTTPException(
            status_code=402,
            detail="دریافت به‌روزرسانی نرم‌افزار فقط در زمان فعال بودن عضویت ماهانه امکان‌پذیر است",
        )
    with _UPDATE_LOCK:
        if _UPDATE_STATE["state"] in ("downloading", "ready", "restarting"):
            return {"ok": True, "state": _UPDATE_STATE["state"], "version": _UPDATE_STATE["version"]}
        _UPDATE_STATE.update(state="checking", error="")
    release = _fetch_latest_release()
    current = (body.current if body else "") or _exe_version()
    target = (body.version if body else "") or release["version"]
    if target != release["version"] and not _is_newer(target, current):
        with _UPDATE_LOCK:
            _UPDATE_STATE.update(state="idle")
        raise HTTPException(status_code=409, detail="نسخه درخواستی روی سرور نیست")
    if not _is_newer(release["version"], current):
        with _UPDATE_LOCK:
            _UPDATE_STATE.update(state="idle", version="")
        return {"ok": True, "state": "idle", "update_available": False}
    with _UPDATE_LOCK:
        _UPDATE_STATE.update(
            state="downloading", version=release["version"], received=0, total=int(release.get("size_bytes") or 0)
        )
    threading.Thread(target=_download_worker, args=(release,), daemon=True).start()
    return {"ok": True, "state": "downloading", "version": release["version"]}


@router.get("/update/status")
def update_status() -> dict:
    with _UPDATE_LOCK:
        state = dict(_UPDATE_STATE)
    total = state.get("total") or 0
    received = state.get("received") or 0
    state.pop("path", None)
    state["progress"] = round(received * 100 / total) if total else None
    return {"ok": True, **state}


def _desktop_only() -> None:
    """The cached entitlement is a property of one customer's laptop, not of the hosted panel."""
    if not get_settings().is_desktop:
        raise HTTPException(status_code=404, detail="در دسترس نیست")


@router.get("/entitlement")
def entitlement_state(db: Session = Depends(get_db)) -> dict:
    """What the last router check said about this number — the banner's only source."""
    _desktop_only()
    from app.services import entitlement_keeper

    return {"ok": True, **entitlement_keeper.state(db)}


@router.post("/entitlement/check")
def entitlement_recheck(db: Session = Depends(get_db)) -> dict:
    """Ask the router again, for the customer who just renewed and will not wait 30 minutes.

    The 10-second floor is for the banner button alone: two tabs, or a customer pressing it while
    the panel loads, would otherwise send one hosted request per click.
    """
    _desktop_only()
    from app.services import entitlement_keeper

    held = entitlement_keeper.state(db)
    if int(held.get("checked_at") or 0) > time.time() - 10:
        return {"ok": True, **held}
    return {"ok": True, **entitlement_keeper.tick(db=db, force=True)}


def _spawn_replacement(new_path: Path) -> None:
    exe = Path(sys.executable)
    script = new_path.parent / "apply-update.ps1"
    script.write_text(
        "$ErrorActionPreference = 'Stop'\n"
        f"$exe = '{exe}'\n"
        f"$new = '{new_path}'\n"
        f"Wait-Process -Id {os.getpid()} -Timeout 90 -ErrorAction SilentlyContinue\n"
        "for ($i = 0; $i -lt 60; $i++) {\n"
        "    try { Copy-Item -LiteralPath $new -Destination $exe -Force; break }\n"
        "    catch { Start-Sleep -Seconds 1 }\n"
        "}\n"
        "Remove-Item -LiteralPath $new -Force -ErrorAction SilentlyContinue\n"
        "Start-Process -FilePath $exe\n",
        encoding="utf-8-sig",
    )
    subprocess.Popen(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        cwd=str(script.parent),
        creationflags=0x00000008 | 0x00000200 if os.name == "nt" else 0,  # DETACHED | NEW_GROUP
        close_fds=True,
    )


@router.post("/update/apply")
def apply_update() -> dict:
    if not getattr(sys, "frozen", False):
        raise HTTPException(status_code=400, detail="بروزرسانی فقط در نسخه دسکتاپ است")
    with _UPDATE_LOCK:
        if _UPDATE_STATE["state"] != "ready":
            raise HTTPException(status_code=409, detail="نسخه دانلودشده‌ای آماده نیست")
        new_path = Path(_UPDATE_STATE["path"])
        _UPDATE_STATE["state"] = "restarting"
    _spawn_replacement(new_path)
    # Graceful stop: uvicorn finishes in-flight requests, the process exits, the helper
    # swaps the exe and relaunches. A hard exit stays as the fallback because the helper
    # waits for the process either way.
    from app.main import app as app_obj  # deferred: app.main imports this module

    server = getattr(app_obj.state, "uvicorn_server", None)
    if server is not None:
        threading.Timer(1.5, setattr, args=(server, "should_exit", True)).start()
    else:
        threading.Timer(1.5, os._exit, args=(0,)).start()
    return {"ok": True, "restarting": True}
