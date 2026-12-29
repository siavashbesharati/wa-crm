; Bidar - Windows installer for the desktop payload (Inno Setup 6.4+)
;
; Nobody writes this by hand. platform/desktop/build-setup.ps1 extracts the payload zip that
; build-payload.sh produced and compiles this script, passing every /D define below. ISCC can be run
; directly too, as long as PayloadDir points at the extracted payload folder - the one holding
; bidar.cmd, python.exe and node.exe.
;
; Where things go:
;   program folder : {autopf}\Bidar      code only; never written to while running
;   customer data  : {localappdata}\Bidar  database, channel sessions, connector keys, logs
; That split is the app's own rule (app/config.py:desktop_data_dir), not an installer choice: an
; update or an uninstall must never be able to reach a customer's conversations.
;
; Security stance, deliberately narrow: no firewall rules, no Defender exclusions, no scheduled
; tasks, no autostart entry, no service. The one privileged act is writing under Program Files, and
; a user who cannot answer the UAC prompt is offered a per-user install instead, where {autopf}
; resolves to their own Programs folder and nothing needs elevation.
;
; Signing is opt-in and expects a real Authenticode certificate: pass the whole signtool command line
; as /DSignCmd. An unsigned build runs too, but SmartScreen will warn on a machine that has never seen
; the file - which is a reason to buy a certificate, not a reason to weaken anything in this script.

#define AppName "Bidar"

#ifndef AppVersion
  #error AppVersion must be defined (build-setup.ps1 passes /DAppVersion=...)
#endif
#ifndef AppStamp
  #error AppStamp must be defined (build-setup.ps1 passes /DAppStamp=...)
#endif
#ifndef PayloadDir
  #error PayloadDir must be defined and point at the extracted payload folder
#endif
#ifndef AppId
  #define AppId AppName
#endif
#ifndef OutDir
  #define OutDir "."
#endif
#ifndef OutputBase
  #define OutputBase "bidar-setup-" + AppVersion + "-win-x64-" + AppStamp
#endif
; PayloadIcon is a file inside the payload folder, so the shortcut and the uninstall entry point at an
; icon this install owns. SetupIcon is an absolute path outside it, for the setup file's own icon.
; build-setup.ps1 copies bidar.ico into the payload and passes both; hand-run ISCC can pass either.
#ifndef PayloadIcon
  #define PayloadIcon "bidar.ico"
#endif

[Setup]
; A stable identity, so a new build upgrades an existing install instead of standing beside it.
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
OutputDir={#OutDir}
OutputBaseFilename={#OutputBase}
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#PayloadIcon}
#ifdef SetupIcon
SetupIconFile={#SetupIcon}
#endif
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
; The dialog and the /CURRENTUSER switch both let a machine without an admin answer take the
; per-user route rather than being stuck with a failed install. /VERYSILENT suppresses the dialog, so
; install.ps1 passes the switch itself when setup reports that it could not get administrator rights.
PrivilegesRequiredOverridesAllowed=dialog commandline
; force, not yes: this runs as /VERYSILENT from install.ps1, where a prompt cannot be answered and
; a locked file would simply fail the upgrade. Applies to the uninstaller as well.
CloseApplications=force
RestartApplications=no
; Inno puts the setup log in the user's TEMP folder, never under {app}, so an upgrade that did not
; replace a file can be read from the log the customer sends instead of reproduced on their machine.
SetupLogging=yes
; Inno looks a sign tool up by name, and a name it does not know is a compile error, so
; build-setup.ps1 declares it on the command line as -sbidar=$p: $p stands for the parameters, which is
; where the line below is substituted, and $f inside it becomes each file in turn. The uninstaller is
; signed by the same command, because Windows checks it on its own when setup replaces an install.
#ifdef SignCmd
SignTool=bidar {#SignCmd}
SignedUninstaller=yes
#endif

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional:"; Flags: unchecked
Name: "launch"; Description: "Start {#AppName} when the installation finishes"; GroupDescription: "Additional:"

[InstallDelete]
; ignoreversion replaces the files a build ships and leaves the ones it dropped. A stale module under
; Lib or an old connector under platform is invisible from the app and very hard to explain from a
; support ticket, so the two trees that every payload ships whole are cleared first. Program code
; only - nothing under {localappdata} is ever named here.
Type: filesandordirs; Name: "{app}\Lib"
Type: filesandordirs; Name: "{app}\platform"

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\bidar.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\{#PayloadIcon}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\bidar.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\{#PayloadIcon}"; Tasks: desktopicon

[Run]
; skipifsilent: install.ps1 starts the app itself, after it has written its own install stamp.
Filename: "{app}\bidar.cmd"; Description: "Start {#AppName}"; WorkingDir: "{app}"; Tasks: launch; Flags: postinstall nowait skipifsilent

[Code]
procedure StopBidarProcesses;
var
  ResultCode: Integer;
  Args: String;
  Root: String;
  Legacy: String;
  Quote: String;
begin
  { Two trees can hold a running copy of the same app: this install, and the older zip layout under
    %LOCALAPPDATA%\Bidar\bidar, which an upgrade-over-zip does not own but absolutely shares a database
    with. Both are checked - two supervisors on one sqlite file is a corrupted install waiting to
    happen. The path alone is not enough either: these three executable names are shared with anything
    else the customer runs, a bare folder prefix also matches a sibling whose name merely starts the
    same way, and unins000.exe lives in the application directory while an uninstall is running, so it must not be caught. }
  Root := ExpandConstant('{app}');
  Legacy := ExpandConstant('{localappdata}\{#AppName}\bidar');
  if not (DirExists(Root) or DirExists(Legacy)) then Exit;
  if Root[Length(Root)] <> '\' then Root := Root + '\';
  if Legacy[Length(Legacy)] <> '\' then Legacy := Legacy + '\';
  Quote := Chr(39);
  Args := '-NoProfile -Command "Get-CimInstance Win32_Process | ' +
    'Where-Object { $_.Name -match ' + Quote + '^(python|pythonw|node)\.exe$' + Quote +
    ' -and $_.ExecutablePath -and ($_.ExecutablePath.StartsWith(' + Quote + Root + Quote +
    ', [StringComparison]::OrdinalIgnoreCase) -or $_.ExecutablePath.StartsWith(' +
    Quote + Legacy + Quote + ', [StringComparison]::OrdinalIgnoreCase)) } | ' +
    'ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"';
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Args, '',
      SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Log('StopBidarProcesses: powershell.exe could not be started');
  Sleep(1500);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  NeedsRestart := False;
  StopBidarProcesses;
  { A machine that came from the zip install has a Start Menu entry pointing into
    %LOCALAPPDATA%\Bidar\bidar, which the setup does not own and would leave broken. }
  DeleteFile(ExpandConstant('{userprograms}\{#AppName}.lnk'));
  DeleteFile(ExpandConstant('{commonprograms}\{#AppName}.lnk'));
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    StopBidarProcesses
  else if (CurUninstallStep = usPostUninstall) and not WizardSilent then
    MsgBox('Uninstalled.' + #13#10 + #13#10 +
      'Your data, database, channel sessions and logs were left in place at:' + #13#10 +
      ExpandConstant('{localappdata}\{#AppName}') + #13#10 + #13#10 +
      'Installing again picks the same folder up. Remove it only when you want a clean start - ' +
      'after pairing a channel again on this machine.', mbInformation, MB_OK);
end;
