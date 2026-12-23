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
DefaultDirName={commonpf64}\MuleHub
DefaultGroupName=MuleHub
UninstallDisplayIcon={app}\MuleHub.exe
SetupIconFile=..\mulehub.ico
PrivilegesRequired=admin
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
Name: "amuleconfig"; Description: "Configurar automáticamente la conexión local con aMule"

[Files]
Source: "..\dist\MuleHub\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\mulehub.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\MuleHub"; Filename: "{app}\MuleHub.exe"; IconFilename: "{app}\mulehub.ico"; AppUserModelID: "Coldrakes.MuleHub"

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

function RegisteredAMuleBin(RootKey: Integer): String;
var
  Location: String;
begin
  Result := '';
  if RegQueryStringValue(RootKey, MuleUninstallKey, 'InstallLocation', Location) then
    if FileExists(AddBackslash(Location) + 'bin\amule.exe') then
      Result := AddBackslash(Location) + 'bin';
end;

function AMuleBinDirectory: String;
begin
  Result := RegisteredAMuleBin(HKLM64);
  if Result = '' then
    Result := RegisteredAMuleBin(HKLM32);
  if Result = '' then
    Result := RegisteredAMuleBin(HKCU);
  if (Result = '') and FileExists(ExpandConstant('{commonpf64}\aMule\bin\amule.exe')) then
    Result := ExpandConstant('{commonpf64}\aMule\bin');
  if (Result = '') and FileExists(ExpandConstant('{commonpf32}\aMule\bin\amule.exe')) then
    Result := ExpandConstant('{commonpf32}\aMule\bin');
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
    if not ShellExec('', ExpandConstant('{tmp}\{#MuleSetup}'), '/S', '',
      SW_SHOWNORMAL, ewWaitUntilTerminated, ResultCode) then
      Result := 'No se pudo abrir el instalador oficial de aMule.'
    else if (ResultCode <> 0) or not HasAMule then
      Result := 'No se completó la instalación de aMule. Puedes volver atrás y desmarcar esa opción.';
  except
    Result := 'No se pudo descargar o verificar aMule. ' + GetExceptionMessage;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  BinDirectory, Command, MessageText: String;
  ResultCode: Integer;
begin
  if (CurStep <> ssPostInstall) or not WizardIsTaskSelected('amuleconfig') then
    Exit;
  BinDirectory := AMuleBinDirectory;
  if BinDirectory = '' then
    Exit;
  WizardForm.StatusLabel.Caption := 'Configurando la conexión local con aMule…';
  Command := '--configure-amule';
  if WizardSilent then
    Command := '--configure-amule-silent';
  repeat
    ResultCode := 5;
    try
      if not ExecAsOriginalUser(ExpandConstant('{app}\MuleHub.exe'),
        Command + ' "' + BinDirectory + '"', ExpandConstant('{app}'),
        SW_SHOWNORMAL, ewWaitUntilTerminated, ResultCode) then
        ResultCode := 5;
    except
      ResultCode := 5;
    end;
    Log('Resultado de la configuración de aMule: ' + IntToStr(ResultCode));
    if (ResultCode <> 2) or WizardSilent then
      Break;
    if MsgBox('Cierra aMule para poder activar la configuración de su API y pulsa Reintentar.',
      mbInformation, MB_RETRYCANCEL) <> IDRETRY then
      Exit;
  until False;
  case ResultCode of
    0, 8: Exit;
    3: MessageText := 'No se pudo validar la contraseña de administrador de aMule. Puedes introducirla en Ajustes de MuleHub.';
    4: MessageText := 'La instalación de aMule no incluye amuleapi. Instala una versión que lo incluya.';
    6: MessageText := 'Se ha detectado una configuración personalizada de aMule o MuleHub. Introduce los datos de conexión en Ajustes de MuleHub.';
    7: MessageText := 'No se pudo verificar la conexión local. Comprueba que aMule haya terminado de arrancar y que el puerto de su API esté disponible.';
  else
    MessageText := 'No se pudo completar la configuración de aMule. Puedes configurar la conexión en Ajustes de MuleHub.';
  end;
  if not WizardSilent then
    MsgBox(MessageText, mbInformation, MB_OK);
end;
