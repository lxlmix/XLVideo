"""N_m3u8DL-RE 检测、动态下载与固定版本恢复。

策略（与 FFmpeg/yt-dlp 统一目录规则）：
- 自定义目录 > 默认 tools 目录 > 旧配置路径 > 系统 PATH；
- 只有点击下载/更新时才查询 GitHub latest，不在启动时联网；
- latest 资产必须带 SHA256 digest，否则拒绝安装；
- 查询失败直接报错，不自动降级；固定 v0.6.0-beta 只由用户显式恢复。
"""
import hashlib
import os
import platform
import re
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
    build_child_env,
    binary_filename,
    dir_status,
    effective_tool_dir,
    resolve_tool_info,
    subprocess_kwargs,
)
from xlvideo.tools_manager import ACCELERATOR_PREFIXES

REPO = 'https://github.com/nilaoda/N_m3u8DL-RE'
LATEST_API = 'https://api.github.com/repos/nilaoda/N_m3u8DL-RE/releases/latest'
FIXED_TAG = 'v0.6.0-beta'

FIXED_ASSETS = {
    'windows': {
        'tag': FIXED_TAG,
        'name': 'N_m3u8DL-RE_v0.6.0-beta_win-x64_20260629.zip',
        'url': REPO + '/releases/download/' + FIXED_TAG +
               '/N_m3u8DL-RE_v0.6.0-beta_win-x64_20260629.zip',
        'sha256': '3825fd42ee502f98a9378f6fdddb2f7822709f521806214f466db6935c950f1a',
        'archive': 'zip',
    },
    'linux': {
        'tag': FIXED_TAG,
        'name': 'N_m3u8DL-RE_v0.6.0-beta_linux-x64_20260629.tar.gz',
        'url': REPO + '/releases/download/' + FIXED_TAG +
               '/N_m3u8DL-RE_v0.6.0-beta_linux-x64_20260629.tar.gz',
        'sha256': '2ebcd450594a08c0de0bcd502a80c5d3f89a702a0fa6604199527bb8d6eee4db',
        'archive': 'tar.gz',
    },
}

STATE_IDLE = 'idle'
STATE_CHECKING = 'checking'
STATE_DOWNLOADING = 'downloading'
STATE_INSTALLING = 'installing'
STATE_READY = 'ready'
STATE_ERROR = 'error'
STATE_CANCELLING = 'cancelling'
STATE_CANCELLED = 'cancelled'
_BUSY_STATES = (STATE_CHECKING, STATE_DOWNLOADING, STATE_INSTALLING, STATE_CANCELLING)


class DownloadCancelled(Exception):
    pass


def _platform_key() -> str:
    if platform.system() == 'Windows':
        return 'windows'
    if platform.system() == 'Linux':
        return 'linux'
    return ''


def _machine_is_x64() -> bool:
    return platform.machine().lower() in ('x86_64', 'amd64')


def _asset_pattern() -> Optional[re.Pattern]:
    key = _platform_key()
    if key == 'windows':
        return re.compile(r'win-x64.*\.zip$', re.I)
    if key == 'linux':
        return re.compile(r'linux-x64.*\.tar\.gz$', re.I)
    return None


def parse_digest(value: str) -> str:
    """GitHub API 的 digest 形如 sha256:<hex>，也兼容裸 hex。"""
    text = (value or '').strip().lower()
    if text.startswith('sha256:'):
        text = text.split(':', 1)[1]
    return text if re.fullmatch(r'[0-9a-f]{64}', text) else ''


