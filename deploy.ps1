#!/usr/bin/env pwsh
<#
Bidar - one entry point for the whole publish/deploy loop. Run it from the repo root:

    .\deploy.ps1            deploy  pull on the VPS + rebuild web/api, output shown here
    .\deploy.ps1 -b         build   build the Windows desktop exe locally
    .\deploy.ps1 pushexe    ship    upload the newest exe to the server (no rebuild)
    .\deploy.ps1 -f         full    build + push branch + ship exe + deploy

Aliases: -b means build, -f means full. Anything else stops with the list.

Options:
    -Server        ssh host (default exsora)
    -ServerRepo    checkout on the server (default /var/www/bidar; /var/www/wa-crm is a symlink to it)
    -Branch        branch to deploy (default: the current local branch)
    -SkipWeb       reuse platform\web\out instead of rebuilding the UI   (build/full)
    -RecreateVenv  throw away and rebuild the desktop build venv         (build/full)

The real work lives in platform\desktop (build.ps1, publish.ps1, ingest-release.sh,
deploy-server.sh); this script only picks the right one, streams its output and reports the result.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Action = "",

    [Alias('b')][switch]$Build,
    [Alias('f')][switch]$Full,

    [string]$Branch = "",
    [string]$Server = "exsora",
    [string]$ServerRepo = "/var/www/bidar",
    [switch]$SkipWeb,
    [switch]$RecreateVenv
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot    = $PSScriptRoot
$DesktopDir  = Join-Path $RepoRoot "platform\desktop"
$LocalExeDir = Join-Path $RepoRoot "dist\desktop"
# The link to this server resets during long transfers, so every ssh call probes an idle
# connection every 20s instead of assuming it is dead.
$SshOpts = @('-o', 'ServerAliveInterval=20', '-o', 'ServerAliveCountMax=8', '-o', 'TCPKeepAlive=yes')

function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "OK  $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "!!  $msg" -ForegroundColor Yellow }
function Die($msg)  { Write-Host "!!  $msg" -ForegroundColor Red; exit 1 }

function Assert-Tools([string[]]$tools) {
    foreach ($tool in $tools) {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Die "$tool is not on PATH" }
    }
}

function Get-Branch {
    if ($Branch) { return $Branch }
    $b = (& git -C $RepoRoot rev-parse --abbrev-ref HEAD | Out-String).Trim()
    if ($b -eq 'HEAD' -or $b -notmatch '^[A-Za-z0-9][A-Za-z0-9/._-]*$') {
        Die "Cannot work out the branch - pass -Branch"
    }
    return $b
}

function Assert-Target {
    if ($Server -notmatch '^[A-Za-z0-9@._-]+$' -or $Server.StartsWith('-')) { Die "Invalid SSH host '$Server'" }
    if ($ServerRepo -notmatch '^/[A-Za-z0-9/._-]+$') { Die "Invalid server repository path '$ServerRepo'" }
}

function Invoke-Remote([string]$command, [string]$what) {
    & ssh @($SshOpts + @($Server, $command))
    if ($LASTEXITCODE -ne 0) { Die "$what failed on the server (exit $LASTEXITCODE)" }
}

# The newest exe in dist\desktop, checked against its own SHA-256 sidecar before it leaves the machine.
function Get-LatestExe {
    if (-not (Test-Path $LocalExeDir)) { Die "No $LocalExeDir - run '.\deploy.ps1 -b' first" }
    $exe = Get-ChildItem $LocalExeDir -Filter '*.exe' -File |
        Where-Object { $_.Name -match '^bidar-app\.[vD][0-9]+(\.[0-9]+)*\.exe$' -or $_.Name -match '^bidar-desktop-.*\.exe$' } |
        Sort-Object LastWriteTime, Name | Select-Object -Last 1
    if (-not $exe) { Die "No desktop executable in $LocalExeDir - run '.\deploy.ps1 -b' first" }
    $sidecar = "$($exe.FullName).sha256"
    if (-not (Test-Path -LiteralPath $sidecar)) { Die "Missing checksum next to $($exe.Name)" }
    $expected = (Get-Content -LiteralPath $sidecar -Raw).Trim().Split()[0]
    if ((Get-FileHash -LiteralPath $exe.FullName -Algorithm SHA256).Hash -ne $expected) {
        Die "Checksum mismatch for $($exe.Name) - rebuild it"
    }
    return $exe
}

