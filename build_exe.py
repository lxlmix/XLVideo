# -*- coding: utf-8 -*-
"""XLVideo Windows 绿色版一键构建脚本。

用法：
    <venv-python> build_exe.py

流程：
    1. PyInstaller 按 XLVideo.spec 构建 onedir 产物到 dist/XLVideo/
    2. 把外部工具复制到 exe 同级的 tools/（yt-dlp / N_m3u8DL-RE / ffmpeg / ffprobe）
    3. 清理本次验证生成的临时文件（config.ini / downloads / logs）

说明：
    工具目录必须是 exe 同级 tools/，因为 xlvideo.tool_paths.app_dir()
    在 frozen 环境下返回 exe 所在目录，而不是 _internal。
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / 'dist' / 'XLVideo'
TOOLS_DST = DIST / 'tools'

# 外部工具来源：优先项目 tools/，其次本机已知路径（仅用于本机构建填充）
TOOL_SOURCES = {
    'yt-dlp.exe': [
        ROOT / 'tools' / 'yt-dlp.exe',
        Path(r'C:\Users\xiao\.workbuddy\binaries\python\envs\default\Scripts\yt-dlp.exe'),
    ],
    'N_m3u8DL-RE.exe': [
        ROOT / 'tools' / 'N_m3u8DL-RE.exe',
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
    """把旧的 dist/XLVideo 改名归档，避免 PyInstaller 触发批量删除安全策略。

    归档目录保留给用户手动清理；下次构建会再生成一个新时间戳目录。
    """
    if not DIST.exists():
        return
    import time
    backup = DIST.with_name(f'{DIST.name}_old_{int(time.time())}')
    DIST.rename(backup)
    print(f'  旧产物已归档: {backup.name}', flush=True)


def run_pyinstaller() -> None:
    archive_old_dist()
    cmd = [sys.executable, '-m', 'PyInstaller', 'XLVideo.spec', '--noconfirm']
    print('[1/3] 执行:', ' '.join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def copy_tools() -> None:
    print('[2/3] 复制外部工具到:', TOOLS_DST, flush=True)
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
    print('[3/3] 清理验证临时文件', flush=True)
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
    run_pyinstaller()
    copy_tools()
    cleanup()
    exe = DIST / 'XLVideo.exe'
    print('\n构建完成:', exe if exe.is_file() else 'exe 缺失，请检查构建日志')


if __name__ == '__main__':
    main()
