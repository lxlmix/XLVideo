; XLVideo Windows 安装包脚本（正式发行版，Inno Setup 6）
; 编译方式：ISCC.exe installer_nuitka.iss
; 源目录：dist\XLVideo_Nuitka\（Nuitka --standalone 产物，平铺结构，无 _internal）
;
; 说明：
;   - AppId 与 installer.iss（PyInstaller 版）一致，代表同一个应用，
;     旧版可直接覆盖升级，不会出现两个 XLVideo 并存。
;   - 默认安装到 {userappdata}\XLVideo，避免 Program Files 无写权限。

#define MyAppName "XLVideo"
#define MyAppVersion "1.0.1"
#define MyAppPublisher "XLVideo Team"
#define MyAppExeName "XLVideo.exe"

[Setup]
AppId={{8F3C1D5A-7B2E-4A19-9C63-2E5D8A1F4B70}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={userappdata}\{#MyAppName}
DefaultGroupName={#MyAppName}
OutputDir=.
OutputBaseFilename=XLVideo_Setup_{#MyAppVersion}_x64
SetupIconFile=app.ico
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
; 使用 Inno Setup 自带的默认语言包（English）。
; 如需中文安装向导：下载 ChineseSimplified.isl 放到 Inno Setup 的 Languages 目录后，
; 改为：Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
english.DesktopIcon=Create desktop shortcut
english.QuickLaunchIcon=Create Quick Launch shortcut
english.RunApp=Run XLVideo now

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIcon}"; GroupDescription: "Additional tasks:"
Name: "quicklaunchicon"; Description: "{cm:QuickLaunchIcon}"; GroupDescription: "Additional tasks:"; Flags: unchecked

[InstallDelete]
; 覆盖旧版（PyInstaller 构建）时清理其特有的 _internal 运行库目录，避免残留。
; 只删程序自身的运行库目录，不涉及 config.ini / downloads / logs 等用户数据。
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\XLVideo_Nuitka\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{userappdata}\Microsoft\Internet Explorer\Quick Launch\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: quicklaunchicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:RunApp}"; Flags: nowait postinstall skipifsilent

; 说明：卸载只会移除上面 [Files] 安装的程序文件；
; 用户在运行中生成的 downloads / logs / config.ini 等数据不会自动删除。
