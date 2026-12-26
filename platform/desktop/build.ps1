#!/usr/bin/env pwsh
<#
Builds the Windows desktop artifact from a checkout of this repo. Run it on a Windows box:
PyInstaller cannot cross-compile, so nothing here works from Linux/macOS.

  .\platform\desktop\build.ps1
  .\platform\desktop\build.ps1 -RecreateVenv -SkipWeb
  .\platform\desktop\build.ps1 -OutDir D:\out

Output: <OutDir>\bidar-app.<Version>.exe (default bidar-app.D<commit-count>.exe) plus its SHA-256 sidecar.
One file the user double-clicks - no zip, no unpack step. Data goes to %LOCALAPPDATA%\Bidar, never next to the
exe, so replacing the file is an update. See platform/desktop/README.md.
#>

[CmdletBinding()]
param(
    [string]$OutDir = "",
    [string]$Version = "",    # default: D<git commit count>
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

if (-not $PSBoundParameters.ContainsKey('PythonExe') -and (Get-Command py.exe -ErrorAction SilentlyContinue)) {
    $detectedPython = & py.exe -3 -c "import sys; print(sys.executable)" 2>&1
    if ($LASTEXITCODE -eq 0) { $PythonExe = ($detectedPython | Out-String).Trim() }
}
try {
    $pythonCheck = & $PythonExe -c "import sys,struct; raise SystemExit(0 if sys.version_info[:2] >= (3, 11) and struct.calcsize('P') == 8 else 'Python 3.11+ 64-bit required')" 2>&1
    $pythonCode = $LASTEXITCODE
} catch {
    Fail "Cannot run '$PythonExe'. Install Python 3.11+ 64-bit or pass -PythonExe with its full path. $($_.Exception.Message)"
}
if ($pythonCode -ne 0) { Fail "Python 3.11+ 64-bit required. Pass -PythonExe with its full path. $pythonCheck" }
Step "Using Python: $PythonExe"

$VersionFile = Join-Path $WebDir "VERSION"
if (-not $Version) {
    # Default: commit-count version like D271 - monotonic, no manual bumping needed.
    $commitCount = (& git rev-list --count HEAD 2>$null | Out-String).Trim()
    if ($commitCount -match '^[0-9]+$') { $Version = "D$commitCount" }
    elseif (Test-Path $VersionFile) { $Version = "v" + (Get-Content $VersionFile -Raw).Trim() }
}
if ($Version -notmatch '^[vD][0-9]+(\.[0-9]+)*$') { Fail "-Version must look like D271, v1 or v1.2 (got '$Version')" }
$Stamp = Get-Date -Format 'yyyyMMdd-HHmm'
Step "Version $Version (stamp $Stamp)"

# D<n> is only a commit count: two different checkouts can print the same number, and a
# shallow clone prints its depth. Print the SHA and shout when this checkout is stale.
$Head = (& git rev-parse --short HEAD 2>$null | Out-String).Trim()
$Shallow = ((& git rev-parse --is-shallow-repository 2>$null | Out-String).Trim()) -eq 'true'
$Behind = 0
if ($Head) {
    Step "commit $Head"
    $behindText = (& git rev-list --count 'HEAD..origin/master' 2>$null | Out-String).Trim()
    if ($behindText -match '^[0-9]+$') { $Behind = [int]$behindText }
    if ($Shallow) { Write-Host "!!  shallow clone - 'git rev-list --count' under-reports the history" -ForegroundColor Yellow }
    if ($Behind -gt 0) { Write-Host "!!  $Behind commits behind origin/master: git fetch && git pull before building anything you will publish" -ForegroundColor Yellow }
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Fail "node is not on PATH (install Node 20+ LTS)" }
$nodeMajor = [int]((node -v).TrimStart('v').Split('.')[0])
if ($nodeMajor -lt 20) { Fail "node 20+ required for next build (found $(node -v))" }

foreach ($probe in @(
    (Join-Path $ApiDir "requirements.txt"),
    (Join-Path $WebDir "package.json"),
    (Join-Path $DesktopDir "bidar.spec"),
    (Join-Path $DesktopDir "bidar.ico")
)) {
    if (-not (Test-Path $probe)) { Fail "missing $probe - is this a full checkout?" }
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
    # The UI reads these at build time: footer version display + updater comparison.
    $env:NEXT_PUBLIC_APP_VERSION = $Version.TrimStart('v')
    $env:NEXT_PUBLIC_BUILD_STAMP = $Stamp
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

# onefile: PyInstaller writes dist\bidar-app.exe and no _internal folder. The UI export is inside
# the exe, so the only cheap proof it got bundled is size - a runtime-only exe is far smaller than
# one carrying 11 MB of HTML/JS plus the Postgres/Redis-free app.
$ExeOut = Join-Path $PyiDist "bidar-app.exe"
if (-not (Test-Path $ExeOut)) { Fail "PyInstaller finished without $PyiDist\bidar-app.exe" }
$ExeMB = [math]::Round((Get-Item $ExeOut).Length / 1MB, 1)
if ($ExeMB -lt 40) { Fail "bidar-app.exe is only $ExeMB MB - the UI export or the runtime is missing from it" }

# ---------------------------------------------------------------- package
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$exeName = "bidar-app.$Version.exe"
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
if ($Head) { Write-Host "commit  : $Head" -ForegroundColor Green }
Write-Host ""
Write-Host "Double-click the exe: it starts a local server and opens http://127.0.0.1:8765/."
Write-Host "Data: %LOCALAPPDATA%\Bidar (never next to the exe). Logs: %LOCALAPPDATA%\Bidar\logs."
Write-Host "In it: the API and the exported UI on SQLite, started on its own. Not in it: the worker or"
Write-Host "the WhatsApp/Bale/Divar connector processes - build-payload.sh is the build that carries those"
Write-Host "(node.exe and the bundled connector), and install.ps1 installs that zip."
Write-Host "No licence activation by design - the phone number is checked against the server."
Write-Host "Publish: copy the .exe AND its .sha256 into BIDAR_RELEASES_DIR on the server."
