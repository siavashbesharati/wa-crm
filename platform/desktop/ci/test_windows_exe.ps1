#!/usr/bin/env pwsh
<#
Runs the real packaged Windows executable and verifies:
  - artifact existence, size, sidecar SHA-256
  - bundled frontend HTML/assets and version marker
  - startup, local HTTP health endpoint, local SQLite data directory and session log
  - no hosted-only UI/API routes are reachable
#>

[CmdletBinding()]
param(
    [string]$MetadataPath = "artifacts\metadata.json",
    [string]$PythonExe = "",
    [int]$StartupTimeoutSec = 180
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Fail {
    param([string]$Message)
    throw "FAIL: $Message"
}

function Pass {
    param([string]$Message)
    Write-Host "PASS $Message"
}

function Write-JsonFile {
    param([string]$Path, [object]$Value)
    $full = if ([System.IO.Path]::IsPathRooted($Path)) { $Path } else { Join-Path (Get-Location).Path $Path }
    $parent = Split-Path -Parent $full
    if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    $json = $Value | ConvertTo-Json -Depth 6
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($full, $json + "`n", $utf8)
}

function Get-FreePort {
    $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    try {
        return [int]$listener.LocalEndpoint.Port
    } finally {
        $listener.Stop()
    }
}

function Get-HttpStatus {
    param([string]$Url, [string]$Method = "GET", [string]$Body = $null)
    try {
        $params = @{
            Uri = $Url
            Method = $Method
            UseBasicParsing = $true
            TimeoutSec = 30
        }
        if ($null -ne $Body) {
            $params.ContentType = "application/json"
            $params.Body = $Body
        }
        $resp = Invoke-WebRequest @params
        return [int]$resp.StatusCode
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) {
            return [int]$_.Exception.Response.StatusCode
        }
        throw
    }
}

function Get-HttpText {
    param([string]$Url)
    $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 30
    if ($resp.StatusCode -ne 200) { Fail "GET $Url returned HTTP $($resp.StatusCode)" }
    return [string]$resp.Content
}

function Show-SessionLog {
    param([string]$DataDir)
    $logDir = Join-Path $DataDir "logs"
    if (-not (Test-Path -LiteralPath $logDir)) { return }
    $log = Get-ChildItem -LiteralPath $logDir -Filter "session-api-*.log" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($log) {
        Write-Host "---- tail $($log.FullName) ----"
        Get-Content -LiteralPath $log.FullName -Tail 80 | ForEach-Object { Write-Host "[session] $_" }
        Write-Host "---- end session log ----"
    }
}

function Start-BidarProcess {
    param([string]$ExePath, [int]$Port, [string]$DataDir, [string]$LocalAppData)
    $env:BIDAR_NO_BROWSER = "1"
    $env:BIDAR_PORT = [string]$Port
    if ($DataDir) {
        $env:BIDAR_DATA_DIR = $DataDir
    } else {
        Remove-Item Env:BIDAR_DATA_DIR -ErrorAction SilentlyContinue
    }
    if ($LocalAppData) { $env:LOCALAPPDATA = $LocalAppData }
    if (Test-Path Env:EDITION) { Remove-Item Env:EDITION }
    $proc = Start-Process -FilePath $ExePath -PassThru -WindowStyle Hidden
    return $proc
}

function Stop-BidarProcess {
    param([System.Diagnostics.Process]$Process)
    if ($null -eq $Process) { return }
    try {
        if (-not $Process.HasExited) {
            & taskkill.exe /PID $Process.Id /T /F 2>&1 | Out-Null
            [void]$Process.WaitForExit(15000)
        }
    } catch { }
}

