; Instalador do Alryon para Windows (Inno Setup 6). Gerado automaticamente pelo GitHub Actions.
; Instala na pasta do usuário (não precisa de administrador), cria atalhos e abre o programa ao final.
#ifndef Versao
  #define Versao "1.0.0"
#endif

[Setup]
AppId={{6C1E4B9A-2F1D-4E4B-9C3A-7A1B2C3D4E5F}
AppName=Alryon Análises Empresariais
AppVersion={#Versao}
AppPublisher=Alryon
DefaultDirName={localappdata}\Programs\Alryon
DefaultGroupName=Alryon
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\saida
OutputBaseFilename=Alryon-Instalador
SetupIconFile=alryon.ico
UninstallDisplayIcon={app}\Alryon.exe
Compression=lzma2/max
SolidCompression=yes
CloseApplications=force
RestartApplications=no
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "ptbr"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar um atalho na Área de Trabalho"; GroupDescription: "Atalhos:"

[Files]
Source: "..\dist\Alryon\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Alryon"; Filename: "{app}\Alryon.exe"; IconFilename: "{app}\Alryon.exe"
Name: "{group}\Desinstalar o Alryon"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Alryon"; Filename: "{app}\Alryon.exe"; IconFilename: "{app}\Alryon.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Alryon.exe"; Description: "Abrir o Alryon agora"; Flags: nowait postinstall skipifsilent

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Codigo: Integer;
begin
  { fecha o Alryon que estiver aberto, para a versão nova substituir a antiga }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM Alryon.exe', '', SW_HIDE, ewWaitUntilTerminated, Codigo);
  Result := '';
end;

[Messages]
ptbr.FinishedLabel=O Alryon foi instalado. Para usar, clique duas vezes no atalho "Alryon" na Área de Trabalho: uma janela preta vai abrir (deixe-a aberta) e o programa aparece no seu navegador. Seus dados ficam guardados na sua pasta de usuário e são mantidos mesmo se você desinstalar.
