; Reproducible per-user installer. Build with ISCC /DSourceDir=... /DOutputDir=...
#ifndef AppVersion
  #define AppVersion "1.6.1"
#endif
#ifndef SourceDir
  #error SourceDir must point to the verified PyInstaller onedir bundle.
#endif
#ifndef OutputDir
  #error OutputDir must point to the release directory.
#endif
#define AppName "乱码修复工具"
#define AppExe "乱码修复工具.exe"

[Setup]
AppId=MojibakeRepair
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName}
AppPublisher=MojibakeRepair
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
VersionInfoDescription={#AppName}安装程序
DefaultDirName={localappdata}\Programs\MojibakeRepair
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
OutputDir={#OutputDir}
OutputBaseFilename=MojibakeRepair-Setup-{#AppVersion}-x64
SetupIconFile=app.ico
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
WizardSizePercent=110
CloseApplications=yes
RestartApplications=no
DisableWelcomePage=no
DisableDirPage=no
ChangesAssociations=no
ChangesEnvironment=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式："; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\卸载{#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "运行{#AppName}"; Flags: nowait postinstall skipifsilent unchecked

; User data under {localappdata}\MojibakeRepair is intentionally not removed.
