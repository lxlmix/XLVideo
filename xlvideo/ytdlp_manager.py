"""yt-dlp 版本检测与运行时更新。

设计约定：
- 优先使用工具目录中的独立二进制（Docker 为 /app/tools，本地回退到项目 tools/），
  这样 `docker compose up --build` 重建镜像不会丢掉更新；没有独立二进制时回退系统 PATH 的 pip 版。
- 只检查、不自动安装：启动后每天最多检查一次，发现新版本由用户在设置页确认更新。
- 下载走 GitHub 加速前缀 + 官方源多候选，必须通过 release 的 SHA2-256SUMS 校验后才替换。
- 替换前保留上一版为 `.bak`，更新后立即执行 `--version` 自检，失败自动回滚。
"""
import hashlib
import os
import platform
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone
from typing import Optional, Tuple

import requests

from xlvideo.config import ConfigManager
from xlvideo.logger import LogManager
from xlvideo.tool_paths import (
    build_child_env,
    dir_status,
    effective_tool_dir,
    resolve_tool_info,
    subprocess_kwargs,
)
from xlvideo.tools_manager import ACCELERATOR_PREFIXES

GITHUB_RELEASES = 'https://github.com/yt-dlp/yt-dlp/releases'
LATEST_API = 'https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest'
CHECK_INTERVAL_SECONDS = 24 * 60 * 60

STATE_IDLE = 'idle'
STATE_CHECKING = 'checking'
STATE_UPDATE_AVAILABLE = 'update_available'
STATE_UP_TO_DATE = 'up_to_date'
STATE_DOWNLOADING = 'downloading'
STATE_INSTALLING = 'installing'
STATE_DONE = 'done'
STATE_ROLLED_BACK = 'rolled_back'
STATE_ERROR = 'error'
STATE_ROLLING_BACK = 'rolling_back'

_BUSY_STATES = (
    STATE_CHECKING,
    STATE_DOWNLOADING,
    STATE_INSTALLING,
    STATE_ROLLING_BACK,
)


def project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_ytdlp_dir(config: Optional[ConfigManager] = None) -> str:
    """工具目录：自定义目录 > 默认 tools（Docker 环境变量 / 应用同级）。"""
    return effective_tool_dir('ytdlp', config)


def binary_filename() -> str:
    return 'yt-dlp.exe' if os.name == 'nt' else 'yt-dlp'


def asset_filename() -> str:
    """按平台选择 yt-dlp release 资产。"""
    if os.name == 'nt':
        return 'yt-dlp.exe'
    if sys.platform == 'darwin':
        return 'yt-dlp_macos'
    machine = platform.machine().lower()
    if machine in ('aarch64', 'arm64'):
        return 'yt-dlp_linux_aarch64'
    return 'yt-dlp_linux'


def resolve_ytdlp(config: Optional[ConfigManager] = None) -> str:
    """解析 yt-dlp 可执行文件：自定义目录 > 默认 tools > 旧配置 > PATH。"""
    return resolve_tool_info('ytdlp', config)[0]


