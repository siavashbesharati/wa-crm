#!/usr/bin/env pwsh
[CmdletBinding()]
param(
    [string]$Branch = "",
    [string]$Server = "exsora",
    # /var/www/wa-crm is only a symlink to this checkout; naming the real path keeps the deploy
    # output pointing at the directory the running containers were actually built from.
    [string]$ServerRepo = "/var/www/bidar",
    [string]$RemoteDir = "",
    [switch]$SkipBuild,
    [switch]$SkipWeb,
    [switch]$SkipServer
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
function Run($exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "$exe failed with exit code $LASTEXITCODE" }
}
$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
# The link to this server resets during long transfers, so every ssh call asks for a probe every
# 20s instead of assuming an idle connection is dead.
$SshOpts = @('-o', 'ServerAliveInterval=20', '-o', 'ServerAliveCountMax=8', '-o', 'TCPKeepAlive=yes')
if ($Server -notmatch '^[A-Za-z0-9@._-]+$' -or $Server.StartsWith('-')) { throw "Invalid SSH host" }
if ($ServerRepo -notmatch '^/[A-Za-z0-9/._-]+$') { throw "Invalid server repository path" }
if (-not $RemoteDir) { $RemoteDir = "$ServerRepo/platform/desktop/releases" }
$RemoteDir = $RemoteDir.TrimEnd('/')
if ($RemoteDir -notmatch '^/[A-Za-z0-9/._-]+$') { throw "Invalid remote release directory" }
Push-Location $RepoRoot
try {
    foreach ($tool in @('git', 'scp', 'ssh')) {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is not on PATH" }
    }
    if (-not $Branch) { $Branch = (git rev-parse --abbrev-ref HEAD).Trim() }
    if ($Branch -eq 'HEAD' -or $Branch -notmatch '^[A-Za-z0-9][A-Za-z0-9/._-]*$') { throw "Invalid branch" }
    if (@(git status --porcelain).Count) { throw "Commit your source changes first; publishing never stages unrelated files." }
    Run git @('pull', '--ff-only', 'origin', $Branch)
    $releaseDir = Join-Path $RepoRoot 'dist\desktop'
    New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
    if (-not $SkipBuild) {
        $buildArgs = @{ OutDir = $releaseDir }
        if ($SkipWeb) { $buildArgs.SkipWeb = $true }
        & (Join-Path $PSScriptRoot 'build.ps1') @buildArgs
        if ($LASTEXITCODE -ne 0) { throw 'Desktop build failed' }
    }
    $exe = Get-ChildItem $releaseDir -Filter '*.exe' -File |
        Where-Object { $_.Name -match '^bidar-app\.[vD][0-9]+(\.[0-9]+)*\.exe$' -or $_.Name -match '^bidar-desktop-.*\.exe$' } |
        Sort-Object LastWriteTime, Name | Select-Object -Last 1
    if (-not $exe) { throw "No executable in $releaseDir" }
    $sidecar = "$($exe.FullName).sha256"
    if (-not (Test-Path -LiteralPath $sidecar)) { throw "Missing checksum file: $sidecar" }
    $expected = (Get-Content -LiteralPath $sidecar -Raw).Trim().Split()[0]
    if ((Get-FileHash -LiteralPath $exe.FullName -Algorithm SHA256).Hash -ne $expected) { throw 'Executable checksum mismatch' }
    # D<n> is a commit count, so a binary built before the pull above carries a different number
    # than the one deploy-server.sh stamps. A stale download link is the D274/D276 confusion.
    $Head = [int](git rev-list --count HEAD)
    if ($exe.Name -match '^bidar-app\.[vD](\d+)\.exe$' -and [int]$Matches[1] -ne $Head) {
        Write-Host "!!  $($exe.Name) is not D$Head - the server will serve it as a build from another commit" -ForegroundColor Yellow
    }
    Run git @('push', 'origin', $Branch)
    if (-not $SkipServer) {
        $exeName = $exe.Name
        $sidecarName = "$exeName.sha256"
        $remoteStage = "/tmp/bidar-release-$($exe.BaseName)-$(Get-Date -Format 'yyyyMMddHHmmssfff')"
        # Both remote steps call a repo script: nothing between the outer quotes contains a
        # double quote, so PowerShell cannot rewrite the payload on its way to ssh.
        Run ssh @($SshOpts + @($Server, "bash '$ServerRepo/platform/desktop/ingest-release.sh' pre '$ServerRepo' '$Branch' '$remoteStage' '$RemoteDir'"))
        # scp cannot resume, so a reset starts the 41MB again - three attempts, then give up.
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            & scp @($exe.FullName, $sidecar, "$($Server):$remoteStage/")
            if ($LASTEXITCODE -eq 0) { break }
            if ($attempt -eq 3) { throw "scp failed with exit code $LASTEXITCODE" }
            Write-Host "!!  upload dropped (attempt $attempt) - restarting the transfer" -ForegroundColor Yellow
            Start-Sleep -Seconds 5
        }
        Run ssh @($SshOpts + @($Server, "bash '$ServerRepo/platform/desktop/ingest-release.sh' post '$ServerRepo' '$Branch' '$remoteStage' '$RemoteDir' '$exeName' '$sidecarName'"))
    }
    Write-Host "Published $($exe.Name)" -ForegroundColor Green
    Write-Host 'Download: https://bidar-app.ir/api/desktop/download/latest'
} finally { Pop-Location }
