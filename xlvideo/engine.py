import math
import os
import re
import shutil
import subprocess
import threading
from enum import Enum
from typing import Optional, Callable
from urllib.parse import urljoin

from xlvideo.config import ConfigManager
from xlvideo.logger import LogManager
from xlvideo.tools_manager import build_child_env, resolve_tool, subprocess_kwargs
from xlvideo.ytdlp_manager import resolve_ytdlp


def sanitize_filename(name: str, max_bytes: int = 200) -> str:
    """
    净化文件名，防止路径穿越、模板注入和非法字符。

    - 剥离路径分隔符（/ \\ ..），避免自定义名称写穿保存目录
    - 去除 yt-dlp 模板语法中的 %，避免被当作模板字段展开
    - 清理 Windows 保留字符与控制字符
    - 按 UTF-8 字节数截断（中文一个字符占 3 字节）
    """
    if not name:
        return ""
    # 剥离路径部分与危险片段
    name = name.replace('\\', '/').split('/')[-1]
    name = re.sub(r'(?i)\.\.+', '.', name)
    # 去除模板注入与非法字符
    name = re.sub(r'[%<>:"|?*\x00-\x1f]', '_', name).strip(' .')
    if not name:
        return ""
    # 按字节截断，避免超长文件名导致下载失败
    encoded = name.encode('utf-8', errors='ignore')
    if len(encoded) > max_bytes:
        name = encoded[:max_bytes].decode('utf-8', errors='ignore')
    return name


def build_temp_output_path(final_path: str) -> str:
    """生成保留原扩展名的临时输出路径。

    ffmpeg 依据输出文件名最后一个扩展名推断封装格式；直接写 ``xxx.mp4.tmp``
    会以 ``.tmp`` 结尾，导致转码失败（Unable to choose an output format）。
    """
    base, ext = os.path.splitext(final_path)
    if ext:
        return f'{base}.tmp{ext}'
    return final_path + '.tmp'


def parse_skip_seconds(value) -> float:
    """把跳过秒数统一为有限非负浮点数；非法输入按 0 处理。"""
    if value is None or value == '':
        return 0.0
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(seconds) or seconds < 0:
        return 0.0
    return seconds


def build_ytdlp_section(skip_start, skip_end, duration: Optional[float] = None) -> Optional[str]:
    """构造 yt-dlp ``--download-sections`` 的时间区间值。

    格式为 ``*起点-终点``。终点优先用绝对秒数（需提供 duration）；
    仅在未知时长时才退回负数（从末尾倒数），但直链场景 yt-dlp 拿不到时长，
    负数会被 ffmpeg 当成 ``-t`` 的负值而报错，因此调用方应尽量先探测 duration。

    例：总长 600、跳过前 30 秒后 15 秒 → ``*30-585``；只跳过后 15 秒 → ``*0-585``。
    两者都为 0 时返回 None，表示不加该参数（普通完整下载）。
    """
    start = parse_skip_seconds(skip_start)
    end = parse_skip_seconds(skip_end)
    if start <= 0 and end <= 0:
        return None
    start_text = f'{start:.3f}'.rstrip('0').rstrip('.') or '0'
    if end <= 0:
        end_text = 'inf'
    elif duration is not None and math.isfinite(duration) and duration > 0:
        stop = duration - end
        stop = max(stop, 0.0)
        end_text = f'{stop:.3f}'.rstrip('0').rstrip('.') or '0'
    else:
        end_text = f'-{end:.3f}'.rstrip('0').rstrip('.')
    return f'*{start_text}-{end_text}'


def probe_video_duration(url: str, headers: dict, logger=None) -> Optional[float]:
    """用 ffprobe 探测远端媒体时长（秒），失败返回 None。

    yt-dlp 对直链（generic）不提供 duration，负数结尾区间会让 ffmpeg 报
    ``-t value must be non-negative``；先探测时长换成绝对终点可规避。
    中转站点可能需要 Referer / User-Agent，一并传给 ffprobe。
    """
    ffprobe = resolve_tool('ffprobe')
    if not ffprobe:
        return None
    cmd = [ffprobe, '-v', 'error', '-show_entries', 'format=duration',
           '-of', 'default=noprint_wrappers=1:nokey=1']
    header_lines = []
    for key, value in (headers or {}).items():
        if value and key.lower() in ('referer', 'user-agent', 'origin', 'cookie'):
            header_lines.append(f'{key}: {value}')
    if header_lines:
        cmd.extend(['-headers', '\r\n'.join(header_lines) + '\r\n'])
    cmd.append(url)
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=25,
            encoding='utf-8', errors='ignore', env=build_child_env(),
            **subprocess_kwargs()
        )
        if result.returncode == 0:
            value = float(result.stdout.strip().splitlines()[0])
            if math.isfinite(value) and value > 0:
                return value
    except (subprocess.TimeoutExpired, ValueError, IndexError, OSError) as exc:
        if logger:
            logger.debug(f'ffprobe 探测时长失败: {exc}')
    return None


