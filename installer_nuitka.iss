; XLVideo Windows 安装包脚本（Nuitka 版，Inno Setup 6）
; 编译方式：ISCC.exe installer_nuitka.iss
; 源目录：dist\XLVideo_Nuitka\（Nuitka --standalone 产物，平铺结构，无 _internal）
;
; 与 PyInstaller 版 installer.iss 的区别：
;   - AppId 不同：两个安装包视为不同程序，互不覆盖、互不误卸载。
;   - 默认安装目录不同：{userappdata}\XLVideo-Nuitka，可与 PyInstaller 版共存。
;   - 输出文件名不同：XLVideo_Nuitka_Setup.exe。

#define MyAppName "XLVideo"
#define MyAppVersion "1.0.1"
#define MyAppPublisher "XLVideo Team"
#define MyAppExeName "XLVideo.exe"
#define MyBuildName "XLVideo (Nuitka)"

[Setup]
AppId={{B7E4A2C9-3F81-4D62-8A15-9C6E7D0B3F58}
AppName={#MyBuildName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={userappdata}\XLVideo-Nuitka
DefaultGroupName={#MyBuildName}
OutputDir=.
OutputBaseFilename=XLVideo_Nuitka_Setup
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

[Files]
Source: "dist\XLVideo_Nuitka\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyBuildName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyBuildName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyBuildName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{userappdata}\Microsoft\Internet Explorer\Quick Launch\{#MyBuildName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: quicklaunchicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:RunApp}"; Flags: nowait postinstall skipifsilent

; 说明：卸载只会移除上面 [Files] 安装的程序文件；
; 用户在运行中生成的 downloads / logs / config.ini 等数据不会自动删除。
