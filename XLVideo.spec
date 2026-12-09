# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（onedir 绿色版）。

构建命令（使用含 PyQt6 的 venv）：
    C:\\Users\\xiao\\.workbuddy\\binaries\\python\\envs\\default\\Scripts\\python.exe -m PyInstaller XLVideo.spec --noconfirm

产物：
    dist\\XLVideo\\XLVideo.exe   +   dist\\XLVideo\\_internal\\（运行库）
"""

block_cipher = None

a = Analysis(
    ['desktop_app.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        ('app.ico', '.'),
        ('config.ini.example', '.'),
        # 桌面端内嵌 WebView 会用到页面资源；一并带上，避免路径解析差异
        ('templates', 'templates'),
        ('static', 'static'),
        # 注意：外部工具（yt-dlp / N_m3u8DL-RE / ffmpeg）不要放 _internal。
        # tool_paths.app_dir() 在 frozen 下定位到 exe 同级的 tools/，
        # 由 build_exe.py 在构建后复制过去，保证换机器也能找到。
    ],
    hiddenimports=[
        'PyQt6.QtCore', 'PyQt6.QtGui', 'PyQt6.QtWidgets',
        'flask', 'flask_cors', 'waitress',
        'requests', 'yt_dlp',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'playwright', 'pytest', 'tkinter',
        'matplotlib', 'numpy', 'pandas', 'scipy',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='XLVideo',
    icon='app.ico',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX 对 PyQt6 DLL 偶有兼容问题，先关闭
    console=False,      # 桌面 GUI 不弹控制台
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='XLVideo',
)
