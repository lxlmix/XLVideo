"""外部工具的目录解析与默认路径。

统一规则（桌面端与 Web/Docker 共用）：
- 自定义目录（config.ini [tools]）优先；
- 其次默认工具目录：Docker 取 XLVIDEO_TOOLS_DIR，桌面源码取项目根/tools，
  打包后取 exe 所在目录/tools；
- 再次旧配置里的单文件路径（兼容历史配置）；
- 最后回退系统 PATH，返回裸命令名。

只认标准文件名，避免在目录里模糊匹配到旧版本或同名程序。
"""
import os
import shutil
import subprocess
import sys
from typing import Optional, Tuple

from xlvideo.config import ConfigManager

# tool key -> (标准文件名, config.ini 目录键, 旧配置 section/key)
TOOL_SPECS = {
    'ffmpeg': ('ffmpeg', 'ffmpeg_dir', ('ffmpeg', 'ffmpeg_path')),
    'ffprobe': ('ffprobe', 'ffmpeg_dir', ('ffmpeg', 'ffmpeg_path')),
    'ytdlp': ('yt-dlp', 'ytdlp_dir', ('ytdlp', 'path')),
    'n_m3u8dl_re': ('N_m3u8DL-RE', 'n_m3u8dl_re_dir', ('n_m3u8dl_re', 'n_m3u8dl_re_path')),
}

_TOOLS_DIR_OVERRIDE = ''


def set_tools_dir(path: str) -> None:
    """覆盖默认工具目录（测试或桌面端显式指定时使用）。传空串恢复自动判断。"""
    global _TOOLS_DIR_OVERRIDE
    _TOOLS_DIR_OVERRIDE = os.path.abspath(os.path.expanduser(path)) if path else ''


def _is_packaged() -> bool:
    """是否打包运行：PyInstaller 设 sys.frozen，Nuitka 注入 __compiled__。"""
    return bool(getattr(sys, 'frozen', False)) or '__compiled__' in globals()


def project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def app_dir() -> str:
    """应用所在目录：打包后是 exe 目录，源码运行时是项目根。

    兼容 PyInstaller 与 Nuitka：
    - PyInstaller 设 sys.frozen=True，sys.executable 即主 exe；
    - Nuitka 不设 sys.frozen（注入 __compiled__），sys.executable 指向
      捆绑的 python.exe，真正的主 exe 在 sys.argv[0]。
    """
    if getattr(sys, 'frozen', False) and sys.executable:
        return os.path.dirname(os.path.abspath(sys.executable))
    if _is_packaged():
        if sys.argv and sys.argv[0]:
            return os.path.dirname(os.path.abspath(sys.argv[0]))
        if sys.executable:
            return os.path.dirname(os.path.abspath(sys.executable))
    return project_root()


def default_tools_dir() -> str:
    return os.path.join(app_dir(), 'tools')


def base_tools_dir() -> str:
    """默认工具目录：显式覆盖 > Docker 环境变量 > 应用同级 tools。"""
    if _TOOLS_DIR_OVERRIDE:
        return _TOOLS_DIR_OVERRIDE
    configured = os.getenv('XLVIDEO_TOOLS_DIR', '').strip()
    if configured:
        return os.path.abspath(os.path.expanduser(configured))
    return default_tools_dir()


def binary_filename(tool: str) -> str:
    name = TOOL_SPECS[tool][0]
    if os.name == 'nt' and not name.lower().endswith('.exe'):
        name += '.exe'
    return name


def bare_command(tool: str) -> str:
    return TOOL_SPECS[tool][0]


def _config(config: Optional[ConfigManager]) -> Optional[ConfigManager]:
    if config is not None:
        return config
    try:
        return ConfigManager()
    except Exception:
        return None


def configured_tool_dir(tool: str, config: Optional[ConfigManager] = None) -> str:
    """读取自定义目录，原样返回绝对路径（不判断是否存在）。"""
    cfg = _config(config)
    if cfg is None:
        return ''
    key = TOOL_SPECS[tool][1]
    raw = (cfg.get('tools', key, '') or '').strip()
    if not raw:
        return ''
    return os.path.abspath(os.path.expanduser(raw))


def _is_writable_dir(path: str) -> bool:
    return bool(path) and os.path.isdir(path) and os.access(path, os.W_OK)


def effective_tool_dir(tool: str, config: Optional[ConfigManager] = None) -> str:
    """下载/安装落点：自定义目录存在且可写则用它，否则用默认目录。

    自定义目录配置了但不存在或不可写（被删除、盘符变化、只读）时回退默认目录，
    状态层会通过 dir_status() 把这次回退明确告诉用户。
    """
    custom = configured_tool_dir(tool, config)
    if _is_writable_dir(custom):
        return custom
    return base_tools_dir()


