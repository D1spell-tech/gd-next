#ifndef AppVersion
  #define AppVersion "0.8.0"
#endif

#define AppName "GD Next"
#define AppPublisher "D1spell-tech"
#define AppExeName "gd-next-ui.exe"

[Setup]
AppId={{E652F31D-C6B8-45EA-A5AD-76FE25A02D23}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL=https://github.com/D1spell-tech/gd-next
AppSupportURL=https://github.com/D1spell-tech/gd-next/issues
AppUpdatesURL=https://github.com/D1spell-tech/gd-next/releases
DefaultDirName={localappdata}\Programs\GD Next
DefaultGroupName=GD Next
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputDir=..\output
OutputBaseFilename=GD-Next-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExeName}
CloseApplications=yes
RestartApplications=no
VersionInfoCompany={#AppPublisher}
VersionInfoDescription=Geometry Dash profile analyzer and adaptive level recommender
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
VersionInfoVersion={#AppVersion}

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "..\package\windows\gd-next-ui.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\package\windows\gdnext-core.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\GD Next"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\GD Next"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch GD Next"; WorkingDir: "{app}"; Flags: postinstall nowait skipifsilent
Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Flags: nowait; Check: WizardSilent
