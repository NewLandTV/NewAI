[Setup]
AppId=NewLandTV.NewAI.Workbench
AppName=NewAI
AppVersion={#NewAIVersion}
AppPublisher=NewLandTV
DefaultDirName={localappdata}\Programs\NewAI
DefaultGroupName=NewAI
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
CloseApplications=yes
RestartApplications=no
SetupIconFile={#NewAIIcon}
UninstallDisplayIcon={app}\NewAI.exe
OutputDir={#NewAIOutput}
OutputBaseFilename=NewAI-v{#NewAIVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
Source: "{#NewAIBundle}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\NewAI"; Filename: "{app}\NewAI.exe"

[Run]
Filename: "{app}\NewAI.exe"; Description: "NewAI"; Flags: nowait postinstall skipifsilent
