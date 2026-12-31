; Markdown 阅读器（MdViewer）Windows 安装脚本
; 编译：ISCC.exe /DMyAppVersion=0.6.0 /DSourceDir=... MdViewer.iss
;
; 安装位置：%LOCALAPPDATA%\Programs\MdViewer（当前用户免 UAC 安装，静默升级零打扰）
; 开始菜单与卸载列表显示中文名「Markdown 阅读器」，目录名统一用 ASCII 的 MdViewer。

#ifndef MyAppVersion
  #define MyAppVersion "0.9.14"
#endif

#ifndef SourceDir
  #define SourceDir "..\..\dist\stage"
#endif

#ifndef OutputDirPath
  #define OutputDirPath "..\..\..\dist"
#endif

#define MyAppName "Markdown 阅读器"
#define MyAppFullName "Markdown 阅读器"
#define MyAppPublisher "zhend"
#define MyAppExeName "MdViewer.exe"
#define MyAppMdProgId "MdViewer.md"
#define MyAppEpubProgId "MdViewer.epub"
#define MyAppDir "MdViewer"

[Setup]
; AppId 决定升级覆盖关系，升级时必须保持不变
AppId={{9E5C7B21-6C4E-4B18-8E5D-2F49A7B2C110}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppFullName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppDir}
DefaultGroupName={#MyAppFullName}
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppFullName}
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppFullName} 安装程序
VersionInfoProductName={#MyAppFullName}
VersionInfoProductVersion={#MyAppVersion}
OutputDir={#OutputDirPath}
OutputBaseFilename=MdViewer-Setup-{#MyAppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
SetupIconFile=..\app.ico
WizardStyle=modern includetitlebar
; 当前用户安装：无需管理员弹窗，升级体验丝滑
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 升级时若程序正在运行，自动关闭再覆盖安装
CloseApplications=yes
CloseApplicationsFilter=MdViewer.exe
RestartApplications=no
ChangesAssociations=yes
DisableDirPage=yes
DisableReadyPage=yes
DisableProgramGroupPage=yes
MinVersion=10.0

[Languages]
Name: "chinesesimplified"; MessagesFile: "tools\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"; GroupDescription: "附加任务:"
Name: "associate"; Description: "关联 .md 与 .epub 文档（双击即用本阅读器打开）"; GroupDescription: "附加任务:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autodesktop}\{#MyAppFullName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{group}\{#MyAppFullName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppFullName}"; Filename: "{uninstallexe}"

; 文件类型关联：
;   - ProgID 始终注册（供 Windows「默认应用」和右键打开方式引用）
;   - 勾选关联任务时写入扩展名默认指向，并登记 OpenWithProgids 与 RegisteredApplications
[Registry]
; Markdown ProgID
Root: HKA; Subkey: "Software\Classes\{#MyAppMdProgId}"; ValueType: string; ValueName: ""; ValueData: "Markdown 文档"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\{#MyAppMdProgId}\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"",0"
Root: HKA; Subkey: "Software\Classes\{#MyAppMdProgId}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""
Root: HKA; Subkey: "Software\Classes\{#MyAppMdProgId}\shell\open"; ValueType: string; ValueName: "Icon"; ValueData: """{app}\{#MyAppExeName}"",0"
Root: HKA; Subkey: "Software\Classes\{#MyAppMdProgId}\Application"; ValueType: string; ValueName: "ApplicationName"; ValueData: "{#MyAppFullName}"
Root: HKA; Subkey: "Software\Classes\{#MyAppMdProgId}\Application"; ValueType: string; ValueName: "ApplicationIcon"; ValueData: """{app}\{#MyAppExeName}"",0"

; EPUB ProgID
Root: HKA; Subkey: "Software\Classes\{#MyAppEpubProgId}"; ValueType: string; ValueName: ""; ValueData: "EPUB 电子书"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\{#MyAppEpubProgId}\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"",0"
Root: HKA; Subkey: "Software\Classes\{#MyAppEpubProgId}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""
Root: HKA; Subkey: "Software\Classes\{#MyAppEpubProgId}\shell\open"; ValueType: string; ValueName: "Icon"; ValueData: """{app}\{#MyAppExeName}"",0"
Root: HKA; Subkey: "Software\Classes\{#MyAppEpubProgId}\Application"; ValueType: string; ValueName: "ApplicationName"; ValueData: "{#MyAppFullName}"
Root: HKA; Subkey: "Software\Classes\{#MyAppEpubProgId}\Application"; ValueType: string; ValueName: "ApplicationIcon"; ValueData: """{app}\{#MyAppExeName}"",0"

; 扩展名关联（.md / .markdown / .mdown / .epub）
Root: HKA; Subkey: "Software\Classes\.md";       ValueType: string; ValueName: "";             ValueData: "{#MyAppMdProgId}";   Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.md";       ValueType: string; ValueName: "Content Type"; ValueData: "text/markdown";      Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.md";       ValueType: string; ValueName: "PerceivedType";ValueData: "text";               Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.md\OpenWithProgids";       ValueType: string; ValueName: "{#MyAppMdProgId}";   ValueData: ""; Flags: uninsdeletevalue

Root: HKA; Subkey: "Software\Classes\.markdown"; ValueType: string; ValueName: "";             ValueData: "{#MyAppMdProgId}";   Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.markdown"; ValueType: string; ValueName: "Content Type"; ValueData: "text/markdown";      Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.markdown\OpenWithProgids"; ValueType: string; ValueName: "{#MyAppMdProgId}";   ValueData: ""; Flags: uninsdeletevalue

Root: HKA; Subkey: "Software\Classes\.mdown";    ValueType: string; ValueName: "";             ValueData: "{#MyAppMdProgId}";   Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.mdown";    ValueType: string; ValueName: "Content Type"; ValueData: "text/markdown";      Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.mdown\OpenWithProgids";    ValueType: string; ValueName: "{#MyAppMdProgId}";   ValueData: ""; Flags: uninsdeletevalue

Root: HKA; Subkey: "Software\Classes\.epub";     ValueType: string; ValueName: "";             ValueData: "{#MyAppEpubProgId}"; Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.epub";     ValueType: string; ValueName: "Content Type"; ValueData: "application/epub+zip"; Flags: uninsdeletevalue; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.epub\OpenWithProgids";     ValueType: string; ValueName: "{#MyAppEpubProgId}"; ValueData: ""; Flags: uninsdeletevalue

; 注册到 Windows「设置 → 默认应用」候选列表
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "MdViewer"; ValueData: "Software\MdViewer\Capabilities"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\MdViewer\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "{#MyAppFullName}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\MdViewer\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "轻量本地 Markdown 与 EPUB 阅读编辑器"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\MdViewer\Capabilities\FileAssociations"; ValueType: string; ValueName: ".md";       ValueData: "{#MyAppMdProgId}";   Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\MdViewer\Capabilities\FileAssociations"; ValueType: string; ValueName: ".markdown"; ValueData: "{#MyAppMdProgId}";   Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\MdViewer\Capabilities\FileAssociations"; ValueType: string; ValueName: ".mdown";    ValueData: "{#MyAppMdProgId}";   Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\MdViewer\Capabilities\FileAssociations"; ValueType: string; ValueName: ".epub";     ValueData: "{#MyAppEpubProgId}"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即运行 {#MyAppFullName}"; Flags: nowait postinstall skipifsilent

[Code]
procedure InitializeWizard;
begin
  WizardForm.Font.Name := 'Microsoft YaHei UI';
  WizardForm.Font.Size := 9;

  WizardForm.WelcomeLabel1.Font.Name := 'Microsoft YaHei UI';
  WizardForm.WelcomeLabel1.Font.Size := 13;
  WizardForm.WelcomeLabel1.Font.Style := [fsBold];
  WizardForm.WelcomeLabel2.Font.Name := 'Microsoft YaHei UI';
  WizardForm.WelcomeLabel2.Font.Size := 9;

  WizardForm.PageNameLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.PageNameLabel.Font.Size := 11;
  WizardForm.PageNameLabel.Font.Style := [fsBold];
  WizardForm.PageDescriptionLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.PageDescriptionLabel.Font.Size := 9;

  WizardForm.FinishedHeadingLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.FinishedHeadingLabel.Font.Size := 13;
  WizardForm.FinishedHeadingLabel.Font.Style := [fsBold];
  WizardForm.FinishedLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.FinishedLabel.Font.Size := 9;

  WizardForm.TasksList.Font.Name := 'Microsoft YaHei UI';
  WizardForm.TasksList.Font.Size := 9;
  WizardForm.ReadyMemo.Font.Name := 'Microsoft YaHei UI';
  WizardForm.ReadyMemo.Font.Size := 9;
  WizardForm.StatusLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.StatusLabel.Font.Size := 9;
  WizardForm.FilenameLabel.Font.Name := 'Microsoft YaHei UI';
  WizardForm.FilenameLabel.Font.Size := 9;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  CfgDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    CfgDir := ExpandConstant('{userappdata}\MdViewer');
    if DirExists(CfgDir) then
    begin
      if SuppressibleMsgBox('是否同时删除阅读记录、批注、书签和设置？' + #13#10 +
                '（位置：' + CfgDir + '）', mbConfirmation, MB_YESNO, IDNO) = IDYES then
        DelTree(CfgDir, True, True, True);
    end;
  end;
end;
