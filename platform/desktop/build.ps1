#!/usr/bin/env pwsh
<#
Builds the Windows desktop artifact from a checkout of this repo. Run it on a Windows box:
PyInstaller cannot cross-compile, so nothing here works from Linux/macOS.

  .\platform\desktop\build.ps1
  .\platform\desktop\build.ps1 -RecreateVenv -SkipWeb
  .\platform\desktop\build.ps1 -OutDir D:\out

Output: <OutDir>\bidar-desktop-<version>-win-x64-<stamp>.exe plus its SHA-256 sidecar. One file the
user double-clicks — no zip, no unpack step. Data goes to %LOCALAPPDATA%\Bidar, never next to the
exe, so replacing the file is an update. See platform/desktop/README.md.
#>

[CmdletBinding()]
param(
    [string]$OutDir = "",
    [string]$PythonExe = "python",
    [switch]$RecreateVenv,   # throw away and rebuild the venv (do this when requirements change)
    [switch]$SkipWeb,        # reuse the existing platform\web\out (after a failed Python step)
    [switch]$Clean           # remove build caches first
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$DesktopDir = $PSScriptRoot
$PlatformDir = Split-Path -Parent $DesktopDir
$RepoRoot = Split-Path -Parent $PlatformDir
$ApiDir = Join-Path $PlatformDir "api"
$WebDir = Join-Path $PlatformDir "web"
$WebOut = Join-Path $WebDir "out"
$BuildDir = Join-Path $RepoRoot ".build\desktop"
$VenvDir = Join-Path $BuildDir "venv"
if (-not $OutDir) { $OutDir = Join-Path $RepoRoot "dist\desktop" }
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"

function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "!!  $msg" -ForegroundColor Red; exit 1 }

function Run($exe, $arguments, $where) {
    Push-Location $where
    try {
        & $exe @arguments
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($code -ne 0) { Fail "$exe $($arguments -join ' ') exited with $code" }
}

# ---------------------------------------------------------------- preflight
Step "Checking the toolchain"

& $PythonExe -c "import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 11) else 'python 3.11+ required')" 2>$null
if ($LASTEXITCODE -ne 0) { Fail "python not found or too old (need 3.11+ 64-bit, found via -PythonExe)" }
$bitness = (& $PythonExe -c "import struct;print(struct.calcsize('P')*8)")
if ($bitness -ne 64) { Fail "the venv must be 64-bit so the exe is 64-bit (got $bitness-bit)" }

if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Fail "node is not on PATH (install Node 20+ LTS)" }
$nodeMajor = [int]((node -v).TrimStart('v').Split('.')[0])
if ($nodeMajor -lt 20) { Fail "node 20+ required for next build (found $(node -v))" }

foreach ($probe in @(
    (Join-Path $ApiDir "requirements.txt"),
    (Join-Path $WebDir "package.json"),
    (Join-Path $DesktopDir "bidar.spec")
)) {
    if (-not (Test-Path $probe)) { Fail "missing $probe — is this a full checkout?" }
}

if ($Clean) {
    Step "Removing $BuildDir and $WebOut"
    Remove-Item -Recurse -Force $BuildDir -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force $WebOut -ErrorAction SilentlyContinue
}

# ---------------------------------------------------------------- python env
if ($RecreateVenv -and (Test-Path $VenvDir)) { Remove-Item -Recurse -Force $VenvDir }
if (-not (Test-Path $VenvPy)) {
    Step "Creating venv at $VenvDir"
    New-Item -ItemType Directory -Force -Path $BuildDir | Out-Null
    Run $PythonExe @("-m", "venv", $VenvDir) $RepoRoot
}

Step "Installing Python dependencies into the venv"
Run $VenvPy @("-m", "pip", "install", "--upgrade", "pip", "wheel") $RepoRoot
Run $VenvPy @("-m", "pip", "install", "-r", (Join-Path $ApiDir "requirements.txt"), "pyinstaller") $RepoRoot

# ---------------------------------------------------------------- web export
if ($SkipWeb) {
    Step "Skipping the web build (-SkipWeb)"
    if (-not (Test-Path (Join-Path $WebOut "index.html"))) { Fail "no export at $WebOut; drop -SkipWeb" }
} else {
    Step "Building the static UI export"
    if (-not (Test-Path (Join-Path $WebDir "node_modules"))) {
        Run "npm.cmd" @("ci") $WebDir
    }
    Run "npm.cmd" @("run", "build:desktop") $WebDir
    if (-not (Test-Path (Join-Path $WebOut "index.html"))) { Fail "npm run build:desktop produced no out\index.html" }
}

# ---------------------------------------------------------------- freeze
Step "Freezing the API with PyInstaller (this is the slow part)"
$PyiDist = Join-Path $BuildDir "pyi-dist"
$PyiWork = Join-Path $BuildDir "pyi-work"
Run $VenvPy @("-m", "PyInstaller", "--noconfirm", "--clean",
             "--distpath", $PyiDist, "--workpath", $PyiWork,
             (Join-Path $DesktopDir "bidar.spec")) $DesktopDir

# onefile: PyInstaller writes dist\bidar.exe and no _internal folder. The UI export is inside the
# exe, so the only cheap proof it got bundled is size — a runtime-only exe is far smaller than one
# carrying 11 MB of HTML/JS plus the Postgres/Redis-free app.
$ExeOut = Join-Path $PyiDist "bidar.exe"
if (-not (Test-Path $ExeOut)) { Fail "PyInstaller finished without $PyiDist\bidar.exe" }
$ExeMB = [math]::Round((Get-Item $ExeOut).Length / 1MB, 1)
if ($ExeMB -lt 40) { Fail "bidar.exe is only $ExeMB MB — the UI export or the runtime is missing from it" }

# ---------------------------------------------------------------- package
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$version = "0.0.0"
foreach ($pf in @((Join-Path $RepoRoot "package.json"), (Join-Path $RepoRoot "platform\web\package.json"))) {
    try {
        $pkg = Get-Content $pf -Raw | ConvertFrom-Json
        if ($pkg.version) { $version = $pkg.version; break }
    } catch { }
}
$stamp = Get-Date -Format "yyyyMMdd-HHmm"
$exeName = "bidar-desktop-$version-win-x64-$stamp.exe"
$exePath = Join-Path $OutDir $exeName
if (Test-Path $exePath) { Remove-Item -Force $exePath }

Step "Publishing -> $exeName"
Copy-Item -Path $ExeOut -Destination $exePath
$hash = (Get-FileHash -Algorithm SHA256 -Path $exePath).Hash
Set-Content -Path "$exePath.sha256" -Value "$hash  $exeName" -Encoding ascii

Write-Host ""
Write-Host "built   : $exePath" -ForegroundColor Green
Write-Host "size    : $([math]::Round((Get-Item $exePath).Length / 1MB, 1)) MB" -ForegroundColor Green
Write-Host "sha256  : $hash" -ForegroundColor Green
Write-Host ""
Write-Host "Double-click the exe: it starts a local server and opens http://127.0.0.1:8765/."
Write-Host "Data: %LOCALAPPDATA%\Bidar (never next to the exe)."
Write-Host "Not in this build: WhatsApp/Bale/Divar connectors, code signing, licence activation, updater."
Write-Host "Publish: copy the .exe AND its .sha256 into BIDAR_RELEASES_DIR on the server."
