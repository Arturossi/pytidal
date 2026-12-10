; Inno Setup script for the Windows installer. Build it with scripts/build_installer.py (it passes the values below).
#ifndef AppVersion
  #error Pass /DAppVersion=x.y.z (scripts/build_installer.py does)
#endif
#ifndef SourceDir
  #error Pass /DSourceDir=the built dist\pytidal folder
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif

[Setup]
; The id must never change: it is how a newer installer finds and replaces an older install.
AppId={{2166E72D-C9EC-4B26-AB46-9B57B7FDB2DE}
AppName=pytidal
AppVersion={#AppVersion}
AppVerName=pytidal {#AppVersion}
AppPublisher=Arturossi
AppCopyright=Copyright (c) 2026 Arturossi. All rights reserved.
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\pytidal
DisableProgramGroupPage=yes
; No administrator needed: it installs for the current user unless the person chooses otherwise.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=pytidal-setup-{#AppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\pytidal.exe
UninstallDisplayName=pytidal
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Close a running pytidal during an update instead of failing on its files.
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\pytidal"; Filename: "{app}\pytidal.exe"
Name: "{autodesktop}\pytidal"; Filename: "{app}\pytidal.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\pytidal.exe"; Description: "Start pytidal"; Flags: nowait postinstall skipifsilent

; Your songs live in Documents\pytidal, outside the install folder, so uninstalling never touches them.

[Code]
const
  WebView2Key = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function WebView2Installed: Boolean;
var
  Version: String;
begin
  Result := (RegQueryStringValue(HKLM32, WebView2Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0'))
         or (RegQueryStringValue(HKCU, WebView2Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (not WizardSilent) and (not WebView2Installed) then
    MsgBox('pytidal draws its window with Microsoft Edge WebView2, which this computer does not seem to have.' + #13#10 +
           'Install the "Evergreen Runtime" from https://developer.microsoft.com/microsoft-edge/webview2/ ' +
           'and then start pytidal.', mbInformation, MB_OK);
end;
