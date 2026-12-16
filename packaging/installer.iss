[Setup]
AppId=GaojianWorkbench
AppName=Gaojian Workbench
AppVersion=0.1.0
DefaultDirName={localappdata}\Programs\Gaojian
DefaultGroupName=Gaojian
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=..\release
OutputBaseFilename=Gaojian-Setup-0.1.0
Compression=lzma2/fast
SolidCompression=yes
CloseApplications=yes
UninstallDisplayIcon={app}\Gaojian.exe

[Tasks]
Name: "daily"; Description: "Schedule daily account sync at 18:00 Beijing time"; Flags: unchecked

[Files]
Source: "..\build\bundle\Gaojian\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\restore.cmd"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Gaojian Workbench"; Filename: "{app}\Gaojian.exe"; Parameters: "serve --open"

[Run]
Filename: "{app}\Gaojian.exe"; Parameters: "schedule"; Tasks: daily; Flags: runhidden waituntilterminated
Filename: "{app}\Gaojian.exe"; Parameters: "serve --open"; Description: "Open Gaojian Workbench"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "{app}\Gaojian.exe"; Parameters: "schedule --remove"; Flags: runhidden
