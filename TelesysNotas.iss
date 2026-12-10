; Script do Inno Setup para gerar o instalador Windows do Telesys Notas
; Compilar no Inno Setup Compiler (6.x) a partir da raiz do projeto após gerar dist\TelesysNotas\

#define MyAppName "Telesys Notas"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Telesys Tecnologia (Miquéias Teles)"
#define MyAppExeName "TelesysNotas.exe"
#define MyAppId "{{B7E4C9A1-4F2D-4E8B-9A3C-7D1E5F8A2C40}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; Instala para todos os usuários ou por usuário (se não tiver permissão de administrador)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Saída do instalador gerado
OutputDir=instalador
OutputBaseFilename=Instalador_TelesysNotas_{#MyAppVersion}
SetupIconFile=icons\logo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
; Máxima compressão para deixar o instalador o mais leve possível
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Empacota apenas os arquivos finais gerados pelo PyInstaller em dist\TelesysNotas\
Source: "dist\TelesysNotas\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\TelesysNotas\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\_internal\icons\logo.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\_internal\icons\logo.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Remove apenas arquivos temporários de execução dentro da pasta do programa (preserva o banco em %APPDATA%\TelesysNFSe)
Type: filesandordirs; Name: "{app}\_internal\__pycache__"
