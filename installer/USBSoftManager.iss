; Inno Setup 6 per-user installer for USB Software Manager (with LAN Delta Auto-Update)
; Build via: python scripts/package_app.py --version 7.0.0 --build-update

#define AppName "USB Software Manager"
#ifndef AppVersion
  #define AppVersion "7.0.6"
#endif
#define AppPublisher "PE Engineering Team"
#define LauncherExe "USBSoftManager_Launcher.exe"
#define SourceRoot ".."

[Setup]
AppId={{8F6D724B-3C42-4B78-9A1D-5B97C0E34A21}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\USB_Soft_Manager
DefaultGroupName={#AppName}
OutputDir={#SourceRoot}\release_artifacts
OutputBaseFilename=USBSoftManager_Setup_{#AppVersion}
Compression=lzma2/fast
SolidCompression=no
WizardStyle=modern
SetupIconFile={#SourceRoot}\icon\pmusb.ico
UninstallIconFile={#SourceRoot}\icon\pmusb.ico
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
UninstallDisplayName={#AppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
english.CreateDesktopIcon=Create a desktop shortcut for USB Software Manager
english.AdditionalIconsGroup=Additional shortcuts:
english.LaunchAppNow=Launch USB Software Manager now

[Files]
Source: "{#SourceRoot}\USBSoftManager_Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceRoot}\current.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceRoot}\release.json"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "{#SourceRoot}\update_sources.default.json"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "{#SourceRoot}\update_sources.json"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "{#SourceRoot}\icon\pmusb.ico"; DestDir: "{app}\icon"; Flags: ignoreversion skipifsourcedoesntexist
Source: "{#SourceRoot}\docs\HUONG_DAN_SU_DUNG.html"; DestDir: "{app}\docs"; Flags: ignoreversion skipifsourcedoesntexist
Source: "{#SourceRoot}\apps\{#AppVersion}\*"; DestDir: "{app}\apps\{#AppVersion}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#LauncherExe}"; IconFilename: "{app}\icon\pmusb.ico"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#LauncherExe}"; Tasks: desktopicon; IconFilename: "{app}\icon\pmusb.ico"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIconsGroup}"

[Run]
Filename: "{app}\{#LauncherExe}"; Description: "{cm:LaunchAppNow}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.staging"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssInstall then
  begin
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM USBSoftManager_App.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Sleep(400);
  end;
end;