function Test-Health {
    Step "Checking https://bidar-app.ir/api/health"
    # A recreated api container needs a few seconds before it answers, and nginx returns 502 for
    # exactly that window - one probe reports a failure that is not real, so retry before believing it.
    for ($attempt = 1; $attempt -le 10; $attempt++) {
        try {
            $res = Invoke-WebRequest -Uri "https://bidar-app.ir/api/health" -UseBasicParsing -TimeoutSec 20
            Ok "Deployment complete"
            try { $res.Content | ConvertFrom-Json | Format-List } catch { Write-Host $res.Content }
            return
        } catch {
            if ($attempt -eq 10) {
                Warn "health check still failing after $attempt tries: $($_.Exception.Message)"
                Warn "inspect: ssh $Server 'cd $ServerRepo && docker compose ps'"
                return
            }
            Write-Host "    not answering yet (attempt $attempt) - waiting 5s" -ForegroundColor DarkGray
            Start-Sleep -Seconds 5
        }
    }
}

function Do-Build {
    Assert-Tools @('git')
    Step "Building the desktop executable locally"
    $buildArgs = @{ OutDir = $LocalExeDir }
    if ($SkipWeb) { $buildArgs.SkipWeb = $true }
    if ($RecreateVenv) { $buildArgs.RecreateVenv = $true }
    & (Join-Path $DesktopDir 'build.ps1') @buildArgs
    if ($LASTEXITCODE -ne 0) { Die "Build failed" }
    Ok "Built into $LocalExeDir"
}

# Hand the exe to the server. platform\desktop\releases is bind-mounted read-only into the API, so
# nothing needs rebuilding - /api/desktop/download/latest picks the newest file on its own.
function Do-PushExe {
    Assert-Tools @('ssh', 'scp')
    Assert-Target
    $exe = Get-LatestExe
    $releases = "$ServerRepo/platform/desktop/releases"
    Step "Uploading $($exe.Name) to ${Server}:$releases"
    Invoke-Remote "mkdir -p '$releases'" "mkdir"
    $sent = $false
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        & scp @($SshOpts + @($exe.FullName, "$($exe.FullName).sha256", "${Server}:$releases/"))
        if ($LASTEXITCODE -eq 0) { $sent = $true; break }
        Warn "upload dropped (attempt $attempt) - restarting the transfer"
        Start-Sleep -Seconds 5
    }
    if (-not $sent) { Die "scp failed" }
    Step "Verifying the published builds on the server"
    Invoke-Remote "bash '$ServerRepo/platform/desktop/fetch-release.sh'" "release verification"
    Ok "Shipped $($exe.Name) - download: https://bidar-app.ir/api/desktop/download/latest"
}

function Do-Deploy {
    Assert-Tools @('ssh')
    Assert-Target
    $branch = Get-Branch
    # This mode ships whatever is already on the server's branch - it never commits or pushes, so a
    # dirty tree here silently deploys the previous revision.
    $dirty = @(git -C $RepoRoot status --porcelain)
    if ($dirty.Count) {
        Warn "$($dirty.Count) uncommitted change(s) will NOT be deployed - 'deploy' ships only what is pushed"
        Warn "use '.\deploy.ps1 -f' to build, push and deploy everything"
    }
    Step "Deploying on $Server ($ServerRepo, branch $branch)"
    $command = "cd '$ServerRepo' && git pull --ff-only origin '$branch' && bash '$ServerRepo/platform/desktop/deploy-server.sh'"
    Write-Host "    ssh $Server `"$command`"" -ForegroundColor DarkGray
    Invoke-Remote $command "deploy"
    Ok "Server rebuilt and containers recreated"
    Test-Health
}

function Do-Full {
    Assert-Tools @('git', 'ssh', 'scp')
    Step "Full flow: build + push branch + ship exe + deploy"
    $publishArgs = @{ Server = $Server; ServerRepo = $ServerRepo }
    if ($Branch) { $publishArgs.Branch = $Branch }
    if ($SkipWeb) { $publishArgs.SkipWeb = $true }
    try {
        & (Join-Path $DesktopDir 'publish.ps1') @publishArgs
        if ($LASTEXITCODE -ne 0) { Die "publish.ps1 failed" }
    } catch {
        if ("$($_.Exception.Message)" -match 'Commit your source changes') {
            Die "Uncommitted changes - git add/commit/push first, then run '.\deploy.ps1 -f' again"
        }
        Die "$($_.Exception.Message)"
    }
    Test-Health
}

Push-Location $RepoRoot
try {
    $mode = $Action.Trim().ToLower()
    if ($Full) { $mode = 'full' }
    elseif ($Build) { $mode = 'build' }
    if (-not $mode) { $mode = 'deploy' }

    switch ($mode) {
        'build'   { Do-Build }
        'pushexe' { Do-PushExe }
        'deploy'  { Do-Deploy }
        'full'    { Do-Full }
        default {
            Die "Unknown action '$Action'. Use: build | pushexe | deploy | full (or -b / -f)"
        }
    }
} finally {
    Pop-Location
}
