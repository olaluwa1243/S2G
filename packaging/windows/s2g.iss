; Inno Setup script. Built by packaging\build_windows.ps1, which passes:
;   /DAppVersion=1.3.0  /DSourceDir=<dist\S2G>  /DOutDir=<dist>
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6B7D0C5E-2A1F-4F6B-9E57-5C2A8D3B1E90}
AppName=S2G
AppVersion={#AppVersion}
AppPublisher=Olayade Omobolarinwa
AppPublisherURL=https://github.com/olaluwa1243/S2G
AppSupportURL=https://github.com/olaluwa1243/S2G/issues
DefaultDirName={autopf}\S2G
DefaultGroupName=S2G
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DisableProgramGroupPage=yes
OutputDir={#OutDir}
OutputBaseFilename=S2G-{#AppVersion}-windows-x64-setup
SetupIconFile={#SourceDir}\S2G.ico
UninstallDisplayIcon={app}\S2G.ico
LicenseFile={#SourceDir}\LICENSE.txt
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\S2G"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m s2gui gui"; WorkingDir: "{%USERPROFILE}"; IconFilename: "{app}\S2G.ico"; Comment: "S2G: Script to GUI"
Name: "{autodesktop}\S2G"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m s2gui gui"; WorkingDir: "{%USERPROFILE}"; IconFilename: "{app}\S2G.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m s2gui gui"; WorkingDir: "{%USERPROFILE}"; Description: "Start S2G"; Flags: nowait postinstall skipifsilent
