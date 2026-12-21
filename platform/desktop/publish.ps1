#!/usr/bin/env pwsh
[CmdletBinding()]
param(
    [string]$Branch = "",
    [string]$Server = "exsora",
    [string]$ServerRepo = "/var/www/wa-crm",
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
Push-Location $RepoRoot
try {
    foreach ($tool in @('git', 'ssh')) {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is not on PATH" }
    }
    if (-not $Branch) { $Branch = (git rev-parse --abbrev-ref HEAD).Trim() }
    if ($Branch -eq 'HEAD' -or $Branch -notmatch '^[A-Za-z0-9][A-Za-z0-9/._-]*$') { throw "Invalid branch" }
    if (@(git status --porcelain).Count) { throw "Commit your source changes first; publishing never stages unrelated files." }
    Run git @('pull', '--ff-only', 'origin', $Branch)
    $releaseDir = Join-Path $RepoRoot 'platform\desktop\releases'
    New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
    if (-not $SkipBuild) {
        $buildArgs = @{ OutDir = $releaseDir }
        if ($SkipWeb) { $buildArgs.SkipWeb = $true }
        & (Join-Path $PSScriptRoot 'build.ps1') @buildArgs
        if ($LASTEXITCODE -ne 0) { throw 'Desktop build failed' }
    }
    $exe = Get-ChildItem $releaseDir -Filter '*.exe' -File |
        Where-Object { $_.Name -match '^bidar-app\.v[0-9]+(\.[0-9]+)*\.exe$' -or $_.Name -match '^bidar-desktop-.*\.exe$' } |
        Sort-Object LastWriteTime, Name | Select-Object -Last 1
    if (-not $exe) { throw "No executable in $releaseDir" }
    if ($exe.Length -ge 100MB) { throw 'Executable exceeds the GitHub Git file-size limit' }
    $sidecar = "$($exe.FullName).sha256"
    $expected = (Get-Content -LiteralPath $sidecar -Raw).Trim().Split()[0]
    if ((Get-FileHash -LiteralPath $exe.FullName -Algorithm SHA256).Hash -ne $expected) { throw 'Executable checksum mismatch' }
    Run git @('add', '--', $exe.FullName, $sidecar)
    & git diff --cached --quiet
    if ($LASTEXITCODE -eq 1) {
        Run git @('commit', '-m', "Publish desktop build $($exe.BaseName)")
    } elseif ($LASTEXITCODE -ne 0) { throw 'Cannot inspect staged changes' }
    Run git @('push', 'origin', $Branch)
    if (-not $SkipServer) {
        Run ssh @($Server, "set -eu; cd '$ServerRepo'; test -z `"`$(git status --porcelain)`"; git pull --ff-only origin '$Branch'; bash platform/desktop/fetch-release.sh; docker compose up -d --no-deps api")
    }
    Write-Host "Published $($exe.Name)" -ForegroundColor Green
    Write-Host 'Download: https://bidar-app.ir/api/desktop/download/latest'
} finally { Pop-Location }
