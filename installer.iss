; XLVideo Windows 安装包脚本（Inno Setup 6）
; 编译方式：ISCC.exe installer.iss
; 说明：默认安装到当前用户AppData目录，避免 Program Files 无写权限导致配置/下载失败。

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
OutputBaseFilename=XLVideo_Setup
SetupIconFile=app.ico
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64
WizardStyle=modern
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
; 使用 Inno Setup 自带的默认语言包（English）。
; 如需中文安装向导：从 https://jrsoftware.org/ishelp/index.php?topic=translations
; 下载 ChineseSimplified.isl 放到 Inno Setup 的 Languages 目录后，
; 改为：Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
english.DesktopIcon=Create desktop shortcut
english.QuickLaunchIcon=Create Quick Launch shortcut
english.RunApp=Run XLVideo now

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIcon}"; GroupDescription: "Additional tasks:"
Name: "quicklaunchicon"; Description: "{cm:QuickLaunchIcon}"; GroupDescription: "Additional tasks:"; Flags: unchecked

[Files]
Source: "dist\XLVideo\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{userappdata}\Microsoft\Internet Explorer\Quick Launch\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: quicklaunchicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:RunApp}"; Flags: nowait postinstall skipifsilent

; 说明：卸载只会移除上面 [Files] 安装的程序文件；
; 用户在运行中生成的 downloads / logs / config.ini 等数据不会自动删除。
