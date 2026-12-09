"""
外部工具（ffmpeg / ffprobe）检测与运行时安装。

设计要点：
- Docker 镜像不再内置 ffmpeg，构建产物由用户在 Web 界面按需下载到持久化卷
  （由环境变量 XLVIDEO_TOOLS_DIR 指定，例如 /app/tools）。
- 桌面端未设置该环境变量，行为保持原样：从 config.ini 或系统 PATH 查找。
- 下载源按优先级尝试：用户在界面选择的镜像 → 三个默认加速地址 → 环境变量自定义镜像 → 官方源，
  任一候选失败（网络异常、HTTP 错误或 SHA256 不符）即自动切换下一个；全部失败才报错。
- 所有候选共用同一 SHA256 校验值；镜像地址仅替换 URL 前缀，不改变校验值。
- 安装过程在后台线程执行，状态保存在内存缓存；前端轮询只读缓存，不反复起子进程。
  下载支持取消：通过 threading.Event + 关闭当前 response 双重手段中断阻塞的流式读取。
- 支持 linux-x64（tar.xz）与 windows-x64（zip），固定同一个 autobuild 版本。
- 目录解析统一走 xlvideo.tool_paths：自定义目录 > 默认 tools > 旧配置路径 > PATH。
  桌面端不再需要把项目 tools 写死在模块状态里。
"""
import hashlib
import os
import platform
import re
import shutil
import subprocess
import tarfile
import threading
import time
import zipfile
from typing import Optional, Tuple

import requests

from xlvideo.config import ConfigManager
from xlvideo.logger import LogManager
from xlvideo.tool_paths import (
    base_tools_dir,
    binary_filename,
    build_child_env,
    dir_status,
    effective_tool_dir,
    resolve_tool,
    resolve_tool_info,
    set_tools_dir,
    subprocess_kwargs,
)

# FFmpeg-Builds GPL static：基于 n9.0.2 + 982 commits，固定 autobuild 而非 latest。
# libx264/libx265/libass/libmp3lame 静态链接；linux 构建要求 glibc >= 2.28。
_RELEASE_BASE = (
    'https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/'
    'autobuild-2026-11-26-12-56/'
)
FFMPEG_ASSETS = {
    'linux': {
        'url': _RELEASE_BASE + 'ffmpeg-n9.0.2-982-g836df4e858-linux64-gpl-9.0.tar.xz',
        'sha256': '82068bd0a5d5d7a5265fb2798e0ffb5d50b5664355fe42e1ee96cc00a10d8dfb',
        'archive': 'tar.xz',
        'suffix': '',
    },
    'windows': {
        'url': _RELEASE_BASE + 'ffmpeg-n9.0.2-982-g836df4e858-win64-gpl-9.0.zip',
        'sha256': '27996edde8b2d2a51239bad22251bfdfd44db143b54af804c2031fc780836f50',
        'archive': 'zip',
        'suffix': '.exe',
    },
}
# 兼容旧引用：默认资产仍是 linux 构建，实际下载按平台选择。
FFMPEG_URL = FFMPEG_ASSETS['linux']['url']
FFMPEG_SHA256 = FFMPEG_ASSETS['linux']['sha256']

# GitHub 加速前缀，按优先级排列。下载时逐个尝试，全部失败才回退官方地址。
# 每个前缀只作为 URL 前缀拼接，SHA256 校验值不变，内容不符即切换下一个源。
ACCELERATOR_PREFIXES = (
    'https://gh-proxy.com',
    'https://ghproxy.net',
    'https://ghp.ci',
)

# 状态：ready（可用）/ missing（未安装）/ downloading（安装中）/ error（安装失败）
# / cancelling（取消中）/ cancelled（已取消）/ unknown（未检测）
STATE_READY = 'ready'
STATE_MISSING = 'missing'
STATE_DOWNLOADING = 'downloading'
STATE_ERROR = 'error'
STATE_CANCELLING = 'cancelling'
STATE_CANCELLED = 'cancelled'
STATE_UNKNOWN = 'unknown'


