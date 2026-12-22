; Sightline Single All-in-One Windows 10/11 Installer (Inno Setup 6)
; Compiles dist\Sightline\* + setup_runtime.ps1 into one SightlineSetup.exe

#define MyAppName "Sightline"
#define MyAppVersion "0.1.4"
#define MyAppPublisher "Sightline"
#define MyAppURL "https://github.com/colin515/Sightline"
#define MyAppExeName "Sightline.exe"

[Setup]
AppId={{8E9E472D-9D1C-4B29-9A0E-73A0E2E5C642}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={localappdata}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=output
OutputBaseFilename=SightlineSetup
SetupIconFile=assets\sightline.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
AppMutex=Local\Sightline_SingleInstance_Mutex
LicenseFile=..\LICENSE

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "startup"; Description: "Start Sightline automatically when Windows starts"; GroupDescription: "Startup:"
Name: "setup_runtime"; Description: "Install & configure Ollama, 8 GB VRAM settings, qwen3.5:9b, and Whisper small voice model (recommended)"; GroupDescription: "Local AI Runtime:"

[Files]
Source: "..\dist\Sightline\*"; DestDir: "{app}"; Excludes: "install-doctor.json,runtime-setup.log"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "setup_runtime.ps1"; DestDir: "{app}\installer"; Flags: ignoreversion
Source: "assets\sightline.ico"; DestDir: "{app}\assets"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\sightline.ico"
Name: "{group}\{#MyAppName} Diagnostics (Doctor)"; Filename: "cmd.exe"; Parameters: "/k """"{app}\SightlineCLI.exe"" doctor"""; IconFilename: "{app}\assets\sightline.ico"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\sightline.ico"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Sightline"; ValueData: """{app}\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\runtime-setup.log"
Type: files; Name: "{app}\install-doctor.json"

[Code]
var
  RuntimeFailed: Boolean;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('setup_runtime') then
  begin
    WizardForm.StatusLabel.Caption := 'Setting up Ollama, qwen3.5:9b and Whisper voice models...';
    RuntimeFailed := not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
      ExpandConstant('-NoProfile -ExecutionPolicy Bypass -File "{app}\installer\setup_runtime.ps1" -InstallDir "{app}"'),
      '', SW_SHOW, ewWaitUntilTerminated, ResultCode);
    RuntimeFailed := RuntimeFailed or (ResultCode <> 0);
    if RuntimeFailed then
    begin
      Log(Format('Runtime setup failed with code %d', [ResultCode]));
      SuppressibleMsgBox('Sightline is installed but local AI setup failed. Retry in Diagnostics.',
                         mbError, MB_OK, IDOK);
    end;
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  Result := 0;
  if RuntimeFailed then Result := 10;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ModelsDir: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    ModelsDir := ExpandConstant('{localappdata}\Sightline\models');
    if (not UninstallSilent) and DirExists(ModelsDir) then
    begin
      if MsgBox('Do you also want to remove Sightline''s downloaded local speech models (~670 MB)?' + #13#10 +
                '(Ollama and qwen3.5:9b will be left untouched unless you uninstall Ollama separately.)',
                mbConfirmation, MB_YESNO) = IDYES then
      begin
        DelTree(ModelsDir, True, True, True);
      end;
    end;
  end;
end;