def format_hms(seconds: float, round_up: bool = False) -> str:
    """秒数转 HH:MM:SS；起点向上取整、终点向下取整，保证跳过量不缩水。"""
    value = max(0.0, seconds)
    total = math.ceil(value) if round_up else math.floor(value)
    hours, remain = divmod(total, 3600)
    minutes, secs = divmod(remain, 60)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}'


def parse_m3u8_segments(text: str):
    """解析 m3u8 分片时间轴，返回 ``(各分片起始秒数列表, 总时长秒)``。"""
    starts = []
    acc = 0.0
    for line in text.splitlines():
        match = re.match(r'^\s*#EXTINF:\s*([0-9]*\.?[0-9]+)', line)
        if match:
            starts.append(acc)
            acc += float(match.group(1))
    return starts, acc


def build_custom_range(skip_start, skip_end, segments):
    """把"跳过前 X 秒 / 后 Y 秒"换算成 N_m3u8DL-RE 的**分片索引**区间。

    返回 ``(range_value, error)``；无跳过需求时 range_value 为 None。
    ``segments`` 为 ``(各分片起始秒数列表, 总时长)``，由 :func:`parse_m3u8_segments`
    解析得到。

    N_m3u8DL-RE 的 ``--custom-range`` 纯数字是分片序号（官方示例 ``0-10``），
    而时间格式（HH:MM / HH:MM:SS）在部分 VOD 清单上会解析成 0 个分片并静默失败。
    因此按 EXTINF 时间轴换算出分片索引，边界误差不超过一个分片。
    """
    start = parse_skip_seconds(skip_start)
    end = parse_skip_seconds(skip_end)
    if start <= 0 and end <= 0:
        return None, ''
    starts, duration = segments
    if not starts:
        return None, '无法解析 m3u8 分片时间轴，不能应用跳过参数'
    stop_time = duration - end
    if stop_time <= start:
        return None, (
            f'跳过参数无效：可下载区间为空（时长 {duration:.1f} 秒，'
            f'跳过开头 {start:.1f} 秒、结尾 {end:.1f} 秒）'
        )
    # 起点：第一个起始时间 >= start 的分片；终点：最后一个起始时间 <= stop_time 的分片
    start_index = next((i for i, t in enumerate(starts) if t >= start), len(starts) - 1)
    end_index = max((i for i, t in enumerate(starts) if t <= stop_time), default=-1)
    if end_index <= start_index:
        return None, (
            f'跳过参数无效：按分片边界计算后可下载区间为空（时长 {duration:.1f} 秒，'
            f'跳过开头 {start:.1f} 秒、结尾 {end:.1f} 秒）'
        )
    return f'{start_index}-{end_index}', ''


def fetch_m3u8_segments(url: str, headers: dict, logger):
    """读取 m3u8 分片时间轴，返回 ``(各分片起始秒数列表, 总时长)``。

    必要时跟随 master playlist 的首个子流。只对点播清单有意义；
    直播清单没有 ENDLIST，时长会随刷新变化，拒绝计算。
    """
    import requests

    request_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) XLVideo/1.0',
    }
    for key, value in (headers or {}).items():
        if value and key.lower() in ('referer', 'user-agent', 'origin', 'cookie'):
            request_headers[key] = value

    current = url
    for _ in range(3):
        response = requests.get(current, headers=request_headers, timeout=20)
        response.raise_for_status()
        text = response.text
        if '#EXT-X-STREAM-INF' in text:
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            variant = None
            for index, line in enumerate(lines):
                if line.startswith('#EXT-X-STREAM-INF'):
                    for next_line in lines[index + 1:]:
                        if next_line and not next_line.startswith('#'):
                            variant = next_line
                            break
                    break
            if not variant:
                raise RuntimeError('无法从 m3u8 主清单解析子流地址')
            current = urljoin(current, variant)
            continue

        if '#EXT-X-ENDLIST' not in text:
            raise RuntimeError('直播流不支持分段下载（清单无 ENDLIST，时长不固定）')
        starts, duration = parse_m3u8_segments(text)
        if not starts:
            raise RuntimeError('无法从 m3u8 清单解析分片时长，无法确定跳过结尾的位置')
        logger.debug(f'm3u8 清单: {len(starts)} 个分片，时长 {duration:.1f} 秒 ({current})')
        return starts, duration
    raise RuntimeError('m3u8 主清单层级过深，无法解析时长')


class DownloadStatus(Enum):
    """下载状态枚举"""
    PENDING = "等待中"
    DOWNLOADING = "下载中"
    PAUSED = "已暂停"
    TRANSCODING = "转码中"
    COMPLETED = "已完成"
    FAILED = "失败"
    CANCELLED = "已取消"


class DownloadType(Enum):
    """下载类型枚举"""
    YT_DLP = "yt-dlp"
    N_M3U8DL_RE = "N_m3u8DL-RE"
    Capture_M3U8 ='Capture_M3U8'