function Wait-BidarHealth {
    param([int]$Port, [System.Diagnostics.Process]$Process, [string]$DataDir, [int]$TimeoutSec)
    $url = "http://127.0.0.1:$Port/api/health"
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $Process.Refresh()
        if ($Process.HasExited) {
            Show-SessionLog -DataDir $DataDir
            Fail "Bidar executable exited before becoming healthy (exit $($Process.ExitCode))"
        }
        try {
            $resp = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
            if ([int]$resp.StatusCode -eq 200) {
                $health = [string]$resp.Content | ConvertFrom-Json
                if ($health.ok -eq $true -and $health.edition -eq "desktop") {
                    return $health
                }
            }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    Show-SessionLog -DataDir $DataDir
    Fail "Timed out waiting for $url"
}

function Test-Sqlite {
    param([string]$DbPath, [string]$Python)
    if (-not (Test-Path -LiteralPath $DbPath)) { Fail "SQLite database missing: $DbPath" }
    if ((Get-Item -LiteralPath $DbPath).Length -le 0) { Fail "SQLite database is empty: $DbPath" }
    $scriptPath = Join-Path $env:TEMP ("bidar-sqlite-check-" + [guid]::NewGuid().ToString("N") + ".py")
    $code = @'
import sqlite3, sys
from pathlib import Path
path = Path(sys.argv[1]).resolve()
conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
try:
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    tables = conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    print("integrity=%s tables=%s" % (integrity, tables))
    if integrity != "ok" or tables < 10:
        raise SystemExit(1)
finally:
    conn.close()
'@
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($scriptPath, $code, $utf8)
    try {
        $out = & $Python -I $scriptPath $DbPath 2>&1
        if ($LASTEXITCODE -ne 0) { Fail "SQLite check failed for $DbPath: $($out -join ' ')" }
        Pass "SQLite integrity for $(Split-Path -Leaf (Split-Path -Parent $DbPath)): $(($out | Out-String).Trim())"
    } finally {
        Remove-Item -LiteralPath $scriptPath -Force -ErrorAction SilentlyContinue
    }
}

function Check-Frontend {
    param([int]$Port, [string]$Version)
    $base = "http://127.0.0.1:$Port"
    $html = Get-HttpText -Url "$base/"
    if ($html -notmatch '/_next/static/') { Fail "Bundled desktop UI did not reference /_next/static assets" }
    $assetMatches = [regex]::Matches($html, '/_next/static/[^"''<> ]+\.(?:js|css)')
    $assets = @($assetMatches | ForEach-Object { $_.Value } | Sort-Object -Unique)
    if ($assets.Count -eq 0) { Fail "Bundled desktop UI referenced no static JS/CSS assets" }
    $checked = 0
    $versionFound = $false
    $versionLiteral = [regex]::Escape($Version)
    foreach ($asset in ($assets | Select-Object -First 30)) {
        $resp = Invoke-WebRequest -Uri "$base$asset" -UseBasicParsing -TimeoutSec 30
        if ([int]$resp.StatusCode -ne 200) { Fail "Bundled asset $asset returned HTTP $($resp.StatusCode)" }
        $body = [string]$resp.Content
        if ($body.Length -le 0) { Fail "Bundled asset $asset was empty" }
        $checked++
        if ($body -match ('"' + $versionLiteral + '"') -or $body -match ("'" + $versionLiteral + "'")) {
            $versionFound = $true
        }
    }
    if (-not $versionFound) {
        if ($html -match [regex]::Escape($Version)) {
            $versionFound = $true
        }
    }
    if (-not $versionFound) { Fail "Bundled assets did not contain expected version $Version" }
    Pass "bundled frontend assets: $checked static files served HTTP 200 and contain $Version"
}

$metadata = Get-Content -LiteralPath $MetadataPath -Raw | ConvertFrom-Json
$version = [string]$metadata.version
$commitSha = [string]$metadata.commit_sha
$expectedSha = ([string]$metadata.sha256).ToLowerInvariant()
$expectedSize = [int64]$metadata.size_bytes
if ($version -notmatch '^D[0-9]+$') { Fail "Invalid metadata version: $version" }
if ($commitSha -notmatch '^[0-9a-f]{40}$') { Fail "Invalid metadata commit: $commitSha" }
if ($expectedSha -notmatch '^[0-9a-f]{64}$') { Fail "Invalid metadata sha256: $expectedSha" }

$exeName = "bidar-app.$version.exe"
$sourceExe = Join-Path "dist\desktop" $exeName
$sourceSidecar = "$sourceExe.sha256"
if (-not (Test-Path -LiteralPath $sourceExe)) { Fail "Executable missing: $sourceExe" }
if (-not (Test-Path -LiteralPath $sourceSidecar)) { Fail "Checksum sidecar missing: $sourceSidecar" }
$sourceSize = [int64](Get-Item -LiteralPath $sourceExe).Length
if ($sourceSize -lt 40MB) { Fail "Executable is only $sourceSize bytes (< 40 MB)" }
if ($sourceSize -ne $expectedSize) { Fail "Executable size $sourceSize != metadata $expectedSize" }
$actualSha = (Get-FileHash -LiteralPath $sourceExe -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actualSha -ne $expectedSha) { Fail "Executable SHA-256 $actualSha != metadata $expectedSha" }
$sidecarParts = ((Get-Content -LiteralPath $sourceSidecar -Raw).Trim()) -split '\s+'
if ($sidecarParts.Count -lt 2 -or $sidecarParts[0].ToLowerInvariant() -ne $expectedSha -or $sidecarParts[1] -ne $exeName) {
    Fail "Checksum sidecar does not match $exeName / $expectedSha"
}
Pass "artifact exists, size=$sourceSize bytes, sha256=$expectedSha, sidecar verified"

if (-not $PythonExe) {
    if ($env:BIDAR_PYTHON_EXE) { $PythonExe = $env:BIDAR_PYTHON_EXE } else { $PythonExe = "python" }
}
& $PythonExe -c "import sqlite3,sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "Python 3.11+ is required for test verification" }

$testRoot = Join-Path $env:TEMP ("bidar-ci-test-" + [guid]::NewGuid().ToString("N"))
$installDir = Join-Path $testRoot "install"
$fakeLocalAppData = Join-Path $testRoot "localappdata"
$overrideDataDir = Join-Path $testRoot "override-data"
New-Item -ItemType Directory -Force -Path $installDir, $fakeLocalAppData | Out-Null
$testExe = Join-Path $installDir $exeName
Copy-Item -LiteralPath $sourceExe -Destination $testExe
Copy-Item -LiteralPath $sourceSidecar -Destination "$testExe.sha256"

$proc = $null
$passes = New-Object System.Collections.ArrayList
try {
    # ---------------------------------------------------------------- default data directory
    $port = Get-FreePort
    $proc = Start-BidarProcess -ExePath $testExe -Port $port -DataDir "" -LocalAppData $fakeLocalAppData
    $health = Wait-BidarHealth -Port $port -Process $proc -DataDir (Join-Path $fakeLocalAppData "Bidar") -TimeoutSec $StartupTimeoutSec
    if ($health.read_only -eq $true) { Fail "Desktop health reported read_only=true" }
    Pass "desktop executable started; GET /api/health ok edition=$($health.edition)"
    [void]$passes.Add("health")

    Check-Frontend -Port $port -Version $version
    [void]$passes.Add("frontend")

    foreach ($route in @("/super", "/super/login", "/admin", "/admin/login", "/blog", "/feed.xml", "/robots.txt", "/sitemap.xml")) {
        $status = Get-HttpStatus -Url "http://127.0.0.1:$port$route"
        if ($status -ne 404) { Fail "Hosted-only route $route returned HTTP $status, expected 404" }
    }
    Pass "hosted-only UI routes return 404 (/super, /admin, /blog, feed.xml, robots.txt, sitemap.xml)"

    $apiChecks = @(
        @{ Path = "/api/admin/me"; Method = "GET"; Body = $null; Accept = @(404) },
        @{ Path = "/api/router/otp/request"; Method = "POST"; Body = '{"phone":"09121110000"}'; Accept = @(404, 405) },
        @{ Path = "/api/auth/demo/login"; Method = "POST"; Body = "{}"; Accept = @(404) },
        @{ Path = "/api/auth/local/session"; Method = "POST"; Body = "{}"; Accept = @(404, 405) }
    )
    foreach ($check in $apiChecks) {
        $status = Get-HttpStatus -Url ("http://127.0.0.1:$port" + $check.Path) -Method $check.Method -Body $check.Body
        if ($check.Accept -notcontains $status) {
            Fail "Hosted-only API $($check.Path) returned HTTP $status, expected $($check.Accept -join '/')"
        }
    }
    Pass "hosted-only API routes are absent (/api/admin, router, demo login, local session)"
    [void]$passes.Add("hidden-routes")

    Stop-BidarProcess -Process $proc
    $proc = $null
    Start-Sleep -Milliseconds 500

    $defaultDataDir = Join-Path $fakeLocalAppData "Bidar"
    $defaultDb = Join-Path $defaultDataDir "bidar.db"
    Test-Sqlite -DbPath $defaultDb -Python $PythonExe
    $logFiles = @(Get-ChildItem -LiteralPath (Join-Path $defaultDataDir "logs") -Filter "session-api-*.log" -ErrorAction SilentlyContinue)
    if ($logFiles.Count -lt 1) { Fail "No session log created under $defaultDataDir\logs" }
    Pass "default LOCALAPPDATA data directory: SQLite DB and session log created"
    $installFiles = @(Get-ChildItem -LiteralPath $installDir -Force)
    if ($installFiles.Count -ne 2) {
        Fail "Install directory was modified at runtime (expected 2 files, found $($installFiles.Count))"
    }
    Pass "install directory remains read-only in practice (no data/logs written beside the exe)"
    [void]$passes.Add("default-data-dir")

    # ---------------------------------------------------------------- BIDAR_DATA_DIR override
    $port2 = Get-FreePort
    $proc = Start-BidarProcess -ExePath $testExe -Port $port2 -DataDir $overrideDataDir -LocalAppData $fakeLocalAppData
    $health2 = Wait-BidarHealth -Port $port2 -Process $proc -DataDir $overrideDataDir -TimeoutSec $StartupTimeoutSec
    if ($health2.ok -ne $true -or $health2.edition -ne "desktop") { Fail "Second run health response invalid" }
    Pass "desktop executable started with BIDAR_DATA_DIR override; GET /api/health ok"
    Stop-BidarProcess -Process $proc
    $proc = $null
    Start-Sleep -Milliseconds 500
    $overrideDb = Join-Path $overrideDataDir "bidar.db"
    Test-Sqlite -DbPath $overrideDb -Python $PythonExe
    $overrideLogs = @(Get-ChildItem -LiteralPath (Join-Path $overrideDataDir "logs") -Filter "session-api-*.log" -ErrorAction SilentlyContinue)
    if ($overrideLogs.Count -lt 1) { Fail "No session log created under $overrideDataDir\logs" }
    Pass "BIDAR_DATA_DIR override isolated SQLite DB and logs"
    $installFiles2 = @(Get-ChildItem -LiteralPath $installDir -Force)
    if ($installFiles2.Count -ne 2) { Fail "Install directory changed after override run" }
    [void]$passes.Add("override-data-dir")

    Write-JsonFile -Path "ci-artifacts\windows-test.json" -Value ([ordered]@{
        ok          = $true
        version     = $version
        commit_sha  = $commitSha
        sha256      = $expectedSha
        size_bytes  = $sourceSize
        checks      = @($passes)
        finished_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    })
    Write-Host "PASS windows tests complete for $version ($commitSha)"
} finally {
    if ($null -ne $proc) { Stop-BidarProcess -Process $proc }
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