def dir_status(tool: str, config: Optional[ConfigManager] = None) -> dict:
    """返回目录配置状态，供界面显示“是否发生回退”。"""
    custom = configured_tool_dir(tool, config)
    base = base_tools_dir()
    custom_exists = bool(custom) and os.path.isdir(custom)
    custom_writable = _is_writable_dir(custom)
    effective = custom if custom_writable else base
    return {
        'configured_dir': custom,
        'configured_exists': custom_exists,
        'configured_writable': custom_writable,
        'base_dir': base,
        'effective_dir': effective,
        'fell_back': bool(custom) and not custom_writable,
    }


def _legacy_path(tool: str, config: Optional[ConfigManager]) -> str:
    cfg = _config(config)
    if cfg is None:
        return ''
    section, key = TOOL_SPECS[tool][2]
    raw = (cfg.get(section, key, '') or '').strip()
    if not raw:
        return ''
    raw = os.path.abspath(os.path.expanduser(raw))
    if os.path.isfile(raw):
        return raw
    if os.path.isdir(raw):
        candidate = os.path.join(raw, binary_filename(tool))
        if os.path.isfile(candidate):
            return candidate
    return ''


def _is_executable(path: str) -> bool:
    return bool(path) and os.path.isfile(path) and os.access(path, os.X_OK)


def resolve_tool_info(
    tool: str, config: Optional[ConfigManager] = None,
) -> Tuple[str, str, str]:
    """解析工具，返回 (可执行路径或裸命令, 来源说明, 所在目录)。"""
    if tool not in TOOL_SPECS:
        raise KeyError('未知工具: %s' % tool)

    dir_state = dir_status(tool, config)
    for directory, source in (
        (dir_state['configured_dir'], '自定义目录'),
        (dir_state['base_dir'], '默认 tools 目录'),
    ):
        if not directory:
            continue
        candidate = os.path.join(directory, binary_filename(tool))
        if _is_executable(candidate):
            return candidate, source, directory

    legacy = _legacy_path(tool, config)
    if _is_executable(legacy):
        return legacy, '旧配置路径', os.path.dirname(legacy)

    if tool == 'ffprobe':
        ffmpeg_path, source, _ = resolve_tool_info('ffmpeg', config)
        if os.sep in ffmpeg_path or '/' in ffmpeg_path:
            sibling = os.path.join(os.path.dirname(ffmpeg_path), binary_filename('ffprobe'))
            if _is_executable(sibling):
                return sibling, source, os.path.dirname(sibling)

    bare = bare_command(tool)
    found = shutil.which(bare, path=build_child_env(config).get('PATH', ''))
    if found:
        return found, '系统 PATH', os.path.dirname(found)
    return bare, '系统 PATH', ''


def resolve_tool(tool: str, config: Optional[ConfigManager] = None) -> str:
    return resolve_tool_info(tool, config)[0]


def subprocess_kwargs() -> dict:
    """返回隐藏 Windows 控制台窗口所需的 subprocess 关键字参数。

    桌面端以 console=False 打包后仍是 GUI 进程，但它启动的 yt-dlp /
    ffmpeg / N_m3u8DL-RE 都是控制台程序，默认会弹出黑色 cmd 窗口。
    在 Windows 下用 CREATE_NO_WINDOW + STARTUPINFO 彻底隐藏；
    非 Windows 或源码控制台调试环境返回空字典，不影响行为。
    """
    if os.name != 'nt':
        return {}
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0  # SW_HIDE
    return {'creationflags': flags, 'startupinfo': startupinfo}


def build_child_env(config: Optional[ConfigManager] = None) -> dict:
    """构造子进程环境，把实际工具目录前置到 PATH。

    N_m3u8DL-RE 等外部程序只从 PATH 查找 ffmpeg；Docker 的 /app/tools 与
    桌面自定义目录都不在系统 PATH 中，必须显式注入。
    """
    env = os.environ.copy()
    cfg = _config(config)
    dirs = []
    for tool in ('ffmpeg', 'ytdlp', 'n_m3u8dl_re'):
        for directory in (
            configured_tool_dir(tool, cfg),
            effective_tool_dir(tool, cfg),
            base_tools_dir(),
        ):
            if directory and directory not in dirs and os.path.isdir(directory):
                dirs.append(directory)
        legacy = _legacy_path(tool, cfg)
        legacy_dir = os.path.dirname(legacy) if legacy else ''
        if legacy_dir and legacy_dir not in dirs:
            dirs.append(legacy_dir)

    path = env.get('PATH', '')
    prefix = os.pathsep.join(dirs)
    env['PATH'] = prefix + os.pathsep + path if prefix and path else (prefix or path)
    return env