class DownloadTask:
    """下载任务类"""
    
    def __init__(self, task_id: int, url: str, custom_name: str = "", headers: Optional[dict] = None,
                 skip_start=0, skip_end=0, exact_cut: bool = False):
        """
        初始化下载任务

        Args:
            task_id: 任务 ID
            url: 视频链接
            custom_name: 自定义视频名称
            headers: 附加请求头（如 Referer、User-Agent），webhook 推送场景使用
            skip_start: 跳过开头秒数（传输层不下载）
            skip_end: 跳过结尾秒数（传输层不下载）
            exact_cut: yt-dlp 是否在切点强制关键帧（重编码，更精确）
        """
        self.task_id = task_id
        self.url = url
        self.custom_name = custom_name
        self.headers = headers or {}
        self.skip_start = parse_skip_seconds(skip_start)
        self.skip_end = parse_skip_seconds(skip_end)
        self.exact_cut = bool(exact_cut)
        self.status = DownloadStatus.PENDING
        self.progress = 0.0  # 进度百分比 (0-100)
        self.download_type: Optional[DownloadType] = None
        self.video_name = ""
        self.error_message = ""
        self.process: Optional[subprocess.Popen] = None
        self.lock = threading.Lock()
        
        # 日志记录器
        self.logger = LogManager()
        self.config = ConfigManager()
    
    def update_status(self, status: DownloadStatus):
        """更新任务状态（线程安全），状态未变化时跳过冗余日志"""
        with self.lock:
            if self.status == status:
                return
            self.status = status
            self.logger.info(f"任务 {self.task_id} 状态更新为: {status.value}")
    
    def should_resume(self) -> bool:
        """任务是否仍应执行（被取消或无需下载时返回 False）"""
        with self.lock:
            return self.status not in (DownloadStatus.CANCELLED,)
    
    def update_progress(self, progress: float):
        """更新下载进度（线程安全）"""
        with self.lock:
            self.progress = max(0.0, min(100.0, progress))
    
    def get_status(self) -> DownloadStatus:
        """获取任务状态（线程安全）"""
        with self.lock:
            return self.status
    
    def get_progress(self) -> float:
        """获取下载进度（线程安全）"""
        with self.lock:
            return self.progress
    
    def to_dict(self) -> dict:
        """转换为字典（用于 API 响应）"""
        return {
            'task_id': self.task_id,
            'url': self.url,
            'custom_name': self.custom_name,
            'video_name': self.video_name,
            'status': self.status.value,
            'progress': round(self.progress, 2),
            'download_type': self.download_type.value if self.download_type else None,
            'skip_start': self.skip_start,
            'skip_end': self.skip_end,
            'exact_cut': self.exact_cut,
            'error_message': self.error_message
        }