def _run_version(path: str) -> Tuple[bool, str]:
    try:
        result = subprocess.run(
            [path, '--version'],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='ignore',
            timeout=12,
            env=build_child_env(),
            **subprocess_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return False, ''
    if result.returncode != 0:
        return False, ''
    output = (result.stdout or '').strip().splitlines()
    return (True, output[0].strip()[:64]) if output else (False, '')


def parse_sums(text: str, asset: str) -> str:
    """从 SHA2-256SUMS 文本中取出指定资产的哈希，找不到返回空串。"""
    for line in (text or '').splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[-1].lstrip('*')
        if name == asset:
            digest = parts[0].strip().lower()
            if re.fullmatch(r'[0-9a-f]{64}', digest):
                return digest
    return ''


class YtDlpManager:
    """yt-dlp 更新状态机（单例，线程安全）。"""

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
        self.config = ConfigManager()
        self.logger = LogManager()
        self._lock = threading.RLock()
        self._check_lock = threading.Lock()
        self._dir = get_ytdlp_dir(self.config)
        self._binary = os.path.join(self._dir, binary_filename())
        self._backup = self._binary + '.bak'
        self._version_cache: Tuple[Tuple[str, int], str] = (('', 0), '')
        self._state = {
            'status': STATE_IDLE,
            'current_version': '',
            'latest_version': '',
            'update_available': False,
            'progress': 0.0,
            'message': '尚未检查，点击「检查更新」获取最新版本',
            'error': '',
            'source': '',
            'path': '',
            'last_check': self.config.get_ytdlp_last_check() or '',
        }

    def _sync_paths(self) -> bool:
        """配置目录变化后同步二进制路径；下载/更新进行中不切换。"""
        with self._lock:
            if self._state['status'] in _BUSY_STATES:
                return False
            directory = get_ytdlp_dir(self.config)
            if directory != self._dir:
                self._dir = directory
                self._binary = os.path.join(directory, binary_filename())
                self._backup = self._binary + '.bak'
                self._version_cache = (('', 0), '')
            return True

    # ==================== 状态 ====================

    def _set(self, **kwargs):
        with self._lock:
            self._state.update(kwargs)

    def _set_progress(self, value: float):
        with self._lock:
            self._state['progress'] = max(0.0, min(100.0, float(value)))

    def _is_busy(self) -> bool:
        with self._lock:
            return self._state['status'] in _BUSY_STATES

    def _can_write_dir(self) -> bool:
        try:
            os.makedirs(self._dir, exist_ok=True)
            probe = os.path.join(self._dir, '.write-test')
            with open(probe, 'w', encoding='utf-8') as handle:
                handle.write('')
            os.remove(probe)
            return True
        except OSError:
            return False

    def _current(self) -> Tuple[str, str]:
        """返回 (可执行路径, 版本号)；优先工具目录二进制，其次 PATH。"""
        path = resolve_ytdlp(self.config)
        try:
            stat = os.stat(path)
            key = (path, stat.st_mtime_ns)
        except OSError:
            key = ('', 0)
        cached_key, cached_version = self._version_cache
        if cached_key == key and cached_version:
            return path, cached_version
        ok, version = _run_version(path)
        if ok:
            self._version_cache = (key, version)
            return path, version
        return path, ''

    def snapshot(self, verbose: bool = False) -> dict:
        self._sync_paths()
        with self._lock:
            state = dict(self._state)
        # 非忙碌时刷新本机版本与实际来源，避免只显示「未检测到」；
        # 忙碌状态下跳过，防止读到正在替换的半成品文件。
        if state['status'] not in _BUSY_STATES:
            path, version = self._current()
            if version:
                with self._lock:
                    self._state['current_version'] = version
                    self._state['path'] = path
                state['current_version'] = version
                state['path'] = path
            info_path, info_source, _ = resolve_tool_info('ytdlp', self.config)
            installed = os.path.isfile(self._binary)
            state['path'] = path or info_path
            state['source'] = info_source
            state['installed_in_dir'] = installed
            state['needs_install'] = not installed
            dir_state = dir_status('ytdlp', self.config)
            state['configured_dir'] = dir_state['configured_dir']
            state['fell_back'] = dir_state['fell_back']
        else:
            state.setdefault('installed_in_dir', os.path.isfile(self._binary))
            state.setdefault('needs_install', not os.path.isfile(self._binary))
        state['can_update'] = self._can_write_dir()
        state['can_rollback'] = os.path.isfile(self._backup)
        state['tools_dir'] = self._dir
        state['binary_path'] = self._binary
        state['auto_check'] = self.config.get_ytdlp_auto_check()
        state['busy'] = state['status'] in _BUSY_STATES
        state['message'] = self._message(state, verbose)
        return state

    @staticmethod
    def _message(state: dict, verbose: bool = False) -> str:
        status = state['status']
        current = state.get('current_version') or '未检测到'
        latest = state.get('latest_version') or ''
        fallback = ''
        if verbose and state.get('fell_back'):
            fallback = f'\n自定义目录不可用，已回退: {state.get("configured_dir") or ""}'
        if status == STATE_CHECKING:
            return '正在检查最新版本…' + fallback
        if status == STATE_UPDATE_AVAILABLE:
            return f'发现新版本 {latest}（当前 {current}），可更新' + fallback
        if status == STATE_UP_TO_DATE:
            return f'已是最新版本（{current}）' + fallback
        if status == STATE_DOWNLOADING:
            return f'正在下载 yt-dlp {latest or ""}… {state.get("progress", 0):.0f}%' + fallback
        if status == STATE_INSTALLING:
            return '正在替换文件并校验版本…' + fallback
        if status == STATE_DONE:
            return f'已更新到 {current}' + fallback
        if status == STATE_ROLLED_BACK:
            return f'已回滚到 {current}' + fallback
        if status == STATE_ROLLING_BACK:
            return '正在回滚到上一版本…' + fallback
        if status == STATE_ERROR:
            return f'更新失败：{state.get("error") or "未知错误"}' + fallback
        if verbose and status == STATE_IDLE:
            if current != '未检测到':
                source = state.get('source') or ''
                suffix = f'（{source}）' if source else ''
                lines = [f'yt-dlp 就绪：{current}{suffix}']
                if state.get('path'):
                    lines.append(f'运行: {state["path"]}')
                if not state.get('installed_in_dir'):
                    lines.append(f'当前目录未安装: {state.get("tools_dir") or ""}')
                return '\n'.join(lines) + fallback
            return '未检测到 yt-dlp，点击「下载 yt-dlp」安装到当前目录' + fallback
        return state.get('message') or '尚未检查'

    # ==================== 检查更新 ====================

    def maybe_check_async(self):
        """启动/进入设置页时调用：开启自动检查且距上次超过 24 小时才发起。"""
        if not self.config.get_ytdlp_auto_check():
            return
        if self._is_busy() or self._check_lock.locked():
            return
        last = self.config.get_ytdlp_last_check()
        if last:
            try:
                checked = datetime.fromisoformat(last)
                if checked.tzinfo is None:
                    checked = checked.replace(tzinfo=timezone.utc)
                if (datetime.now(timezone.utc) - checked).total_seconds() < CHECK_INTERVAL_SECONDS:
                    return
            except ValueError:
                pass
        self.check_async()

    def check_async(self) -> dict:
        """后台检查最新版本，立即返回当前快照。"""
        self._sync_paths()
        if self._is_busy() or self._check_lock.locked():
            return self.snapshot()
        # 同步置为 checking，保证前端拿到快照后立刻开始轮询
        self._set(status=STATE_CHECKING, error='', progress=0.0)
        threading.Thread(
            target=self._do_check,
            daemon=True,
            name='ytdlp-check',
        ).start()
        return self.snapshot()

    def _do_check(self):
        if not self._check_lock.acquire(blocking=False):
            return
        try:
            self._set(status=STATE_CHECKING, error='', progress=0.0)
            latest = self._fetch_latest_version()
            path, current = self._current()
            available = bool(latest and current != latest)
            with self._lock:
                self._state.update(
                    status=STATE_UPDATE_AVAILABLE if available else STATE_UP_TO_DATE,
                    current_version=current,
                    latest_version=latest,
                    update_available=available,
                    path=path,
                    error='',
                    progress=100.0,
                )
            self._remember_check()
            self.logger.info(
                f'[yt-dlp] 版本检查完成：当前 {current or "未检测到"}，最新 {latest}'
            )
        except Exception as exc:
            self._set(
                status=STATE_ERROR,
                error=str(exc)[:300],
                latest_version='',
                update_available=False,
                progress=0.0,
            )
            self.logger.warning(f'[yt-dlp] 检查更新失败: {exc}')
            self._remember_check()
        finally:
            self._check_lock.release()

    def _remember_check(self):
        stamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
        try:
            self.config.set_ytdlp_last_check(stamp)
        except OSError as exc:
            # 配置目录只读时不影响检查结果，只是下次启动会再查一次
            self.logger.warning(f'[yt-dlp] 记录检查时间失败: {exc}')
        self._set(last_check=stamp)

    def _fetch_latest_version(self) -> str:
        errors = []
        try:
            response = requests.get(
                LATEST_API,
                timeout=(8, 15),
                headers={'User-Agent': 'XLVideo', 'Accept': 'application/vnd.github+json'},
            )
            if response.ok:
                tag = (response.json() or {}).get('tag_name', '').strip()
                if tag:
                    return tag
            errors.append(f'API HTTP {response.status_code}')
        except Exception as exc:
            errors.append(f'API: {exc}')

        # API 被限流或不可达时，从 releases/latest 的跳转地址解析 tag
        for prefix in list(ACCELERATOR_PREFIXES) + ['']:
            url = (prefix.rstrip('/') + '/' if prefix else '') + GITHUB_RELEASES + '/latest'
            try:
                response = requests.get(
                    url,
                    timeout=(8, 20),
                    allow_redirects=True,
                    headers={'User-Agent': 'XLVideo'},
                )
                if not response.ok:
                    errors.append(f'{url} HTTP {response.status_code}')
                    continue
                match = re.search(r'/releases/tag/([^/?#"\s]+)', response.url)
                if not match:
                    match = re.search(r'/releases/tag/([^/?#"\s]+)', response.text[:20000])
                if match:
                    return match.group(1)
                errors.append(f'{url} 未找到版本号')
            except Exception as exc:
                errors.append(f'{url}: {exc}')
        raise RuntimeError('无法获取 yt-dlp 最新版本（' + '；'.join(errors[:3]) + '）')

    # ==================== 下载安装 ====================

    def _candidates(self, url: str):
        """按「加速前缀 → 自定义镜像 → 官方」生成候选 URL。"""
        for prefix in ACCELERATOR_PREFIXES:
            yield prefix.rstrip('/') + '/' + url
        custom = (
            os.getenv('XLVIDEO_YTDLP_MIRROR', '').strip()
            or os.getenv('XLVIDEO_FFMPEG_MIRROR', '').strip()
        )
        if custom:
            yield custom.rstrip('/') + '/' + url
        yield url

    @staticmethod
    def _source_name(url: str) -> str:
        parts = url.split('/')
        return parts[2] if len(parts) > 2 else url

    def _fetch_sums(self, tag: str, asset: str) -> str:
        sums_url = f'{GITHUB_RELEASES}/download/{tag}/SHA2-256SUMS'
        errors = []
        for candidate in self._candidates(sums_url):
            source = self._source_name(candidate)
            try:
                response = requests.get(
                    candidate, timeout=(8, 20), headers={'User-Agent': 'XLVideo'}
                )
                response.raise_for_status()
                digest = parse_sums(response.text, asset)
                if digest:
                    self.logger.info(f'[yt-dlp] 从 {source} 获取校验值成功')
                    return digest
                errors.append(f'{source}: 未找到 {asset} 的校验值')
            except Exception as exc:
                errors.append(f'{source}: {str(exc)[:120]}')
        raise RuntimeError('无法获取 yt-dlp 校验值（' + '；'.join(errors[:3]) + '）')

    def _download(self, tag: str, asset: str, expected_sha: str, tmp_path: str):
        url = f'{GITHUB_RELEASES}/download/{tag}/{asset}'
        errors = []
        for candidate in self._candidates(url):
            source = self._source_name(candidate)
            try:
                self._set(source=source, progress=0.0)
                self.logger.info(f'[yt-dlp] 从 {source} 下载 {asset}')
                response = requests.get(
                    candidate, stream=True, timeout=(10, 60), headers={'User-Agent': 'XLVideo'}
                )
                response.raise_for_status()
                total = int(response.headers.get('Content-Length') or 0)
                digest = hashlib.sha256()
                downloaded = 0
                with open(tmp_path, 'wb') as target:
                    for chunk in response.iter_content(chunk_size=256 * 1024):
                        if not chunk:
                            continue
                        target.write(chunk)
                        digest.update(chunk)
                        downloaded += len(chunk)
                        if total:
                            self._set_progress(downloaded / total * 88.0)
                actual = digest.hexdigest()
                if actual != expected_sha:
                    raise RuntimeError(
                        f'SHA256 校验失败（实际 {actual[:16]}…，预期 {expected_sha[:16]}…）'
                    )
                self.logger.info(f'[yt-dlp] 下载完成并校验通过（{downloaded} 字节，来源 {source}）')
                return
            except Exception as exc:
                errors.append(f'{source}: {str(exc)[:120]}')
                self.logger.warning(f'[yt-dlp] 来源 {source} 失败：{exc}')
                try:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                except OSError:
                    pass
        raise RuntimeError('所有下载源均失败（' + '；'.join(errors[:3]) + '）')

    def update_async(self) -> dict:
        self._sync_paths()
        if self._is_busy():
            return self.snapshot()
        if not self._can_write_dir():
            self._set(status=STATE_ERROR, error=f'工具目录不可写：{self._dir}')
            return self.snapshot()
        # 固定本次更新落点，避免后台线程运行期间目录配置变化
        target_dir = self._dir
        binary = self._binary
        backup = self._backup
        # 同步置为 downloading，前端据此启动轮询；实际阶段由后台线程推进
        self._set(
            status=STATE_DOWNLOADING,
            progress=0.0,
            error='',
            message='正在准备下载/更新…',
        )
        threading.Thread(
            target=self._do_update, args=(target_dir, binary, backup),
            daemon=True, name='ytdlp-update',
        ).start()
        return self.snapshot()

    def _do_update(self, target_dir: str = '', binary: str = '', backup: str = ''):
        target_dir = target_dir or self._dir
        binary = binary or self._binary
        backup = backup or self._backup
        tmp_path = binary + '.download.tmp'
        backed_up = False
        try:
            with self._lock:
                tag = self._state.get('latest_version') or ''
            if not tag:
                # 直接取版本号，避免走完整检查时把 downloading 状态改回 up_to_date
                tag = self._fetch_latest_version()
                self._set(latest_version=tag)
            if not tag:
                raise RuntimeError('未获取到最新版本号，请先检查更新')

            asset = asset_filename()
            expected_sha = self._fetch_sums(tag, asset)
            self._set(status=STATE_DOWNLOADING, progress=0.0, error='', latest_version=tag)
            os.makedirs(target_dir, exist_ok=True)
            self._download(tag, asset, expected_sha, tmp_path)

            self._set(status=STATE_INSTALLING, progress=92.0)
            if os.name != 'nt':
                os.chmod(tmp_path, 0o755)

            # 先备份旧版，再原子替换；Windows 下旧文件被占用时会在这里失败
            try:
                if os.path.isfile(binary):
                    if os.path.isfile(backup):
                        os.remove(backup)
                    os.replace(binary, backup)
                    backed_up = True
                os.replace(tmp_path, binary)
            except PermissionError as exc:
                raise RuntimeError(
                    'yt-dlp 正在被占用，请等待正在运行的下载任务结束后重试'
                ) from exc
            if os.name != 'nt':
                os.chmod(binary, 0o755)

            ok, version = _run_version(binary)
            if not ok:
                # 新文件不可执行：恢复备份，避免把可用版本弄丢
                if os.path.isfile(backup):
                    os.replace(backup, binary)
                elif os.path.isfile(binary):
                    os.remove(binary)
                raise RuntimeError('新版本自检失败，已恢复原版本')

            self._version_cache = (('', 0), '')
            self._set(
                status=STATE_DONE,
                current_version=version,
                latest_version=tag,
                update_available=(version != tag),
                progress=100.0,
                error='',
                source='',
                path=binary,
            )
            self.logger.info(f'[yt-dlp] 已更新到 {version}（{binary}）')
        except Exception as exc:
            # 备份成功但替换失败时，把旧版放回去，避免工具目录里没有可执行文件
            if backed_up and not os.path.isfile(binary) and os.path.isfile(backup):
                try:
                    os.replace(backup, binary)
                    self.logger.warning('[yt-dlp] 替换失败，已恢复备份版本')
                except OSError:
                    pass
            self._set(
                status=STATE_ERROR,
                error=str(exc)[:300],
                progress=0.0,
                source='',
            )
            self.logger.error(f'[yt-dlp] 更新失败: {exc}')
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    # ==================== 回滚 ====================

    def rollback_async(self) -> dict:
        self._sync_paths()
        if self._is_busy():
            return self.snapshot()
        if not os.path.isfile(self._backup):
            self._set(status=STATE_ERROR, error='没有可回滚的备份')
            return self.snapshot()
        binary = self._binary
        backup = self._backup
        self._set(status=STATE_ROLLING_BACK, error='', progress=0.0)
        threading.Thread(
            target=self._do_rollback, args=(binary, backup),
            daemon=True, name='ytdlp-rollback',
        ).start()
        return self.snapshot()

    def _do_rollback(self, binary: str = '', backup: str = ''):
        binary = binary or self._binary
        backup = backup or self._backup
        bad_path = binary + '.rollback.tmp'
        try:
            self._set(status=STATE_ROLLING_BACK, error='', progress=0.0)
            try:
                os.replace(binary, bad_path)
                os.replace(backup, binary)
            except PermissionError as exc:
                raise RuntimeError(
                    'yt-dlp 正在被占用，请等待正在运行的下载任务结束后重试'
                ) from exc
            ok, version = _run_version(binary)
            if not ok:
                os.replace(binary, backup)
                os.replace(bad_path, binary)
                raise RuntimeError('回滚后的文件自检失败，已恢复回滚前状态')
            # 把回滚掉的版本留作备份，允许再次前滚
            os.replace(bad_path, backup)
            with self._lock:
                latest = self._state.get('latest_version') or ''
            self._version_cache = (('', 0), '')
            self._set(
                status=STATE_ROLLED_BACK,
                current_version=version,
                update_available=bool(latest and version != latest),
                progress=100.0,
                path=binary,
                source='',
                error='',
            )
            self.logger.info(f'[yt-dlp] 已回滚到 {version}')
        except Exception as exc:
            self._set(status=STATE_ERROR, error=str(exc)[:300], progress=0.0)
            self.logger.error(f'[yt-dlp] 回滚失败: {exc}')
        finally:
            if os.path.exists(bad_path):
                try:
                    os.remove(bad_path)
                except OSError:
                    pass