class DownloadCancelled(Exception):
    """用户主动取消下载，区别于网络/校验失败，不触发重试"""


def get_tools_dir() -> str:
    """兼容旧调用：返回默认工具目录（自定义目录请用 tool_paths）。"""
    return base_tools_dir()


def _machine_is_x64() -> bool:
    return platform.machine().lower() in ('x86_64', 'amd64')


def _is_supported_platform() -> bool:
    """当前是否允许自动安装：linux-x64 与 windows-x64 的静态构建可用"""
    system = platform.system()
    return (system == 'Linux' or system == 'Windows') and _machine_is_x64()


def _current_asset() -> dict:
    """按当前平台选择固定版本的下载资产。"""
    if platform.system() == 'Windows' and _machine_is_x64():
        return FFMPEG_ASSETS['windows']
    return FFMPEG_ASSETS['linux']


def _short_version(line: str) -> str:
    """从 ``ffmpeg version 9.0.2-...`` 首行提取 9.0.2 这样的短版本号"""
    m = re.search(r'version\s+(\d+\.\d+(?:\.\d+)?)', line or '')
    return m.group(1) if m else '已检测到'


def _probe(path: str) -> Tuple[bool, str]:
    """执行 <tool> -version，返回 (是否可用, 版本首行)"""
    try:
        result = subprocess.run(
            [path, '-version'],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='ignore',
            timeout=8,
            **subprocess_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return False, ''
    if result.returncode != 0:
        return False, ''
    lines = [line.strip() for line in (result.stdout or '').splitlines() if line.strip()]
    return True, lines[0][:120] if lines else '已检测到'


class ToolsManager:
    """工具状态管理器（单例，线程安全）"""

    _instance = None
    _instance_lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialize()
        return cls._instance

    def _initialize(self):
        self._lock = threading.RLock()
        self.config = ConfigManager()
        self.mirror = os.getenv('XLVIDEO_FFMPEG_MIRROR', '').strip()
        self.logger = LogManager()
        # 取消机制：Event 供下载循环检查；response 引用供 cancel() 关闭以打断阻塞读取
        self._cancel_event = threading.Event()
        self._current_response = None
        self._selected_mirror = ''
        self._install_dir = ''
        self._state = {
            'status': STATE_UNKNOWN,
            'ffmpeg_available': False,
            'ffprobe_available': False,
            'version': '',
            'ffprobe_version': '',
            'progress': 0.0,
            'error': '',
            'source': '',  # 当前正在尝试的下载源域名
            'ffmpeg_path': '',
            'ffprobe_path': '',
            'resolved_source': '',
            'installed_in_dir': False,
            'configured_dir': '',
            'fell_back': False,
        }

    @property
    def tools_dir(self) -> str:
        """当前下载/安装落点：自定义目录存在则用它，否则默认 tools。"""
        return effective_tool_dir('ffmpeg', self.config)

    def _installed_in_dir(self) -> bool:
        directory = self.tools_dir
        if not directory:
            return False
        return all(
            os.path.isfile(os.path.join(directory, binary_filename(tool)))
            for tool in ('ffmpeg', 'ffprobe')
        )

    @property
    def can_install(self) -> bool:
        return bool(self.tools_dir) and _is_supported_platform()

    def _unsupported_reason(self) -> str:
        if not self.tools_dir:
            return '当前未配置工具目录，请手动安装 FFmpeg 并加入 PATH'
        if not _is_supported_platform():
            return (
                f'当前平台/架构不支持自动安装（仅支持 linux-x64 / windows-x64），'
                f'请手动把 ffmpeg 与 ffprobe 放入 {self.tools_dir}'
            )
        return ''

    def _set(self, **kwargs):
        with self._lock:
            self._state.update(kwargs)

    def _set_progress(self, progress: float):
        with self._lock:
            self._state['progress'] = max(0.0, min(100.0, float(progress)))

    def snapshot(self, verbose: bool = False) -> dict:
        """返回前端可读的状态快照（只读内存，不执行外部命令）

        verbose=False 保持 Web 端原有文案；桌面端传 True 追加实际路径与来源。
        """
        with self._lock:
            state = dict(self._state)
        state['can_install'] = self.can_install
        state['tools_dir'] = self.tools_dir or ''
        state['needs_install'] = not self._installed_in_dir()
        status = state['status']
        if status == STATE_READY:
            ffmpeg_ver = _short_version(state['version'])
            ffprobe_ver = _short_version(state.get('ffprobe_version', ''))
            state['message'] = f'FFmpeg 就绪 · ffmpeg {ffmpeg_ver} / ffprobe {ffprobe_ver}'
            if verbose:
                source = state.get('resolved_source') or '未知来源'
                lines = [
                    state['message'],
                    f'运行: {state.get("ffmpeg_path") or "ffmpeg"}（{source}）',
                ]
                if not state.get('installed_in_dir'):
                    lines.append(f'当前目录未安装: {self.tools_dir}')
                if state.get('fell_back'):
                    lines.append(
                        f'自定义目录不可用，已回退: {state.get("configured_dir") or ""}'
                    )
                state['message'] = '\n'.join(lines)
        elif status == STATE_DOWNLOADING:
            source = f'（{state["source"]}）' if state.get('source') else ''
            state['message'] = f'正在下载 FFmpeg{source}… {state["progress"]:.0f}%'
        elif status == STATE_CANCELLING:
            state['message'] = state.get('message') or '正在取消下载…'
        elif status == STATE_CANCELLED:
            state['message'] = '下载已取消，可重新选择镜像后下载'
        elif status == STATE_ERROR:
            state['message'] = f'FFmpeg 下载失败：{state["error"]}'
        elif status == STATE_MISSING:
            state['message'] = state['error'] or '未检测到 FFmpeg / ffprobe'
            if verbose:
                lines = [state['message'], f'当前目录: {self.tools_dir or "未配置"}']
                if state.get('fell_back'):
                    lines.append(
                        f'自定义目录不可用，已回退: {state.get("configured_dir") or ""}'
                    )
                state['message'] = '\n'.join(lines)
        else:
            state['message'] = '正在检测 FFmpeg…'
        return state

    def detect(self) -> dict:
        """检测 ffmpeg / ffprobe 是否可用（页面加载、手动重新检测、安装完成后调用）"""
        ffmpeg_path, source, _ = resolve_tool_info('ffmpeg', self.config)
        ffprobe_path, _, _ = resolve_tool_info('ffprobe', self.config)
        ffmpeg_ok, version = _probe(ffmpeg_path)
        ffprobe_ok, ffprobe_version = _probe(ffprobe_path)
        dir_state = dir_status('ffmpeg', self.config)
        installed_in_dir = self._installed_in_dir()

        with self._lock:
            if self._state['status'] == STATE_DOWNLOADING:
                # 安装过程中不覆盖 downloading 状态
                self._state['ffmpeg_available'] = ffmpeg_ok
                self._state['ffprobe_available'] = ffprobe_ok
                return self.snapshot()

            common = {
                'ffmpeg_path': '' if ffmpeg_path == 'ffmpeg' else ffmpeg_path,
                'ffprobe_path': '' if ffprobe_path == 'ffprobe' else ffprobe_path,
                'resolved_source': source,
                'installed_in_dir': installed_in_dir,
                'configured_dir': dir_state['configured_dir'],
                'fell_back': dir_state['fell_back'],
            }
            if ffmpeg_ok and ffprobe_ok:
                self._state.update(
                    status=STATE_READY,
                    ffmpeg_available=True,
                    ffprobe_available=True,
                    version=version,
                    ffprobe_version=ffprobe_version,
                    error='',
                    progress=100.0,
                    **common,
                )
            else:
                missing = []
                if not ffmpeg_ok:
                    missing.append('ffmpeg')
                if not ffprobe_ok:
                    missing.append('ffprobe')
                self._state.update(
                    status=STATE_MISSING,
                    ffmpeg_available=ffmpeg_ok,
                    ffprobe_available=ffprobe_ok,
                    version='',
                    ffprobe_version='',
                    error=f'未检测到 {" 和 ".join(missing)}，部分功能不可用',
                    progress=0.0,
                    **common,
                )
        return self.snapshot()

    def install(self, mirror: str = '') -> dict:
        """发起安装：同一时间只允许一个下载任务，重复点击返回当前进度。

        Args:
            mirror: 用户在界面选择的镜像前缀。非空时作为**唯一来源**（不回退其他源），
                    便于用户自行控制；留空则走默认多候选回退列表。
        """
        with self._lock:
            if self._state['status'] in (STATE_DOWNLOADING, STATE_CANCELLING):
                return self.snapshot()
            reason = self._unsupported_reason()
            if reason:
                self._state.update(status=STATE_ERROR, error=reason, progress=0.0)
                return self.snapshot()
            # 固定本次下载落点，避免下载中途目录配置变化导致文件分散
            self._install_dir = self.tools_dir
            # 新一轮下载：重置取消信号，记录本次用户选择的镜像
            self._cancel_event.clear()
            self._current_response = None
            self._selected_mirror = (mirror or '').strip().rstrip('/')
            self._state.update(
                status=STATE_DOWNLOADING,
                error='',
                progress=0.0,
                version='',
                ffprobe_version='',
                source='',
            )

        threading.Thread(target=self._do_install, daemon=True, name='ffmpeg-installer').start()
        return self.snapshot()

    def cancel(self) -> dict:
        """取消正在进行的下载：置取消信号并关闭当前 response 打断阻塞读取"""
        with self._lock:
            if self._state['status'] != STATE_DOWNLOADING:
                return self.snapshot()
            self._cancel_event.set()
            self._state.update(status=STATE_CANCELLING, message='正在取消下载…')
            response = self._current_response
        self.logger.info('[下载] 收到取消请求，正在中断下载')
        if response is not None:
            try:
                response.close()
            except Exception as exc:
                self.logger.warning(f'[下载] 关闭响应流失败: {exc}')
        return self.snapshot()

    def _build_candidate_urls(self):
        """构造下载候选列表。

        - 用户显式选择镜像：仅该镜像一个来源，失败即报错，不自动换源（尊重用户选择）。
        - 未选择：三加速地址 → 环境变量自定义镜像 → 官方源，失败逐个切换。
        """
        asset_url = _current_asset()['url']
        if getattr(self, '_selected_mirror', ''):
            self.logger.info(f'[下载源] 使用用户指定镜像: {self._selected_mirror}')
            return [self._selected_mirror + '/' + asset_url]
        candidates = []
        for prefix in ACCELERATOR_PREFIXES:
            candidates.append(prefix.rstrip('/') + '/' + asset_url)
        if self.mirror:
            candidates.append(self.mirror.rstrip('/') + '/' + asset_url)
        candidates.append(asset_url)
        return candidates

    @staticmethod
    def _source_name(url: str) -> str:
        """从 URL 提取域名用于状态展示"""
        parts = url.split('/')
        return parts[2] if len(parts) > 2 else url

    def _download_one(self, url: str, tmp_path: str) -> None:
        """单候选下载 + SHA256 校验；任何异常向上抛出以触发下一候选重试。

        日志按「阶段 + 耗时 + 已收字节」记录，便于定位切换源时具体卡在哪一步：
        连接 → 响应头 → 数据接收（每 25% 一个里程碑）→ SHA256 校验。
        """
        source = self._source_name(url)
        phase = '连接'
        started = time.monotonic()
        downloaded = 0
        total = 0
        try:
            if self._cancel_event.is_set():
                raise DownloadCancelled('下载已取消')
            self.logger.info(f'[下载:{source}] 开始连接 {url}')
            response = requests.get(url, stream=True, timeout=(10, 60))
            with self._lock:
                self._current_response = response
            # 连接返回后再次检查：cancel() 可能恰好在阻塞期间发生
            if self._cancel_event.is_set():
                raise DownloadCancelled('下载已取消')

            phase = '响应头'
            response.raise_for_status()
            total = int(response.headers.get('Content-Length') or 0)
            self.logger.info(
                f'[下载:{source}] 响应头就绪，耗时 {time.monotonic() - started:.1f}s，'
                f'Content-Length={total or "未知"}'
            )

            phase = '数据接收'
            digest = hashlib.sha256()
            next_milestone = 25
            with open(tmp_path, 'wb') as target:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if self._cancel_event.is_set():
                        raise DownloadCancelled('下载已取消')
                    if not chunk:
                        continue
                    target.write(chunk)
                    digest.update(chunk)
                    downloaded += len(chunk)
                    if total:
                        # 下载占进度 0~95%，留出解压与检测的余量
                        percent = downloaded / total * 95.0
                        self._set_progress(percent)
                        raw_percent = downloaded / total * 100
                        if raw_percent >= next_milestone:
                            self.logger.info(
                                f'[下载:{source}] 已接收 {raw_percent:.0f}% '
                                f'({downloaded}/{total} 字节)，耗时 {time.monotonic() - started:.1f}s'
                            )
                            next_milestone += 25
            self.logger.info(
                f'[下载:{source}] 接收完成，共 {downloaded} 字节，'
                f'耗时 {time.monotonic() - started:.1f}s'
            )

            phase = 'SHA256 校验'
            expected = _current_asset()['sha256']
            actual = digest.hexdigest()
            if actual != expected:
                raise RuntimeError(
                    f'下载文件 SHA256 校验失败（实际 {actual[:16]}…，'
                    f'预期 {expected[:16]}…），已丢弃该文件'
                )
            self.logger.info(f'[下载:{source}] 校验通过，总耗时 {time.monotonic() - started:.1f}s')
        except DownloadCancelled:
            self.logger.info(
                f'[下载:{source}] 已取消（阶段：{phase}，已接收 {downloaded} 字节）'
            )
            raise
        except Exception:
            # 记录失败时所处阶段，定位「卡在哪」：连接 / 响应头 / 数据接收 / SHA256 校验
            self.logger.warning(
                f'[下载:{source}] 失败于「{phase}」阶段，'
                f'已接收 {downloaded} 字节，耗时 {time.monotonic() - started:.1f}s'
            )
            raise

    def _download_with_retry(self, tmp_path: str):
        """逐个尝试下载源，返回首个成功的 URL；全部失败则汇总原因抛出"""
        failures = []
        candidates = self._build_candidate_urls()
        total = len(candidates)
        for index, url in enumerate(candidates, 1):
            source = self._source_name(url)
            self._set(source=source, progress=0.0)
            self.logger.info(f'[下载源 {index}/{total}] 尝试 {source}')
            try:
                self._download_one(url, tmp_path)
                self.logger.info(f'[下载源 {index}/{total}] {source} 下载成功')
                return url
            except DownloadCancelled:
                # 用户主动取消：不切换源、不重试、不计入失败汇总
                self._cleanup(tmp_path)
                self._set_progress(0.0)
                raise
            except Exception as exc:
                # 失败必须清理残留文件，避免下一个源下载到一半混入旧内容
                self._cleanup(tmp_path)
                reason = str(exc).strip() or exc.__class__.__name__
                failures.append(f'{source}: {reason[:120]}')
                self._set_progress(0.0)
                self.logger.warning(
                    f'[下载源 {index}/{total}] {source} 失败：{reason[:200]}；'
                    + (f'切换下一源 {self._source_name(candidates[index])}' if index < total else '已无可用源')
                )

        summary = (
            f'全部 {len(failures)} 个下载源均失败（'
            + '；'.join(failures) + '）'
        )
        self.logger.error(f'[下载源] {summary[:500]}')
        raise RuntimeError(summary[:300])

    def _extract_binaries(self, tmp_path: str):
        """从校验通过的压缩包中提取 ffmpeg / ffprobe 到本次安装目录。"""
        asset = _current_asset()
        suffix = asset['suffix']
        target_dir = self._install_dir or self.tools_dir

        if asset['archive'] == 'zip':
            with zipfile.ZipFile(tmp_path, 'r') as archive:
                members = archive.namelist()
                for tool in ('ffmpeg', 'ffprobe'):
                    member = next(
                        (
                            name for name in members
                            if name.replace('\\', '/').split('/')[-2:-1] == ['bin']
                            and os.path.basename(name) == tool + suffix
                        ),
                        None,
                    )
                    if member is None:
                        raise RuntimeError(f'压缩包中未找到 {tool}{suffix}，安装中止')
                    final_path = os.path.join(target_dir, tool + suffix)
                    temp_path = final_path + '.tmp'
                    with archive.open(member) as source, open(temp_path, 'wb') as target:
                        shutil.copyfileobj(source, target)
                    os.replace(temp_path, final_path)
            return

        with tarfile.open(tmp_path, 'r:xz') as archive:
            members = archive.getmembers()
            for tool in ('ffmpeg', 'ffprobe'):
                member = next(
                    (
                        m for m in members
                        if m.isfile() and m.name.split('/')[-2:-1] == ['bin']
                        and os.path.basename(m.name) == tool
                    ),
                    None,
                )
                if member is None:
                    raise RuntimeError(f'压缩包中未找到 {tool}，安装中止')
                source = archive.extractfile(member)
                if source is None:
                    raise RuntimeError(f'读取压缩包中的 {tool} 失败')
                final_path = os.path.join(target_dir, tool)
                temp_path = final_path + '.tmp'
                with source, open(temp_path, 'wb') as target:
                    shutil.copyfileobj(source, target)
                os.replace(temp_path, final_path)
                os.chmod(final_path, 0o755)

    def _do_install(self):
        """后台执行：多源重试下载 → SHA256 校验 → 标准库解压 → 落盘到安装目录"""
        target_dir = self._install_dir or self.tools_dir
        tmp_path = os.path.join(
            target_dir, '.ffmpeg-download.' + _current_asset()['archive']
        )
        try:
            os.makedirs(target_dir, exist_ok=True)
            self._set(source='', progress=0.0)
            self._download_with_retry(tmp_path)
            self._set_progress(96.0)
            self._extract_binaries(tmp_path)

            self._set_progress(99.0)
            # 先退出 downloading 状态，否则 detect() 会按设计保留进行中状态而不更新结果
            self._set(status=STATE_UNKNOWN)
            state = self.detect()
            if state['status'] == STATE_READY:
                self._set_progress(100.0)
            else:
                self._set(
                    status=STATE_ERROR,
                    error='文件已下载，但检测未通过，请检查卷内二进制是否可执行',
                )
        except DownloadCancelled:
            self._set(
                status=STATE_CANCELLED,
                error='',
                progress=0.0,
                source='',
                message='下载已取消',
            )
            self.logger.info('[下载] 安装流程已取消，临时文件已清理')
        except Exception as exc:
            self._set(status=STATE_ERROR, error=str(exc)[:300], progress=0.0)
        finally:
            with self._lock:
                self._current_response = None
            self._cleanup(tmp_path)

    @staticmethod
    def _cleanup(path: str):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
