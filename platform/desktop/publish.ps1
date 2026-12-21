#!/usr/bin/env pwsh
<#
Publishes a new Windows exe, end to end, from a Windows checkout of this repo:

  1. pull the branch from GitHub                  git fetch / pull --ff-only
  2. build the exe                                platform\desktop\build.ps1 (UI export + PyInstaller onefile)
  3. push the commit and publish a GitHub Release gh release create <tag> bidar-desktop-...exe + .sha256
  4. ssh to the server and let IT pull the release fetch-release.sh -> /var/lib/bidar/releases

Run on Windows (PyInstaller cannot cross-compile), from anywhere in the checkout:

  .\platform\desktop\publish.ps1
  .\platform\desktop\publish.ps1 -SkipBuild      # republish the newest dist\desktop exe as-is
  .\platform\desktop\publish.ps1 -SkipServer     # pull + build + GitHub Release only
  .\platform\desktop\publish.ps1 -Server root@87.107.110.202 -Branch feat/desktop-edition

Needs on the Windows machine: git, gh (logged in - `gh auth login`), Node 20+, 64-bit Python 3.11+,
node/npm and python on PATH, and ssh/scp with a key that can reach the server as root.
The server needs its own `gh` logged in (it is, as root); the token is read there by
`gh auth token` and is never copied from Windows.
#>

[CmdletBinding()]
param(
    [string]$Repo = "siavashbesharati/wa-crm",
    [string]$Branch = "",
    [string]$Server = "root@87.107.110.202",
    [string]$RemoteDir = "/var/lib/bidar/releases",
    [switch]$SkipPull,
    [switch]$SkipBuild,
    [switch]$SkipWeb,
    [switch]$SkipRelease,
    [switch]$SkipServer
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "!!  $msg" -ForegroundColor Red; exit 1 }
function Run($exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { Fail "$exe $($arguments -join ' ') exited with $LASTEXITCODE" }
}

if ($env:OS -ne "Windows_NT") { Fail "run this on Windows - build.ps1 freezes a Windows exe with PyInstaller" }

