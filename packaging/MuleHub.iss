#ifndef MuleHubVersion
  #error MuleHubVersion debe proporcionarse desde build-windows.ps1
#endif

#define MuleSetup "aMule-3.2.0-Windows-Setup-x64.exe"
#define MuleUrl "https://github.com/amule-org/amule/releases/download/3.2.0/" + MuleSetup
#define MuleSha256 "fef6a1f7914383360cb3f8c1b7d19163a2fe66fad1079bef067d6e7edf7ba667"

[Setup]
AppId={{6433C980-FE0C-4D56-8230-58D312F405BC}
AppName=MuleHub
AppVersion={#MuleHubVersion}
DefaultDirName={localappdata}\Programs\MuleHub
DefaultGroupName=MuleHub
UninstallDisplayIcon={app}\MuleHub.exe
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
CloseApplications=yes
RestartApplications=no
OutputDir=..\dist
OutputBaseFilename=MuleHub-{#MuleHubVersion}-Windows-x64-Setup
WizardStyle=modern
SolidCompression=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "amule"; Description: "Instalar aMule con su API e interfaz web"; Check: not HasAMule

[Files]
Source: "..\dist\MuleHub\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\MuleHub"; Filename: "{app}\MuleHub.exe"

[Run]
Filename: "{app}\MuleHub.exe"; Description: "Abrir MuleHub"; Flags: nowait postinstall skipifsilent

[Code]
const
  MuleUninstallKey = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\aMule';

function HasAMule: Boolean;
begin
  Result := RegKeyExists(HKLM64, MuleUninstallKey) or
    RegKeyExists(HKLM32, MuleUninstallKey) or RegKeyExists(HKCU, MuleUninstallKey) or
    FileExists(ExpandConstant('{commonpf64}\aMule\bin\amule.exe')) or
    FileExists(ExpandConstant('{commonpf32}\aMule\bin\amule.exe'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  if HasAMule or not WizardIsTaskSelected('amule') then
    Exit;

  try
    DownloadTemporaryFile('{#MuleUrl}', '{#MuleSetup}', '{#MuleSha256}', nil);
    if not ShellExec('', ExpandConstant('{tmp}\{#MuleSetup}'), '', '',
      SW_SHOWNORMAL, ewWaitUntilTerminated, ResultCode) then
      Result := 'No se pudo abrir el instalador oficial de aMule.'
    else if (ResultCode <> 0) or not HasAMule then
      Result := 'No se completó la instalación de aMule. Puedes volver atrás y desmarcar esa opción.';
  except
    Result := 'No se pudo descargar o verificar aMule. ' + GetExceptionMessage;
  end;
end;
