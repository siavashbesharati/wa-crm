#!/usr/bin/env pwsh
# Refuse to build if tracked files look like credentials or private keys.

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$trackedRaw = & git ls-files 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "git ls-files failed: $($trackedRaw -join ' ')"
}
$tracked = @($trackedRaw | Where-Object { $_ -and ([string]$_).Trim().Length -gt 0 })
$bad = @($tracked | Where-Object {
    $p = [string]$_
    ($p -match '(^|/)\.env($|\.)' -and $p -notmatch '\.env(\.local)?\.example$') -or
    $p -match '(^|/)platform/api/\.local/' -or
    $p -match '\.(pem|key|p12|pfx)$' -or
    $p -match '(^|/)id_(rsa|ed25519)$'
})
if ($bad.Count -gt 0) {
    throw "Sensitive files are tracked in git: $($bad -join ', ')"
}
Write-Host "PASS secret scan: $($tracked.Count) tracked files contain no credential-like paths"