$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Push-Location $RepoRoot
try {
    & git -C $RepoRoot rev-parse --is-inside-work-tree | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "not a git checkout: $RepoRoot" }

    # ------------------------------------------------------------ preflight
    Step "Checking the toolchain"
    foreach ($tool in @("git", "gh", "ssh", "scp")) {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Fail "$tool is not on PATH" }
    }
    if (-not $SkipBuild) {
        foreach ($tool in @("node", "python")) {
            if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Fail "$tool is not on PATH (needed by build.ps1)" }
        }
    }
    if (-not $SkipRelease) {
        & gh auth status | Out-Null
        if ($LASTEXITCODE -ne 0) { Fail "gh is not logged in - run: gh auth login" }
    }

    if (-not $Branch) { $Branch = (git -C $RepoRoot rev-parse --abbrev-ref HEAD).Trim() }
    if (-not $Branch -or $Branch -eq "HEAD") { Fail "detached HEAD - pass -Branch <name>" }

    # ------------------------------------------------------------ 1. pull
    if (-not $SkipPull) {
        Step "Pulling $Branch from origin"
        Run git @("-C", $RepoRoot, "fetch", "origin", $Branch)
        Run git @("-C", $RepoRoot, "checkout", $Branch)
        Run git @("-C", $RepoRoot, "pull", "--ff-only", "origin", $Branch)
    } else {
        Step "Skipping the pull (-SkipPull)"
    }

    $dirty = @(git -C $RepoRoot status --porcelain)
    if ($dirty.Count -gt 0) {
        Write-Host ($dirty -join "`n")
        Fail "working tree is not clean - commit or stash first so the exe matches a commit"
    }

    Step "Pushing $Branch to origin (no-op when already in sync)"
    Run git @("-C", $RepoRoot, "push", "origin", $Branch)

    # ------------------------------------------------------------ 2. build
    if (-not $SkipBuild) {
        Step "Building the Windows exe (UI export + PyInstaller onefile)"
        $buildArgs = @()
        if ($SkipWeb) { $buildArgs += "-SkipWeb" }
        & (Join-Path $PSScriptRoot "build.ps1") @buildArgs
        if ($LASTEXITCODE -ne 0) { Fail "build.ps1 failed" }
    } else {
        Step "Skipping the build (-SkipBuild)"
    }

    $outDir = Join-Path $RepoRoot "dist\desktop"
    if (-not (Test-Path -LiteralPath $outDir)) { Fail "no $outDir" }
    $exe = Get-ChildItem -LiteralPath $outDir -Filter "bidar-desktop-*-win-x64-*.exe" -File |
        Sort-Object LastWriteTime | Select-Object -Last 1
    if (-not $exe) { Fail "no bidar-desktop-*-win-x64-*.exe in $outDir" }
    $sidecar = "$($exe.FullName).sha256"
    if (-not (Test-Path -LiteralPath $sidecar)) { Fail "missing $sidecar" }

    $expected = ((Get-Content -LiteralPath $sidecar -Raw).Trim() -split "\s+")[0].ToLower()
    $actual = (Get-FileHash -LiteralPath $exe.FullName -Algorithm SHA256).Hash.ToLower()
    if ($expected -ne $actual) { Fail "sha256 mismatch between $($exe.Name) and its sidecar" }
    Write-Host ("    {0}  {1} MB  {2}" -f $exe.Name, [math]::Round($exe.Length / 1MB, 1), $actual)

    $m = [regex]::Match($exe.BaseName, '^bidar-desktop-(.+)-win-x64-(\d{8}-\d{4})$')
    if (-not $m.Success) { Fail "unexpected exe name: $($exe.Name)" }
    $tag = "desktop-v$($m.Groups[1].Value)-$($m.Groups[2].Value)"

    # ------------------------------------------------------------ 3. release
    if (-not $SkipRelease) {
        Step "Publishing GitHub Release $tag"
        $sha = (git -C $RepoRoot rev-parse HEAD).Trim()
        $mb = [math]::Round($exe.Length / 1MB, 1)
        $notes = "Single-file Windows build, $mb MB.`n`nSHA-256: $actual`n`n" +
                 "Double-click to run. Data lives in %LOCALAPPDATA%\Bidar. Requires Windows 10/11 64-bit.`n" +
                 "Unsigned, so SmartScreen will warn."
        & gh release create $tag $exe.FullName $sidecar --repo $Repo --target $sha --latest `
            --title "Bidar desktop $tag" --notes $notes
        if ($LASTEXITCODE -ne 0) { Fail "gh release create failed (does tag $tag already exist?)" }
    } else {
        Step "Skipping the GitHub Release (-SkipRelease)"
    }

    # ------------------------------------------------------------ 4. server pull
    if (-not $SkipServer) {
        Step "Uploading fetch-release.sh to $Server"
        $fetchPath = Join-Path $PSScriptRoot "fetch-release.sh"
        if (-not (Test-Path -LiteralPath $fetchPath)) { Fail "missing $fetchPath" }
        & scp $fetchPath "${Server}:/tmp/bidar-fetch-release.sh"
        if ($LASTEXITCODE -ne 0) { Fail "scp to $Server failed" }

        Step "Server pulls the latest release into $RemoteDir"
        & ssh $Server "GH_TOKEN=`$(gh auth token) BIDAR_REPO=$Repo BIDAR_RELEASES_DIR=$RemoteDir bash /tmp/bidar-fetch-release.sh"
        $rc = $LASTEXITCODE
        & ssh $Server "rm -f /tmp/bidar-fetch-release.sh" | Out-Null
        if ($rc -ne 0) { Fail "fetch-release.sh failed on $Server (exit $rc) - is the server's gh login still valid?" }
    } else {
        Step "Skipping the server pull (-SkipServer)"
    }

    Write-Host ""
    Write-Host "published: $($exe.Name)" -ForegroundColor Green
    if (-not $SkipRelease) {
        Write-Host "  release : https://github.com/$Repo/releases/tag/$tag"
    }
    Write-Host "  download: https://bidar-app.ir/api/desktop/download/latest"
    Write-Host "  panel   : https://bidar-app.ir/super/desktop"
} finally {
    Pop-Location
}