class Nm3u8Manager:
    """N_m3u8DL-RE 状态机（单例，线程安全）。"""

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
        self._cancel_event = threading.Event()
        self._current_response = None
        self._state = {
            'status': STATE_IDLE,
            'version': '',
            'latest_version': '',
            'path': '',
            'source': '',
            'progress': 0.0,
            'error': '',
            'message': '',
            'tag': '',
        }

    @property
    def tools_dir(self) -> str:
        return effective_tool_dir('n_m3u8dl_re', self.config)

    def _set(self, **kwargs):
        with self._lock:
            self._state.update(kwargs)

    def _set_progress(self, value: float):
        with self._lock:
            self._state['progress'] = max(0.0, min(100.0, float(value)))

    def _is_busy(self) -> bool:
        with self._lock:
            return self._state['status'] in _BUSY_STATES

    def can_install(self) -> bool:
        return bool(self.tools_dir) and bool(_asset_pattern())

    def _installed_in_dir(self) -> bool:
        directory = self.tools_dir
        return bool(directory) and os.path.isfile(
            os.path.join(directory, binary_filename('n_m3u8dl_re'))
        )

    def _probe(self, path: str) -> Tuple[bool, str]:
        try:
            result = subprocess.run(
                [path, '--version'],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='ignore',
                timeout=10,
                env=build_child_env(self.config),
                **subprocess_kwargs(),
            )
        except (OSError, subprocess.SubprocessError):
            return False, ''
        if result.returncode != 0:
            return False, ''
        lines = [line.strip() for line in (result.stdout or '').splitlines() if line.strip()]
        return (True, lines[0][:80]) if lines else (False, '')

    def _current(self) -> Tuple[str, str]:
        path, source, _ = resolve_tool_info('n_m3u8dl_re', self.config)
        ok, version = self._probe(path)
        return path, version if ok else ''

    def snapshot(self) -> dict:
        with self._lock:
            state = dict(self._state)
        if state['status'] not in _BUSY_STATES:
            path, version = self._current()
            if version:
                with self._lock:
                    self._state.update(version=version, path=path)
                state['version'] = version
                state['path'] = path
            _, source, _ = resolve_tool_info('n_m3u8dl_re', self.config)
            state['source'] = source
            state['installed_in_dir'] = self._installed_in_dir()
            state['needs_install'] = not state['installed_in_dir']
            dir_state = dir_status('n_m3u8dl_re', self.config)
            state['configured_dir'] = dir_state['configured_dir']
            state['fell_back'] = dir_state['fell_back']
        else:
            state['installed_in_dir'] = self._installed_in_dir()
            state['needs_install'] = not state['installed_in_dir']
        state['tools_dir'] = self.tools_dir
        state['can_install'] = self.can_install()
        state['busy'] = state['status'] in _BUSY_STATES
        state['message'] = self._message(state)
        return state

    @staticmethod
    def _message(state: dict) -> str:
        status = state['status']
        version = state.get('version') or ''
        path = state.get('path') or ''
        fallback = ''
        if state.get('fell_back'):
            fallback = f'\n自定义目录不可用，已回退: {state.get("configured_dir") or ""}'
        if status == STATE_CHECKING:
            return '正在查询 N_m3u8DL-RE 最新版本…' + fallback
        if status == STATE_DOWNLOADING:
            tag = state.get('latest_version') or state.get('tag') or ''
            return f'正在下载 N_m3u8DL-RE {tag}… {state.get("progress", 0):.0f}%' + fallback
        if status == STATE_INSTALLING:
            return '正在解压并替换 N_m3u8DL-RE…' + fallback
        if status == STATE_CANCELLING:
            return '正在取消下载…' + fallback
        if status == STATE_CANCELLED:
            return '下载已取消，可重新尝试' + fallback
        if status == STATE_ERROR:
            return f'N_m3u8DL-RE 操作失败：{state.get("error") or "未知错误"}' + fallback
        if version:
            source = state.get('source') or ''
            suffix = f'（{source}）' if source else ''
            lines = [f'N_m3u8DL-RE 就绪：{version}{suffix}']
            if path:
                lines.append(f'运行: {path}')
            if not state.get('installed_in_dir'):
                lines.append(f'当前目录未安装: {state.get("tools_dir") or ""}')
            return '\n'.join(lines) + fallback
        return f'未检测到 N_m3u8DL-RE；当前目录: {state.get("tools_dir") or "未配置"}' + fallback

    def _fixed_asset(self) -> dict:
        key = _platform_key()
        asset = FIXED_ASSETS.get(key)
        if not asset:
            raise RuntimeError('当前平台不支持 N_m3u8DL-RE 自动安装')
        return dict(asset)

    def _fetch_latest_asset(self) -> dict:
        response = requests.get(
            LATEST_API,
            timeout=(8, 15),
            headers={'User-Agent': 'XLVideo', 'Accept': 'application/vnd.github+json'},
        )
        response.raise_for_status()
        data = response.json() or {}
        tag = (data.get('tag_name') or '').strip()
        pattern = _asset_pattern()
        if not tag or pattern is None:
            raise RuntimeError('无法确定 N_m3u8DL-RE 最新版本或当前平台资产')
        for asset in data.get('assets') or []:
            name = (asset.get('name') or '').strip()
            if not pattern.search(name):
                continue
            sha = parse_digest(asset.get('digest') or '')
            if not sha:
                raise RuntimeError(f'最新资产 {name} 缺少 SHA256 摘要，拒绝安装')
            return {
                'tag': tag,
                'name': name,
                'url': asset.get('browser_download_url') or '',
                'sha256': sha,
                'archive': 'zip' if name.lower().endswith('.zip') else 'tar.gz',
            }
        raise RuntimeError(f'最新版本 {tag} 中没有当前平台的 N_m3u8DL-RE 资产')

    def _candidates(self, url: str):
        for prefix in ACCELERATOR_PREFIXES:
            yield prefix.rstrip('/') + '/' + url
        custom = (
            os.getenv('XLVIDEO_NM3U8_MIRROR', '').strip()
            or os.getenv('XLVIDEO_FFMPEG_MIRROR', '').strip()
        )
        if custom:
            yield custom.rstrip('/') + '/' + url
        yield url

    @staticmethod
    def _source_name(url: str) -> str:
        parts = url.split('/')
        return parts[2] if len(parts) > 2 else url

    def _download(self, asset: dict, tmp_path: str):
        errors = []
        for candidate in self._candidates(asset['url']):
            source = self._source_name(candidate)
            try:
                if self._cancel_event.is_set():
                    raise DownloadCancelled('下载已取消')
                self._set(source=source, progress=0.0)
                self.logger.info(f'[N_m3u8DL-RE] 从 {source} 下载 {asset["name"]}')
                response = requests.get(
                    candidate, stream=True, timeout=(10, 60),
                    headers={'User-Agent': 'XLVideo'},
                )
                with self._lock:
                    self._current_response = response
                response.raise_for_status()
                total = int(response.headers.get('Content-Length') or 0)
                digest = hashlib.sha256()
                downloaded = 0
                with open(tmp_path, 'wb') as target:
                    for chunk in response.iter_content(chunk_size=256 * 1024):
                        if self._cancel_event.is_set():
                            raise DownloadCancelled('下载已取消')
                        if not chunk:
                            continue
                        target.write(chunk)
                        digest.update(chunk)
                        downloaded += len(chunk)
                        if total:
                            self._set_progress(downloaded / total * 88.0)
                actual = digest.hexdigest()
                if actual != asset['sha256']:
                    raise RuntimeError(
                        f'SHA256 校验失败（实际 {actual[:16]}…，'
                        f'预期 {asset["sha256"][:16]}…）'
                    )
                self.logger.info(f'[N_m3u8DL-RE] 下载完成并校验通过（{downloaded} 字节）')
                return
            except DownloadCancelled:
                self._cleanup(tmp_path)
                raise
            except Exception as exc:
                self._cleanup(tmp_path)
                errors.append(f'{source}: {str(exc)[:120]}')
                self.logger.warning(f'[N_m3u8DL-RE] 来源 {source} 失败：{exc}')
        raise RuntimeError('所有下载源均失败（' + '；'.join(errors[:3]) + '）')

    def download_latest_async(self) -> dict:
        return self._start(fixed=False)

    def restore_fixed_async(self) -> dict:
        return self._start(fixed=True)

    def _start(self, fixed: bool) -> dict:
        if self._is_busy():
            return self.snapshot()
        if not self.can_install():
            self._set(
                status=STATE_ERROR,
                error='当前平台不支持自动安装，或工具目录不可用',
                progress=0.0,
            )
            return self.snapshot()
        self._cancel_event.clear()
        self._current_response = None
        target = self.tools_dir
        self._set(
            status=STATE_CHECKING if not fixed else STATE_DOWNLOADING,
            error='',
            progress=0.0,
            source='',
            tag=FIXED_TAG if fixed else '',
        )
        threading.Thread(
            target=self._do_download, args=(fixed, target),
            daemon=True, name='nm3u8-installer',
        ).start()
        return self.snapshot()

    def cancel(self) -> dict:
        with self._lock:
            if self._state['status'] not in _BUSY_STATES:
                return self.snapshot()
            self._cancel_event.set()
            self._state.update(status=STATE_CANCELLING, message='正在取消下载…')
            response = self._current_response
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        return self.snapshot()

    def _do_download(self, fixed: bool, target_dir: str):
        tmp_path = os.path.join(target_dir, '.N_m3u8DL-RE.download.tmp')
        try:
            os.makedirs(target_dir, exist_ok=True)
            if fixed:
                asset = self._fixed_asset()
            else:
                asset = self._fetch_latest_asset()
                if not asset.get('sha256'):
                    raise RuntimeError('最新资产缺少 SHA256 摘要，拒绝安装')
            self._set(
                status=STATE_DOWNLOADING,
                latest_version=asset['tag'],
                tag=asset['tag'],
                progress=0.0,
                error='',
            )
            self._download(asset, tmp_path)
            self._set(status=STATE_INSTALLING, progress=92.0)
            final_path = os.path.join(target_dir, binary_filename('n_m3u8dl_re'))
            self._replace_binary(tmp_path, final_path, asset)
            if os.name != 'nt':
                os.chmod(final_path, 0o755)
            ok, version = self._probe(final_path)
            if not ok:
                backup_path = final_path + '.bak'
                if os.path.isfile(backup_path):
                    os.replace(backup_path, final_path)
                raise RuntimeError('新文件自检失败，请检查是否为可执行文件')
            self._set(
                status=STATE_READY,
                version=version,
                latest_version=asset['tag'],
                path=final_path,
                source='',
                progress=100.0,
                error='',
            )
            self.logger.info(f'[N_m3u8DL-RE] 已安装 {version}（{final_path}）')
        except DownloadCancelled:
            self._set(status=STATE_CANCELLED, error='', progress=0.0, source='')
            self.logger.info('[N_m3u8DL-RE] 下载已取消')
        except Exception as exc:
            self._set(status=STATE_ERROR, error=str(exc)[:300], progress=0.0, source='')
            self.logger.error(f'[N_m3u8DL-RE] 安装失败: {exc}')
        finally:
            with self._lock:
                self._current_response = None
            self._cleanup(tmp_path)

    def _replace_binary(self, archive_path: str, final_path: str, asset: dict):
        temp_path = final_path + '.new'
        backup_path = final_path + '.bak'
        if os.path.exists(temp_path):
            os.remove(temp_path)
        if asset['archive'] == 'zip':
            with zipfile.ZipFile(archive_path, 'r') as archive:
                member = next(
                    (name for name in archive.namelist()
                     if os.path.basename(name).lower() == binary_filename('n_m3u8dl_re').lower()),
                    None,
                )
                if member is None:
                    raise RuntimeError('压缩包中未找到 N_m3u8DL-RE，安装中止')
                with archive.open(member) as source, open(temp_path, 'wb') as target:
                    target.write(source.read())
        else:
            with tarfile.open(archive_path, 'r:gz') as archive:
                member = next(
                    (item for item in archive.getmembers()
                     if item.isfile()
                     and os.path.basename(item.name) == binary_filename('n_m3u8dl_re')),
                    None,
                )
                if member is None:
                    raise RuntimeError('压缩包中未找到 N_m3u8DL-RE，安装中止')
                source = archive.extractfile(member)
                if source is None:
                    raise RuntimeError('读取压缩包中的 N_m3u8DL-RE 失败')
                with source, open(temp_path, 'wb') as target:
                    target.write(source.read())

        backed_up = False
        try:
            if os.path.isfile(final_path):
                if os.path.isfile(backup_path):
                    os.remove(backup_path)
                os.replace(final_path, backup_path)
                backed_up = True
            os.replace(temp_path, final_path)
        except PermissionError as exc:
            raise RuntimeError('N_m3u8DL-RE 正在被占用，请等待 m3u8 下载结束后重试') from exc
        except Exception:
            if backed_up and not os.path.isfile(final_path) and os.path.isfile(backup_path):
                os.replace(backup_path, final_path)
            raise
        finally:
            self._cleanup(temp_path)

    @staticmethod
    def _cleanup(path: str):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
