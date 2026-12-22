#!/usr/bin/env pwsh
<#
Fetches the exact PR commit named by the signed VPS release trigger, verifies the checkout,
and runs the existing platform/desktop/build.ps1. Writes artifacts/metadata.json for all
downstream jobs. This job receives no secret context.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][int]$PrNumber,
    [Parameter(Mandatory = $true)][string]$PrHeadSha,
    [Parameter(Mandatory = $true)][string]$ReleaseId,
    [Parameter(Mandatory = $true)][string]$RequestedBy,
    [Parameter(Mandatory = $true)][string]$TriggeredAt,
    [string]$OutDir = "dist\desktop",
    [string]$MetadataPath = "artifacts\metadata.json",
    [string]$SummaryPath = "ci-artifacts\build.json",
    [string]$PythonExe = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-JsonFile {
    param([string]$Path, [object]$Value)
    $json = $Value | ConvertTo-Json -Depth 6
    $full = if ([System.IO.Path]::IsPathRooted($Path)) { $Path } else { Join-Path (Get-Location).Path $Path }
    $parent = Split-Path -Parent $full
    if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($full, $json + "`n", $utf8)
}

function Run-Git {
    param([string[]]$GitArgs)
    $output = & git @GitArgs 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "git $($GitArgs -join ' ') failed: $($output -join ' ')"
    }
    return (($output | Out-String).Trim())
}

if ($env:CIRCLE_BRANCH -ne "master") {
    throw "Refusing to build from branch '$($env:CIRCLE_BRANCH)'; CircleCI pipeline must run from master"
}
if ($PrNumber -le 0) { throw "Invalid PR number: $PrNumber" }
$expectedSha = $PrHeadSha.Trim().ToLowerInvariant()
if ($expectedSha -notmatch '^[0-9a-f]{40}$') { throw "Invalid PR head SHA" }
$releaseIdValue = $ReleaseId.Trim()
if ($releaseIdValue -notmatch '^[0-9a-f]{32}$') { throw "Invalid release id" }
$requestedByValue = $RequestedBy.Trim()
if ($requestedByValue -notmatch '^[A-Za-z0-9._@ -]{1,80}$') { throw "Invalid requested_by value" }
$triggeredAtValue = $TriggeredAt.Trim()
if ($triggeredAtValue -notmatch '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$') {
    throw "Invalid triggered_at value"
}
try {
    [void][datetime]::ParseExact(
        $triggeredAtValue,
        "yyyy-MM-dd'T'HH:mm:ss'Z'",
        [System.Globalization.CultureInfo]::InvariantCulture,
        [System.Globalization.DateTimeStyles]::AssumeUniversal
    )
} catch {
    throw "Invalid triggered_at timestamp"
}

$shallow = Run-Git @("rev-parse", "--is-shallow-repository")
if ($shallow -eq "true") {
    Write-Host "Fetching full git history for commit-count versioning..."
    Run-Git @("fetch", "--unshallow", "--tags", "origin") | Out-Null
}

$pullRef = "refs/remotes/origin/ci-pr-$PrNumber"
Run-Git @("fetch", "--no-tags", "origin", "+refs/pull/$PrNumber/head:$pullRef") | Out-Null
$fetchedHead = (Run-Git @("rev-parse", $pullRef)).ToLowerInvariant()
if ($fetchedHead -ne $expectedSha) {
    throw "PR #$PrNumber head is $fetchedHead, not the requested commit $expectedSha. Run 'bidar release' again on the current PR head."
}

Run-Git @("checkout", "--detach", $expectedSha) | Out-Null
$actualHead = (Run-Git @("rev-parse", "HEAD")).ToLowerInvariant()
if ($actualHead -ne $expectedSha) {
    throw "git checkout landed on $actualHead instead of exact PR commit $expectedSha"
}
Write-Host "Checked out exact PR commit $actualHead"

& (Join-Path $PSScriptRoot "check_tracked_secrets.ps1")

$commitCount = Run-Git @("rev-list", "--count", "HEAD")
if ($commitCount -notmatch '^[0-9]+$') {
    throw "Cannot compute commit count: $commitCount"
}
$version = "D$commitCount"
if ($version -notmatch '^D[0-9]+$') {
    throw "Invalid computed version: $version"
}
Write-Host "Computed version $version from exact commit $actualHead"

if (-not $PythonExe) {
    if ($env:BIDAR_PYTHON_EXE) {
        $PythonExe = $env:BIDAR_PYTHON_EXE
    } else {
        throw "PythonExe was not provided and BIDAR_PYTHON_EXE is not set; run setup_windows_toolchain.ps1 first"
    }
}

$buildScript = Join-Path (Split-Path -Parent $PSScriptRoot) "build.ps1"
$buildArgs = @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-File", $buildScript,
    "-OutDir", $OutDir,
    "-Version", $version,
    "-PythonExe", $PythonExe
)
& powershell.exe @buildArgs
if ($LASTEXITCODE -ne 0) {
    throw "platform/desktop/build.ps1 exited with code $LASTEXITCODE"
}

$exeName = "bidar-app.$version.exe"
$exePath = Join-Path $OutDir $exeName
$sidecarPath = "$exePath.sha256"
if (-not (Test-Path -LiteralPath $exePath)) { throw "Missing built executable: $exePath" }
if (-not (Test-Path -LiteralPath $sidecarPath)) { throw "Missing checksum sidecar: $sidecarPath" }
$size = [int64](Get-Item -LiteralPath $exePath).Length
if ($size -lt 40MB) { throw "Built executable is only $size bytes (< 40 MB)" }
$actualSha = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash.ToLowerInvariant()
$sidecarText = (Get-Content -LiteralPath $sidecarPath -Raw).Trim()
$sidecarParts = $sidecarText -split '\s+'
if ($sidecarParts.Count -lt 2 -or $sidecarParts[0].ToLowerInvariant() -ne $actualSha -or $sidecarParts[1] -ne $exeName) {
    throw "Checksum sidecar verification failed for $exeName"
}
Write-Host "Artifact verified: $exeName ($size bytes, sha256 $actualSha)"

$metadata = [ordered]@{
    version      = $version
    commit_sha   = $actualHead
    pr_number    = $PrNumber
    release_id   = $releaseIdValue
    requested_by = $requestedByValue
    triggered_at = $triggeredAtValue
    workflow_id  = [string]$env:CIRCLE_WORKFLOW_ID
    built_at     = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    exe         = $exeName
    size_bytes  = $size
    sha256      = $actualSha
}
Write-JsonFile -Path $MetadataPath -Value $metadata
Write-JsonFile -Path $SummaryPath -Value ([ordered]@{
    ok         = $true
    version    = $version
    commit_sha = $actualHead
    pr_number  = $PrNumber
    exe        = $exeName
    size_bytes = $size
    sha256     = $actualSha
})
Write-Host "PASS build: $version at $actualHead"
