#Requires -Version 5.1
<#
Wraps the Linux-built payload zip in an Inno Setup installer: bidar-setup.<version>-win-x64-<stamp>.exe

  .\platform\desktop\build-setup.ps1
  .\platform\desktop\build-setup.ps1 -PayloadZip D:\out\bidar-desktop-418-win-x64-20261226-1116.zip
  .\platform\desktop\build-setup.ps1 -SignCommand 'signtool sign /fd SHA256 /a /tr http://timestamp.digicert.com /td SHA256 $f'

Reads the version and the build stamp out of the payload file name, so the installer and the payload
it carries are numbered the same. Needs Inno Setup 6.4 or newer (winget install JRSoftware.InnoSetup)
and, for signing, signtool.exe from the Windows SDK on PATH plus a code-signing certificate in the
machine's certificate store (or /p12 + /pfxpass inside the sign command). The sign command goes in
single quotes: PowerShell expands an unquoted $f in a double-quoted argument, and ISCC is then handed a
sign command with no file in it. This script signs what it is given and builds nothing itself.
#>
[CmdletBinding()]
param(
    [string]$PayloadZip = "",
    [string]$OutDir = "",
    [string]$StageDir = "",
    [string]$IsccPath = "",
    [string]$SignCommand = "",
    [switch]$KeepStage
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$DesktopDir = $PSScriptRoot
$RepoRoot = Split-Path -Parent $DesktopDir
$Iss = Join-Path $DesktopDir "bidar-setup.iss"
$Icon = Join-Path $DesktopDir "bidar.ico"
if (-not $OutDir) { $OutDir = Join-Path $RepoRoot "dist\desktop" }
if (-not $StageDir) { $StageDir = Join-Path $RepoRoot ".build\desktop\setup-stage" }

function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "!!  $msg" -ForegroundColor Red; exit 1 }

if (-not (Test-Path -LiteralPath $Iss)) { Fail "missing $Iss" }

# ---------------------------------------------------------------- the payload
if (-not $PayloadZip) {
    $PayloadZip = Get-ChildItem -Path (Join-Path $RepoRoot "dist\desktop") -Filter "bidar-desktop-*-win-x64-*.zip" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $PayloadZip -or -not (Test-Path -LiteralPath $PayloadZip)) { Fail "no payload zip found - run platform/desktop/build-payload.sh on the server first" }

$name = [IO.Path]::GetFileNameWithoutExtension($PayloadZip)
$match = [regex]::Match($name, '^bidar-desktop-(?<version>[0-9][0-9A-Za-z.\-]{0,31})-win-x64-(?<stamp>\d{8}-\d{4})$')
if (-not $match.Success) { Fail "cannot read a version and stamp out of '$name' - expected bidar-desktop-<version>-win-x64-<stamp>.zip" }
$Version = $match.Groups['version'].Value
$Stamp = $match.Groups['stamp'].Value

if (Test-Path -LiteralPath $StageDir) { Remove-Item -LiteralPath $StageDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $StageDir | Out-Null

Step "Extracting $([IO.Path]::GetFileName($PayloadZip))"
Expand-Archive -LiteralPath $PayloadZip -DestinationPath $StageDir -Force
# The payload zip holds one top-level folder, so the installer's source tree is that folder -
# pointing ISCC at the staging root instead would install bidar\bidar.cmd one level too deep.
$Root = Get-ChildItem -LiteralPath $StageDir -Directory | Select-Object -First 1
if (-not $Root) { Fail "the zip did not contain a folder" }
$Payload = $Root.FullName
foreach ($need in @("bidar.cmd", "python.exe", "node.exe", "version.txt", "platform\desktop\supervisor.py", "platform\wa-connector\dist\edge-connector.mjs")) {
    if (-not (Test-Path -LiteralPath (Join-Path $Payload $need))) { Fail "payload is missing $need - this zip was not built by build-payload.sh (an exe build carries no connectors)" }
}
# bidar.ico is not part of the payload zip; the shortcut, the uninstall entry and the setup file all
# want it, so it goes in beside bidar.cmd and [Files] picks it up with everything else.
$SetupIcon = ""
if (Test-Path -LiteralPath $Icon) {
    Copy-Item -LiteralPath $Icon -Destination (Join-Path $Payload "bidar.ico") -Force
    $SetupIcon = $Icon
} else {
    Write-Host "   no $Icon - the shortcuts will show the generic batch-file icon" -ForegroundColor Yellow
}
# Get-Content -Raw gives $null for a zero-length file, and StrictMode refuses .Trim() on it.
$VersionTxt = (Get-Content -LiteralPath (Join-Path $Payload "version.txt") -Raw)
if ($VersionTxt) { $VersionTxt = "$VersionTxt".Trim() } else { $VersionTxt = "" }
if ($VersionTxt -ne $Version) {
    Write-Host "   note: version.txt says '$VersionTxt', the file name says $Version" -ForegroundColor Yellow
}

# ---------------------------------------------------------------- iscc
if (-not $IsccPath) {
    $Found = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if ($Found) { $IsccPath = $Found }
    else {
        $OnPath = Get-Command iscc.exe -ErrorAction SilentlyContinue
        if (-not $OnPath) { Fail "ISCC.exe not found. Install Inno Setup 6.4+ : winget install JRSoftware.InnoSetup" }
        $IsccPath = $OnPath.Source
    }
}
Step "Installer with Inno Setup: $IsccPath"

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$Defines = @("/DAppVersion=$Version", "/DAppStamp=$Stamp", "/DPayloadDir=$Payload", "/DOutDir=$OutDir")
if ($SignCommand) {
    if (-not (Get-Command signtool.exe -ErrorAction SilentlyContinue)) { Fail "a sign command was given but signtool.exe is not on PATH - install the Windows SDK signing tools" }
    $Defines += "/DSignCmd=$SignCommand"
    # bidar-setup.iss selects the sign tool by name, and Inno only knows a name it was handed on the
    # command line, so this is what makes that line compile. $p is the tool's parameters - the
    # /DSignCmd value above - and the single quotes keep PowerShell from interpolating it away.
    $Defines += '/Sbidar=$p'
} else {
    Write-Host "   unsigned build: SmartScreen will warn on a machine that has never seen this file" -ForegroundColor Yellow
}
if ($SetupIcon) { $Defines += "/DSetupIcon=$SetupIcon" }
$Defines += "/I$DesktopDir"

& $IsccPath @Defines $Iss
if ($LASTEXITCODE -ne 0) { Fail "ISCC exited with $LASTEXITCODE" }

$Setup = Join-Path $OutDir "bidar-setup-$Version-win-x64-$Stamp.exe"
if (-not (Test-Path -LiteralPath $Setup)) { Fail "ISCC finished without $Setup" }
$Hash = (Get-FileHash -LiteralPath $Setup -Algorithm SHA256).Hash.ToLower()
Set-Content -LiteralPath "$Setup.sha256" -Value "$Hash  $(Split-Path -Leaf $Setup)" -Encoding ASCII
if (-not $KeepStage) { Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction SilentlyContinue }

Step "Ready"
Write-Host "   $Setup"
Write-Host ("   {0:N1} MB  sha256 {1}" -f ((Get-Item -LiteralPath $Setup).Length / 1MB), $Hash)
Write-Host "   publish it beside its .sha256 in BIDAR_RELEASES_DIR; install.ps1 prefers a setup build"
