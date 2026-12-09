# -*- coding: utf-8 -*-
"""XLVideo Windows 绿色版一键构建脚本（Nuitka 版）。

用法：
    <venv-python> build_nuitka.py

与 build_exe.py（PyInstaller 版）并存，产物输出到 dist/XLVideo_Nuitka/，
不覆盖 PyInstaller 版。

流程：
    1. Nuitka --standalone 编译 desktop_app.py（Python 源码编译为 C，反逆向更强、
       启动更快），产物在 _nuitka_build/XLVideo.dist/
    2. 复制外部工具到 exe 同级的 tools/（yt-dlp / N_m3u8DL-RE / ffmpeg / ffprobe）
    3. 把 XLVideo.dist 整体移到 dist/XLVideo_Nuitka/
    4. 清理验证临时文件（config.ini / downloads / logs）

说明：
    - 必须用含 PyQt6 的 venv 解释器运行。
    - Nuitka 首次编译会用 zig 编译器，耗时较长；后续有缓存会快很多。
    - 若在受限沙箱中运行，zig 读取标准库会被拦截，需在无沙箱环境执行。
    - 工具目录必须是 exe 同级 tools/：xlvideo.tool_paths.app_dir() 在打包
      （PyInstaller / Nuitka）下返回 exe 所在目录。
    - Nuitka 不使用 sys.frozen，源码已适配为同时识别 __compiled__。
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORK = ROOT / '_nuitka_build'
DIST = ROOT / 'dist' / 'XLVideo_Nuitka'
SRC_DIST = WORK / 'desktop_app.dist'   # Nuitka 按入口脚本名命名 dist 目录
TOOLS_DST = DIST / 'tools'

# 外部工具来源：优先项目 tools/，其次本机已知路径（仅用于本机构建填充）
TOOL_SOURCES = {
    'yt-dlp.exe': [
        ROOT / 'tools' / 'yt-dlp.exe',
        Path(r'C:\Users\xiao\.workbuddy\binaries\python\envs\default\Scripts\yt-dlp.exe'),
    ],
    'N_m3u8DL-RE.exe': [
        ROOT / 'tools' / 'N_m3u8DL-RE.exe',
        ROOT / '.workbuddy' / 'tmp' / 'nm3u8' / 'x' / 'N_m3u8DL-RE.exe',
    ],
    'ffmpeg.exe': [
        ROOT / 'tools' / 'ffmpeg.exe',
        Path(r'D:\softwares\ffmpeg\bin\ffmpeg.EXE'),
    ],
    'ffprobe.exe': [
        ROOT / 'tools' / 'ffprobe.exe',
        Path(r'D:\softwares\ffmpeg\bin\ffprobe.EXE'),
    ],
}


def archive_old_dist() -> None:
    """把旧产物改名归档，避免批量删除触发安全策略。"""
    if not DIST.exists():
        return
    backup = DIST.with_name(f'{DIST.name}_old_{int(time.time())}')
    DIST.rename(backup)
    print(f'  旧产物已归档: {backup.name}', flush=True)


def run_nuitka() -> None:
    archive_old_dist()
    cmd = [
        sys.executable, '-m', 'nuitka',
        '--standalone',
        '--enable-plugin=pyqt6',
        '--windows-console-mode=disable',      # 不创建控制台，彻底消除黑窗口
        '--windows-icon-from-ico=app.ico',
        '--output-filename=XLVideo.exe',
        f'--output-dir={WORK}',
        '--lto=no',                             # 关闭 LTO，显著加快 zig 链接
        '--assume-yes-for-downloads',
        # 打包数据文件到 exe 同级目录
        '--include-data-files=app.ico=app.ico',
        '--include-data-files=config.ini.example=config.ini.example',
        '--include-data-dir=templates=templates',
        '--include-data-dir=static=static',
        # 排除不需要的模块，减小体积和编译量
        '--nofollow-import-to=playwright',
        '--nofollow-import-to=pytest',
        '--nofollow-import-to=tkinter',
        '--nofollow-import-to=matplotlib',
        '--nofollow-import-to=numpy',
        '--nofollow-import-to=pandas',
        '--nofollow-import-to=scipy',
        'desktop_app.py',
    ]
    print('[1/3] 执行 Nuitka 编译（首次较慢，请耐心）:', flush=True)
    print('  ' + ' '.join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def move_dist() -> None:
    print('[2/3] 移动产物到:', DIST, flush=True)
    if not SRC_DIST.is_dir():
        raise FileNotFoundError(f'Nuitka 产物不存在: {SRC_DIST}')
    DIST.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(SRC_DIST), str(DIST))


def copy_tools() -> None:
    print('[3/3] 复制外部工具到:', TOOLS_DST, flush=True)
    TOOLS_DST.mkdir(parents=True, exist_ok=True)
    for name, candidates in TOOL_SOURCES.items():
        src = next((p for p in candidates if p.is_file()), None)
        if src is None:
            print(f'  [跳过] {name}: 未找到来源（可运行时按需下载）')
            continue
        dst = TOOLS_DST / name
        shutil.copy2(src, dst)
        print(f'  [OK] {name} <- {src}')


def cleanup() -> None:
    for name in ('config.ini',):
        p = DIST / name
        if p.exists():
            p.unlink()
            print(f'  删除 {name}')
    for name in ('downloads', 'logs'):
        p = DIST / name
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
            print(f'  删除 {name}/')


def main() -> None:
    run_nuitka()
    move_dist()
    copy_tools()
    cleanup()
    exe = DIST / 'XLVideo.exe'
    print('\n构建完成:', exe if exe.is_file() else 'exe 缺失，请检查构建日志')


if __name__ == '__main__':
    main()
