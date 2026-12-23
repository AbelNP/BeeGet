; BeeGet installer. Built by build.py, which passes the version number.
#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6F0C7B52-9B0E-4C57-A1B8-3E5D0B8E7A41}
AppName=BeeGet
AppVersion={#Version}
AppPublisher=BeeGet contributors
AppMutex=BeeGetRunning
DefaultDirName={autopf}\BeeGet
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=dist
OutputBaseFilename=BeeGet-{#Version}-setup
SetupIconFile=app.ico
UninstallDisplayIcon={app}\BeeGet.exe
LicenseFile=LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
#if FileExists(CompilerPath + "Languages\ChineseTraditional.isl")
Name: "zh"; MessagesFile: "compiler:Languages\ChineseTraditional.isl"
#else
; Older Inno Setup versions do not include it, so use the copy in this folder
Name: "zh"; MessagesFile: "ChineseTraditional.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Remove program files of the previous version. User data next to BeeGet.exe is kept
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\BeeGet\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\BeeGet"; Filename: "{app}\BeeGet.exe"
Name: "{autodesktop}\BeeGet"; Filename: "{app}\BeeGet.exe"; Tasks: desktopicon

[Registry]
; Created by the app itself (Options > Program); removed when uninstalling
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "BeeGet"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\BeeGet.exe"; Description: "{cm:LaunchProgram,BeeGet}"; Flags: nowait postinstall skipifsilent
