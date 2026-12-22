#!/usr/bin/env pwsh
<#
Ensures the CircleCI Windows executor has Python 3.11+ 64-bit and Node.js 20 LTS.
Sets $env:BIDAR_PYTHON_EXE and prepends the selected Node 20 directory to PATH for the
rest of the current run step.
#>

[CmdletBinding()]
param(
    [switch]$PythonOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Find-Python {
    $candidates = New-Object System.Collections.ArrayList
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        foreach ($ver in @("-3.12", "-3.11", "-3")) {
            try {
                $exe = (& py.exe $ver -c "import sys; print(sys.executable)" 2>$null | Out-String).Trim()
                if ($LASTEXITCODE -eq 0 -and $exe) { [void]$candidates.Add($exe) }
            } catch { }
        }
    }
    foreach ($name in @("python.exe", "python3.exe")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source) { [void]$candidates.Add($cmd.Source) }
    }
    foreach ($p in @(
        "C:\Python312\python.exe",
        "C:\Python311\python.exe",
        "C:\Program Files\Python312\python.exe",
        "C:\Program Files\Python311\python.exe"
    )) {
        if (Test-Path -LiteralPath $p) { [void]$candidates.Add($p) }
    }
    $seen = @{}
    foreach ($exe in $candidates) {
        $key = $exe.ToLowerInvariant()
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        try {
            $out = & $exe -c "import sys,struct; print(str(sys.version_info[0]) + '.' + str(sys.version_info[1]) + ' ' + str(struct.calcsize('P')*8))" 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $out) { continue }
            $line = ([string]($out | Select-Object -First 1)).Trim()
            $parts = $line -split '\s+'
            if ($parts.Count -ne 2) { continue }
            $ver = [version]($parts[0] + ".0")
            $bits = [int]$parts[1]
            if ($ver -ge [version]"3.11.0" -and $bits -eq 64) {
                return $exe
            }
        } catch { }
    }
    return $null
}

$python = Find-Python
if (-not $python) {
    $choco = Get-Command choco.exe -ErrorAction SilentlyContinue
    if (-not $choco) {
        throw "Python 3.11+ 64-bit not found and Chocolatey is unavailable to install python312"
    }
    Write-Host "Installing Python 3.12 (64-bit) via Chocolatey..."
    & choco.exe install python312 --yes --no-progress
    if ($LASTEXITCODE -ne 0) {
        throw "choco install python312 failed with exit code $LASTEXITCODE"
    }
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machinePath;$userPath"
    $python = Find-Python
}
if (-not $python) {
    throw "Python 3.11+ 64-bit is not available after setup"
}
$pyCheck = (& $python -c "import sys,struct; print(str(sys.version_info[0]) + '.' + str(sys.version_info[1]) + ' ' + str(struct.calcsize('P')*8))" 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw "Python check failed: $pyCheck" }
$pyParts = $pyCheck -split '\s+'
if ($pyParts.Count -ne 2 -or ([version]($pyParts[0] + ".0")) -lt [version]"3.11.0" -or [int]$pyParts[1] -ne 64) {
    throw "Python 3.11+ 64-bit required, found: $pyCheck"
}
$env:BIDAR_PYTHON_EXE = $python
$env:PYTHONUTF8 = "1"
Write-Host "Python: $python ($pyCheck)"

if ($PythonOnly) { return }

function Get-NodeMajor {
    try {
        $cmd = Get-Command node.exe -ErrorAction SilentlyContinue
        if (-not $cmd) { return 0 }
        $version = (& node.exe -v 2>$null | Out-String).Trim()
        if ($version -match '^v([0-9]+)\.') { return [int]$Matches[1] }
    } catch { }
    return 0
}

if ((Get-NodeMajor) -ne 20) {
    $nodeVersion = "20.19.0"
    $archiveName = "node-v$nodeVersion-win-x64.zip"
    $baseUrl = "https://nodejs.org/dist/v$nodeVersion"
    $tmp = Join-Path $env:TEMP ("bidar-node-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $zipPath = Join-Path $tmp $archiveName
    $sumsPath = Join-Path $tmp "SHASUMS256.txt"
    Write-Host "Downloading Node.js $nodeVersion LTS..."
    Invoke-WebRequest -Uri "$baseUrl/$archiveName" -OutFile $zipPath -UseBasicParsing
    Invoke-WebRequest -Uri "$baseUrl/SHASUMS256.txt" -OutFile $sumsPath -UseBasicParsing
    $sumLine = Get-Content -LiteralPath $sumsPath | Where-Object {
        $_ -match ("\s" + [regex]::Escape($archiveName) + "$")
    } | Select-Object -First 1
    if (-not $sumLine) { throw "Could not find $archiveName in Node.js SHASUMS256.txt" }
    $expected = (($sumLine -split '\s+')[0]).ToLowerInvariant()
    $actual = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) { throw "Node.js download checksum mismatch: $actual != $expected" }
    Expand-Archive -LiteralPath $zipPath -DestinationPath $tmp -Force
    $nodeDir = Join-Path $tmp "node-v$nodeVersion-win-x64"
    if (-not (Test-Path -LiteralPath (Join-Path $nodeDir "node.exe"))) {
        throw "Node.js archive did not contain node.exe"
    }
    $env:Path = "$nodeDir;$env:Path"
}

$nodeVersionInstalled = (& node.exe -v 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $nodeVersionInstalled -notmatch '^v20\.') {
    throw "Node.js 20 LTS required, found: $nodeVersionInstalled"
}
Write-Host "Node.js: $nodeVersionInstalled"