class DownloadEngine:
    """下载引擎 - 智能选择下载工具"""
    
    def __init__(self):
        """初始化下载引擎"""
        self.config = ConfigManager()
        self.logger = LogManager()
    
    def detect_download_type(self, url: str) -> DownloadType:
        """
        检测视频链接类型，决定使用哪种下载工具
        
        Args:
            url: 视频链接
            
        Returns:
            DownloadType: 下载类型
        """
        url_lower = url.lower()
        # 直链媒体文件（含 m3u8 流）：直接交给对应下载器，避免误走页面抓取
        if re.search(r'\.m3u8([?#].*)?$', url_lower) or re.search(r'\.m3u8[/?#]', url_lower):
            self.logger.info(f"检测到 m3u8 链接，使用 N_m3u8DL-RE: {url}")
            return DownloadType.N_M3U8DL_RE
        if re.search(r'\.(mp4|mkv|flv|avi|mov|webm|ts)([?#].*)?$', url_lower):
            self.logger.info(f"检测到直链媒体文件，使用 yt-dlp: {url}")
            return DownloadType.YT_DLP
        if "youtube.com" in url_lower or "youtu.be" in url_lower or "douyin" in url_lower or "bilibili.com" in url_lower:
            self.logger.info(f"检测到普通视频链接，使用 yt-dlp: {url}")
            return DownloadType.YT_DLP
        # 其他情况使用页面抓取（Playwright 解析 m3u8）
        self.logger.info(f"未识别为直链，使用规则抓取页面链接：{url}")
        return DownloadType.Capture_M3U8
    
    def download(self, task: DownloadTask, progress_callback: Optional[Callable] = None):
        """
        执行下载任务
        
        Args:
            task: 下载任务对象
            progress_callback: 进度回调函数
        """
        try:
            # 入口检查：任务在排队期间可能已被取消，此时不应再启动下载
            if not task.should_resume():
                self.logger.info(f"任务 {task.task_id} 已被取消，跳过下载")
                return

            # 检测下载类型（使用解析后的URL）
            task.download_type = self.detect_download_type(task.url)
            
            # 根据类型选择下载方法
            if task.download_type == DownloadType.YT_DLP:
                self._download_with_yt_dlp(task, progress_callback)
            elif task.download_type == DownloadType.N_M3U8DL_RE:
                self._download_with_n_m3u8dl_re(task, progress_callback)
            elif task.download_type == DownloadType.Capture_M3U8:
                self._download_with_capture_m3u8(task, progress_callback)
            else:
                raise ValueError(f"未知的下载类型: {task.download_type}")
            
        except Exception as e:
            # 任务已被取消时不覆盖状态（避免取消后仍显示为失败）
            if task.get_status() in (DownloadStatus.DOWNLOADING, DownloadStatus.PENDING):
                self.logger.error(f"任务 {task.task_id} 下载失败: {str(e)}")
                task.error_message = str(e)
                task.update_status(DownloadStatus.FAILED)
            else:
                self.logger.warning(f"任务 {task.task_id} 下载过程中被取消，忽略异常: {str(e)}")
    
    def _download_with_yt_dlp(self, task: DownloadTask, progress_callback: Optional[Callable] = None):
        """
        使用 yt-dlp 下载视频
        
        Args:
            task: 下载任务对象
            progress_callback: 进度回调函数
        """
        save_dir = self.config.get_save_directory()
        cookies_file = self.config.get_cookies_file()
        # 统一解析：运行时工具目录 → config.ini → PATH（含下载前按需安装的新路径）
        ffmpeg_path = resolve_tool('ffmpeg', self.config)

        # 分段下载：yt-dlp 的 --download-sections 必须借助 ffmpeg 定位并截取片段，
        # 缺 ffmpeg 时直接失败，避免静默退化成完整下载。
        skip_start = parse_skip_seconds(task.skip_start)
        skip_end = parse_skip_seconds(task.skip_end)
        section = None
        if skip_start > 0 or skip_end > 0:
            ffmpeg_explicit = bool(ffmpeg_path) and (os.sep in ffmpeg_path or '/' in ffmpeg_path)
            ffprobe_path = resolve_tool('ffprobe')
            if not ffmpeg_explicit and shutil.which('ffmpeg', path=build_child_env().get('PATH', '')) is None:
                message = '分段下载依赖 FFmpeg，请先在主页状态条下载 FFmpeg 或配置其路径，完成后再重试'
                task.error_message = message
                task.update_status(DownloadStatus.FAILED)
                self.logger.error(f"任务 {task.task_id}: {message}")
                return

            # 跳结尾必须知道总时长：yt-dlp 对直链不提供 duration，负数结尾会让
            # ffmpeg 收到 -t 负值而失败。先用 ffprobe 探测，拿不到就明确失败。
            duration = None
            if skip_end > 0:
                duration = probe_video_duration(task.url, task.headers, self.logger)
                if duration is None:
                    message = '无法确定视频时长，跳过后 N 秒需要站点提供时长信息（直链请确认 ffprobe 可访问该地址）'
                    task.error_message = message
                    task.update_status(DownloadStatus.FAILED)
                    self.logger.error(f"任务 {task.task_id}: {message}")
                    return
                if duration - skip_end <= skip_start:
                    message = (
                        f'跳过参数无效：可下载区间为空（时长 {duration:.1f} 秒，'
                        f'跳过开头 {skip_start:.1f} 秒、结尾 {skip_end:.1f} 秒）'
                    )
                    task.error_message = message
                    task.update_status(DownloadStatus.FAILED)
                    self.logger.error(f"任务 {task.task_id}: {message}")
                    return

            section = build_ytdlp_section(skip_start, skip_end, duration)
            if section:
                self.logger.info(f"任务 {task.task_id} 分段下载区间: {section}（时长 {duration or '未知'}）")

        # 构建 yt-dlp 命令：工具目录里的独立二进制优先，其次配置路径 / 系统 PATH
        cmd = [resolve_ytdlp(self.config)]
        
        # 设置输出目录和文件名模板（自定义名称先净化，防止路径穿越/模板注入）
        if task.custom_name:
            safe_name = sanitize_filename(task.custom_name)
            output_template = os.path.join(save_dir, f'{safe_name}.%(ext)s')
        else:
            output_template = os.path.join(save_dir, '%(title)s.%(ext)s')
        
        cmd.extend([
            '--output', output_template,
            '--merge-output-format', 'mp4',  # 合并为 mp4 格式
            '--no-playlist',  # 不下载播放列表
            '--newline',  # 每行输出
        ])

        if section:
            cmd.extend(['--download-sections', section])
            if task.exact_cut:
                # 精确切点：强制在切口重编码（慢），默认关键点对齐以保留速度优势
                cmd.append('--force-keyframes-at-cuts')
                self.logger.info(f"任务 {task.task_id} 启用精确切点（--force-keyframes-at-cuts）")

        # 添加 cookies（如果配置了）
        if cookies_file and os.path.exists(cookies_file):
            cmd.extend(['--cookies', cookies_file])
        
        # 透传 FFmpeg 位置：显式路径（运行时工具目录/配置）才传给 yt-dlp；
        # 裸名 'ffmpeg' 表示走系统 PATH，yt-dlp 自身可解析，无需重复指定。
        if ffmpeg_path and (os.sep in ffmpeg_path or '/' in ffmpeg_path):
            cmd.extend(['--ffmpeg-location', ffmpeg_path])
        
        # 透传 webhook 抓取到的请求头（防盗链站点必需，如 Referer）
        for key, value in (task.headers or {}).items():
            if value and key.lower() in ('referer', 'user-agent', 'origin', 'cookie'):
                cmd.extend(['--add-header', f'{key}: {value}'])
        
        # 添加视频链接
        cmd.append(task.url)
        
        self.logger.info(f"开始 yt-dlp 下载: {' '.join(cmd)}")
        task.update_status(DownloadStatus.DOWNLOADING)
        
        # 执行下载
        try:
            task.process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='ignore',
                env=build_child_env(),
                **subprocess_kwargs()
            )
            
            # 读取输出并解析进度
            for line in task.process.stdout:
                if not task.should_resume():
                    break
                
                line = line.strip()
                
                # 解析进度信息
                if '[download]' in line and '%' in line:
                    # 尝试提取进度百分比
                    match = re.search(r'(\d+\.?\d*)%', line)
                    if match:
                        progress = float(match.group(1))
                        task.update_progress(progress)
                        
                        # 调用进度回调
                        if progress_callback:
                            progress_callback(task.task_id, progress)
                
                # 提取视频名称
                if '[download] Destination:' in line:
                    filename = line.split('Destination:')[-1].strip()
                    task.video_name = os.path.basename(filename)
                    self.logger.debug(f"yt-dlp 目标文件: {task.video_name}")
                elif line and not line.endswith('%'):
                    # 仅记录非进度行，避免进度刷新刷爆日志
                    self.logger.debug(f"yt-dlp 输出: {line[:300]}")
            
            # 等待进程结束
            return_code = task.process.wait()
            
            if task.get_status() == DownloadStatus.CANCELLED:
                self.logger.info(f"任务 {task.task_id} 已取消")
            elif task.get_status() == DownloadStatus.PAUSED:
                self.logger.info(f"任务 {task.task_id} 已暂停")
            elif return_code == 0:
                task.update_progress(100.0)
                task.update_status(DownloadStatus.COMPLETED)
                self.logger.info(f"任务 {task.task_id} 下载完成")
                # 检查是否需要转换为MP4（转码函数内部会切换 TRANSCODING → COMPLETED）
                if self.config.get_convert_to_mp4():
                    self._convert_to_mp4_if_needed(task, save_dir)
            else:
                task.update_status(DownloadStatus.FAILED)
                task.error_message = f"yt-dlp 退出码: {return_code}"
                self.logger.error(f"任务 {task.task_id} 下载失败，退出码: {return_code}")
        
        except Exception as e:
            self.logger.error(f"yt-dlp 下载异常: {str(e)}")
            task.error_message = str(e)
            task.update_status(DownloadStatus.FAILED)
    
    @staticmethod
    def _find_downloaded_file(save_dir: str, video_name: str) -> Optional[str]:
        """在保存目录中查找以 video_name 为准的非空成品文件。

        N_m3u8DL-RE 输出名形如 ``<name>.mp4`` / ``<name>.mkv`` / ``<name>.ts``；
        开启 mux 时也可能直接是 ``<name>.mp4``。用它作为"进程退出码 0 但可能
        什么都没下"的最终防线。排除 .part / .tmp 等中间文件。
        """
        if not os.path.isdir(save_dir):
            return None
        intermediates = ('.part', '.tmp', '. downloading', '.json')
        try:
            for entry in os.listdir(save_dir):
                if entry.startswith('.') or entry.endswith(intermediates):
                    continue
                if not entry.startswith(video_name):
                    continue
                tail = entry[len(video_name):]
                if not tail.startswith('.'):
                    continue
                path = os.path.join(save_dir, entry)
                if os.path.isfile(path) and os.path.getsize(path) > 0:
                    return path
        except OSError:
            return None
        return None

    def _download_with_n_m3u8dl_re(self, task: DownloadTask, progress_callback: Optional[Callable] = None):
        """
        使用 N_m3u8DL-RE 下载视频
        
        Args:
            task: 下载任务对象
            progress_callback: 进度回调函数
        """
        save_dir = self.config.get_save_directory()
        n_m3u8dl_re_path = resolve_tool('n_m3u8dl_re', self.config)
        
        # N_m3u8DL-RE 启动时会强制检查 ffmpeg，找不到直接抛 FileNotFoundException。
        # 运行时下载的 ffmpeg 位于 XLVIDEO_TOOLS_DIR，不在系统 PATH 中，必须显式传入或注入 PATH。
        ffmpeg_path = resolve_tool('ffmpeg', self.config)
        ffmpeg_is_explicit = bool(ffmpeg_path) and (os.sep in ffmpeg_path or '/' in ffmpeg_path)
        if not ffmpeg_is_explicit and shutil.which('ffmpeg', path=build_child_env().get('PATH', '')) is None:
            message = '未检测到 FFmpeg，m3u8 下载依赖 ffmpeg。请先在主页状态条点击「下载 FFmpeg」，完成后再重试'
            task.error_message = message
            task.update_status(DownloadStatus.FAILED)
            self.logger.error(f"任务 {task.task_id}: {message}")
            return

        if not (os.sep in n_m3u8dl_re_path or '/' in n_m3u8dl_re_path):
            if shutil.which(n_m3u8dl_re_path, path=build_child_env(self.config).get('PATH', '')) is None:
                message = (
                    '未检测到 N_m3u8DL-RE，m3u8 下载无法继续。'
                    '请到「设置 → N_m3u8DL-RE」下载，或指定包含该程序的目录'
                )
                task.error_message = message
                task.update_status(DownloadStatus.FAILED)
                self.logger.error(f"任务 {task.task_id}: {message}")
                return

        # 分段下载：N_m3u8DL-RE 的 --custom-range 需要明确的起止点，先读清单时长。
        # 直播清单（无 ENDLIST）和解析失败的情况直接失败，不静默下载完整视频。
        custom_range = None
        if task.skip_start > 0 or task.skip_end > 0:
            try:
                probe_headers = dict(task.headers or {})
                if not probe_headers.get('User-Agent') and self.config.get_user_agent():
                    probe_headers['User-Agent'] = self.config.get_user_agent()
                if not probe_headers.get('Referer') and self.config.get_referer():
                    probe_headers['Referer'] = self.config.get_referer()
                segments = fetch_m3u8_segments(task.url, probe_headers, self.logger)
                custom_range, error = build_custom_range(task.skip_start, task.skip_end, segments)
                if error:
                    raise RuntimeError(error)
            except Exception as exc:
                message = f'分段下载参数无法应用: {exc}'
                task.error_message = message
                task.update_status(DownloadStatus.FAILED)
                self.logger.error(f"任务 {task.task_id}: {message}")
                return
            self.logger.info(f"任务 {task.task_id} 分段下载范围: {custom_range}")

        # 使用自定义名称（先净化），如果没有则使用默认名称
        video_name = sanitize_filename(task.custom_name) if task.custom_name else f"video_{task.task_id}"
        
        # 构建 N_m3u8DL-RE 命令：自定义目录 > 默认 tools > 旧配置 > PATH
        if n_m3u8dl_re_path and (os.sep in n_m3u8dl_re_path or '/' in n_m3u8dl_re_path):
            cmd = [n_m3u8dl_re_path]
        else:
            cmd = [n_m3u8dl_re_path or 'N_m3u8DL-RE']
        
        cmd.extend([
            task.url,
            '--save-dir', save_dir,
            '--save-name', video_name,
            '--auto-select',  # 自动选择最佳质量
            '--binary-merge',  # 二进制合并
        ])

        if custom_range:
            cmd.extend(['--custom-range', custom_range])

        # 显式指定 ffmpeg：避免 N_m3u8DL-RE 仅从 PATH 查找时找不到 /app/tools 下的二进制
        if ffmpeg_is_explicit:
            cmd.extend(['--ffmpeg-binary-path', ffmpeg_path])
        
        # 透传 webhook 抓取到的请求头（防盗链站点必需）
        for key, value in (task.headers or {}).items():
            if value and key.lower() in ('referer', 'user-agent', 'origin', 'cookie'):
                cmd.extend(['-H', f'{key}: {value}'])
        
        # 如果配置了转换为MP4，添加 mux 参数直接输出MP4格式
        if self.config.get_convert_to_mp4():
            cmd.extend([
                '--mux-after-done', 'format=mp4',  # 下载完成后混流为MP4
            ])
        
        self.logger.info(f"开始 N_m3u8DL-RE 下载: {' '.join(cmd)}")
        task.update_status(DownloadStatus.DOWNLOADING)
        task.video_name = video_name
        
        # 执行下载
        try:
            task.process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='ignore',
                env=build_child_env(),
                **subprocess_kwargs()
            )
            
            # 读取输出并解析进度
            key_error = False
            key_error_detail = ''
            # N_m3u8DL-RE 在某些失败场景（如 custom-range 选中 0 段）会打印
            # "ERROR: Failed" 却以退出码 0 结束，必须主动识别，否则误报成功。
            process_error = ''
            for line in task.process.stdout:
                if not task.should_resume():
                    break
                
                line = line.strip()
                
                # 捕获下载器自报的错误行（形如 "16:42:11 ERROR: Failed"）
                if not process_error:
                    match_err = re.search(r'\bERROR\s*:\s*(.+)', line, re.IGNORECASE)
                    if match_err and 'Failed to get KEY' not in line:
                        process_error = match_err.group(1).strip()[:200]

                # 解析进度信息
                if '%' in line:
                    match = re.search(r'(\d+\.?\d*)%', line)
                    if match:
                        progress = float(match.group(1))
                        task.update_progress(progress)
                        
                        # 调用进度回调
                        if progress_callback:
                            progress_callback(task.task_id, progress)
                elif line:
                    # 密钥获取失败后继续下载只会得到无法解密的文件，立即终止避免浪费时间
                    if 'Failed to get KEY' in line or '获取KEY失败' in line:
                        key_error = True
                        key_error_detail = line[:200]
                        self.logger.error(
                            f"任务 {task.task_id}: N_m3u8DL-RE 无法获取密钥，终止下载 - {key_error_detail}"
                        )
                        if task.process and task.process.poll() is None:
                            task.process.terminate()
                            break
                    # 仅记录非进度行，避免进度刷新刷爆日志
                    self.logger.debug(f"N_m3u8DL-RE 输出: {line[:300]}")
            
            # 等待进程结束
            return_code = task.process.wait()
            
            if task.get_status() == DownloadStatus.CANCELLED:
                self.logger.info(f"任务 {task.task_id} 已取消")
            elif task.get_status() == DownloadStatus.PAUSED:
                self.logger.info(f"任务 {task.task_id} 已暂停")
            elif key_error:
                task.update_status(DownloadStatus.FAILED)
                task.error_message = (
                    'N_m3u8DL-RE 无法获取 AES-128 密钥，下载已中止。'
                    '请确认密钥地址可访问，或检查播放列表的加密方式'
                )
                self.logger.error(f"任务 {task.task_id}: {task.error_message}")
            elif process_error:
                # 下载器自报失败（即使退出码为 0，也不能当成功）
                task.update_status(DownloadStatus.FAILED)
                task.error_message = f'N_m3u8DL-RE 下载失败: {process_error}'
                self.logger.error(f"任务 {task.task_id}: {task.error_message}")
            elif return_code == 0:
                # 最终防线：确认确实产出了非空视频文件（含分段区间无匹配的场景）
                if not self._find_downloaded_file(save_dir, video_name):
                    task.update_status(DownloadStatus.FAILED)
                    task.error_message = 'N_m3u8DL-RE 报告完成，但未找到输出文件（分段区间可能无匹配分片）'
                    self.logger.error(f"任务 {task.task_id}: {task.error_message}")
                    return
                task.update_progress(100.0)

                # 检查是否需要转换为MP4
                if self.config.get_convert_to_mp4():
                    # 需要转码，先设置为转码中状态
                    task.update_status(DownloadStatus.TRANSCODING)
                    self._convert_to_mp4_if_needed(task, save_dir)
                else:
                    # 不需要转码，直接设置为已完成
                    task.update_status(DownloadStatus.COMPLETED)
                    self.logger.info(f"任务 {task.task_id} 下载完成")
            else:
                task.update_status(DownloadStatus.FAILED)
                task.error_message = f"N_m3u8DL-RE 退出码: {return_code}"
                self.logger.error(f"任务 {task.task_id} 下载失败，退出码: {return_code}")
        
        except Exception as e:
            self.logger.error(f"N_m3u8DL-RE 下载异常: {str(e)}")
            task.error_message = str(e)
            task.update_status(DownloadStatus.FAILED)

    def _download_with_capture_m3u8(self, task: DownloadTask, progress_callback: Optional[Callable] = None):
        """
        通过捕获页面 m3u8 链接后下载视频
        
        Args:
            task: 下载任务对象
            progress_callback: 进度回调函数
        """
        import asyncio
        from xlvideo.m3u8_tool import M3U8Parser
        
        try:
            self.logger.info(f"开始解析页面获取 m3u8 链接: {task.url}")
            task.update_status(DownloadStatus.DOWNLOADING)
            
            # 创建 M3U8Parser 实例
            parser = M3U8Parser()
            
            # 使用 asyncio 运行异步解析方法
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                results = loop.run_until_complete(parser.parse_m3u8_links(task.url))
            finally:
                loop.close()
            
            if not results:
                raise Exception("未能从页面中解析到 m3u8 链接")
            
            # 解析结果已按优先级排序（master playlist 优先、分片数多的优先），取第一条
            m3u8_url, video_title = results[0]
            
            self.logger.info(f"成功解析到 m3u8 链接: {m3u8_url}")
            self.logger.info(f"视频标题: {video_title}")
            
            # 解析期间任务可能已被取消
            if not task.should_resume():
                self.logger.info(f"任务 {task.task_id} 已取消，放弃下载")
                return
            
            # 如果没有自定义名称，使用解析到的标题（净化，防止非法字符）
            if not task.custom_name and video_title and video_title != "未知标题":
                task.custom_name = sanitize_filename(video_title)
                task.video_name = task.custom_name
            
            # 更新任务的 URL 为 m3u8 链接
            original_url = task.url
            task.url = m3u8_url
            
            # 调用 N_m3u8DL-RE 进行下载
            self.logger.info(f"使用 N_m3u8DL-RE 下载 m3u8 流")
            self._download_with_n_m3u8dl_re(task, progress_callback)
            
        except Exception as e:
            self.logger.error(f"捕获 m3u8 下载失败: {str(e)}")
            if task.get_status() == DownloadStatus.DOWNLOADING:
                task.error_message = f"解析 m3u8 失败: {str(e)}"
                task.update_status(DownloadStatus.FAILED)

    def _convert_to_mp4_if_needed(self, task: DownloadTask, save_dir: str):
        """
        如果视频不是MP4格式，则转换为MP4
        Args:
            task: 下载任务对象
            save_dir: 保存目录
        """
        try:
            import glob
            # 仅按本任务的实际文件名查找（不扫描目录，避免误处理其他任务/无关文件）
            task.update_status(DownloadStatus.TRANSCODING)
            pattern = os.path.join(save_dir, f"{task.video_name}.*")
            files = glob.glob(pattern)

            if not files:
                self.logger.warning(
                    f"任务 {task.task_id}: 未找到预期文件 {task.video_name}，"
                    f"跳过转码（保留原始文件，不做目录级兜底）"
                )
                task.update_status(DownloadStatus.COMPLETED)
                return

            # 获取最新的文件
            video_file = max(files, key=os.path.getmtime)
            file_ext = os.path.splitext(video_file)[1].lower()
            
            # 如果已经是MP4格式，不需要转换
            if file_ext == '.mp4':
                self.logger.info(f"任务 {task.task_id}: 文件已是MP4格式，无需转换")
                task.update_status(DownloadStatus.COMPLETED)
                return
                
            # 统一解析 FFmpeg 路径：运行时工具目录 → config.ini → PATH
            ffmpeg_path = resolve_tool('ffmpeg', self.config)
                
            # 构建输出文件路径（先转码到临时文件，成功后再替换，避免转换失败破坏原文件）
            output_file = os.path.splitext(video_file)[0] + '.mp4'
            # 保留 .mp4 扩展名，避免 ffmpeg 从 .tmp 无法推断封装格式
            temp_output = build_temp_output_path(output_file)
            self.logger.info(f"任务 {task.task_id}: 开始将 {file_ext} 转换为 MP4...")
            self.logger.info(f"源文件: {video_file}")
            self.logger.info(f"目标文件: {output_file}")

            # 构建FFmpeg命令
            cmd = [
                ffmpeg_path,
                '-i', video_file,
                '-c', 'copy',
                '-movflags', '+faststart',
                '-y',
                temp_output
            ]

            # 执行转换
            result = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='ignore',
                env=build_child_env(),
                **subprocess_kwargs()
            )

            if result.returncode == 0 and os.path.exists(temp_output):
                # 转码成功：临时文件转正，再删除原文件
                os.replace(temp_output, output_file)
                self.logger.info(f"任务 {task.task_id}: 成功转换为MP4: {output_file}")
                try:
                    os.remove(video_file)
                    self.logger.info(f"任务 {task.task_id}: 已删除原文件 {video_file}")
                except Exception as e:
                    self.logger.warning(f"任务 {task.task_id}: 删除原文件失败: {str(e)}")

                # 转码完成，更新为已完成状态
                task.update_status(DownloadStatus.COMPLETED)
                self.logger.info(f"任务 {task.task_id} 转码完成")
            else:
                self.logger.error(f"任务 {task.task_id}: 转换失败，返回码: {result.returncode}")
                self.logger.error(f"FFmpeg 输出: {result.stdout}")
                # 清理残留的临时文件
                try:
                    if os.path.exists(temp_output):
                        os.remove(temp_output)
                except OSError:
                    pass
                # 转码失败，也标记为已完成（因为原始文件还在）
                task.update_status(DownloadStatus.COMPLETED)
                self.logger.warning(f"任务 {task.task_id}: 转码失败，但保留原始文件")

        except Exception as e:
            self.logger.error(f"任务 {task.task_id}: 转换MP4时出错: {str(e)}")
            # 转码异常，也标记为已完成（因为原始文件还在）
            task.update_status(DownloadStatus.COMPLETED)
            self.logger.warning(f"任务 {task.task_id}: 转码异常，但保留原始文件")

    def pause_task(self, task: DownloadTask):
        """
        暂停下载任务（终止进程；当前为停止语义，无续传能力）
        
        Args:
            task: 下载任务对象
        """
        if task.process and task.process.poll() is None:
            try:
                task.process.terminate()
                task.update_status(DownloadStatus.PAUSED)
                self.logger.info(f"任务 {task.task_id} 已暂停")
            except Exception as e:
                self.logger.error(f"暂停任务 {task.task_id} 失败: {str(e)}")
    
    def cancel_task(self, task: DownloadTask):
        """
        取消下载任务：下载中终止进程；排队/暂停中直接标记取消。
        无论进程是否存在都会置为 CANCELLED，配合 download() 入口检查，
        保证排队中的任务被取消后不会再启动。
        
        Args:
            task: 下载任务对象
        """
        if task.process and task.process.poll() is None:
            try:
                task.process.terminate()
            except Exception as e:
                self.logger.error(f"终止任务 {task.task_id} 进程失败: {str(e)}")
        task.update_status(DownloadStatus.CANCELLED)
        self.logger.info(f"任务 {task.task_id} 已取消")
