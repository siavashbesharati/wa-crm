#!/usr/bin/env pwsh
[CmdletBinding()]
param(
    [string]$Branch = "",
    [string]$Server = "exsora",
    [string]$ServerRepo = "/var/www/wa-crm",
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
    Run git @('push', 'origin', $Branch)
    if (-not $SkipServer) {
        $exeName = $exe.Name
        $sidecarName = "$exeName.sha256"
        $remoteStage = "/tmp/bidar-release-$($exe.BaseName)-$(Get-Date -Format 'yyyyMMddHHmmssfff')"
        Run ssh @($Server, "set -eu; cd '$ServerRepo'; test -z `"`$(git status --porcelain)`"; git pull --ff-only origin '$Branch'; mkdir -p '$RemoteDir' '$remoteStage'")
        Run scp @($exe.FullName, $sidecar, "$($Server):$remoteStage/")
        $remoteCommand = "set -eu; cd '$ServerRepo'; expected=`$(cut -d ' ' -f 1 '$remoteStage/$sidecarName' | tr 'A-F' 'a-f' | tr -d '\r\n'); actual=`$(sha256sum '$remoteStage/$exeName' | cut -d ' ' -f 1); test `"`$expected`" = `"`$actual`"; mv -f '$remoteStage/$exeName' '$RemoteDir/$exeName'; mv -f '$remoteStage/$sidecarName' '$RemoteDir/$sidecarName'; rmdir '$remoteStage'; bash platform/desktop/fetch-release.sh; bash platform/desktop/deploy-server.sh"
        Run ssh @($Server, $remoteCommand)
    }
    Write-Host "Published $($exe.Name)" -ForegroundColor Green
    Write-Host 'Download: https://bidar-app.ir/api/desktop/download/latest'
} finally { Pop-Location }
