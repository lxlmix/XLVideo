"""
视频剪辑模块

提供批量视频裁剪（删除开头/结尾秒数）与软字幕写入能力。
任务体系独立于下载任务（DownloadTask），避免语义混杂。
"""
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from enum import Enum
from typing import List, Optional, Callable

from xlvideo.config import ConfigManager
from xlvideo.logger import LogManager
from xlvideo.tools_manager import build_child_env, resolve_tool, subprocess_kwargs


def build_temp_output_path(final_path: str) -> str:
    """生成保留原扩展名的临时输出路径。

    ffmpeg 依据输出文件名最后一个扩展名推断封装格式；直接写 ``xxx.mp4.tmp``
    会以 ``.tmp`` 结尾，导致 exit code 234（Unable to choose an output format）。
    改为 ``xxx.tmp.mp4`` 后，ffmpeg 仍能识别为 mp4，成功后再原子替换回正式文件名。
    """
    base, ext = os.path.splitext(final_path)
    if ext:
        return f'{base}.tmp{ext}'
    return final_path + '.tmp'


class ClipStatus(Enum):
    """剪辑任务状态"""
    PENDING = '等待中'
    CLIPPING = '处理中'
    COMPLETED = '已完成'
    FAILED = '失败'
    CANCELLED = '已取消'


class ClipMode(Enum):
    """裁剪处理模式"""
    STREAM_COPY = 'stream_copy'   # 流复制：快，关键帧对齐
    REENCODE = 'reencode'         # 重新编码：精确，耗时较长


# 同名字幕扩展名查找优先级
SUBTITLE_EXTS = ['.srt', '.ass', '.ssa', '.vtt']

# 支持的视频扩展名
VIDEO_EXTS = {'.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.m4v', '.ts', '.webm'}


class ClipTask:
    """单个视频剪辑任务"""

    def __init__(self, task_id: int, input_path: str, trim_start: float, trim_end: float,
                 mode: ClipMode, subtitle_path: Optional[str] = None, output_path: str = '',
                 duration: float = 0.0, enable_subtitle: bool = False):
        self.task_id = task_id
        self.input_path = input_path
        self.video_name = os.path.basename(input_path)
        self.trim_start = trim_start
        self.trim_end = trim_end
        self.mode = mode
        self.enable_subtitle = bool(enable_subtitle)
        self.subtitle_path = subtitle_path
        self.output_path = output_path
        self.duration = duration
        self.status = ClipStatus.PENDING
        self.progress = 0.0
        self.error_message = ''
        self.warning_message = ''
        self.process: Optional[subprocess.Popen] = None
        self.lock = threading.Lock()

    def update_status(self, status: ClipStatus):
        with self.lock:
            if self.status != status:
                self.status = status

    def update_progress(self, progress: float):
        with self.lock:
            self.progress = max(0.0, min(100.0, float(progress)))

    def should_resume(self) -> bool:
        with self.lock:
            return self.status != ClipStatus.CANCELLED

    def to_dict(self) -> dict:
        with self.lock:
            return {
                'task_id': self.task_id,
                'input_path': self.input_path,
                'video_name': self.video_name,
                'output_path': self.output_path,
                'trim_start': self.trim_start,
                'trim_end': self.trim_end,
                'mode': self.mode.value,
                'enable_subtitle': self.enable_subtitle,
                'subtitle_path': self.subtitle_path,
                'status': self.status.value,
                'progress': round(self.progress, 2),
                'error_message': self.error_message,
                'warning_message': self.warning_message,
            }


class ClipProcessor:
    """剪辑执行器：ffprobe 探测、字幕查找、ffmpeg 命令构造与执行"""

    # 字幕编码映射：MP4 容器仅支持 mov_text，MKV 可原样内嵌
    SUB_CODEC_MP4 = 'mov_text'
    SUB_CODEC_MKV = 'copy'

    def __init__(self, config: ConfigManager = None, logger: LogManager = None):
        self.config = config or ConfigManager()
        self.logger = logger or LogManager()

    @property
    def _ffmpeg(self) -> str:
        """按需解析 ffmpeg 路径，确保运行时安装后立即可用（不缓存启动时的缺失状态）"""
        return resolve_tool('ffmpeg', self.config)

    @property
    def _ffprobe(self) -> str:
        """按需解析 ffprobe 路径：取 ffmpeg 同目录兄弟文件，避免误用 ffmpeg 路径"""
        return resolve_tool('ffprobe', self.config)

    def get_duration(self, video_path: str) -> float:
        """用 ffprobe 读取视频时长（秒），失败抛异常"""
        cmd = [
            self._ffprobe,
            '-v', 'error',
            '-show_entries', 'format=duration',
            '-of', 'default=noprint_wrappers=1:nokey=1',
            video_path
        ]
        result = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', errors='ignore',
            **subprocess_kwargs()
        )
        if result.returncode != 0:
            raise RuntimeError(f'ffprobe 读取时长失败: {result.stderr.strip()[:200]}')
        match = re.search(r'(\d+\.?\d*)', result.stdout)
        if not match:
            raise RuntimeError('无法解析视频时长')
        return float(match.group(1))

    def find_subtitle(self, video_path: str) -> Optional[str]:
        """在视频同目录按优先级查找同名字幕文件"""
        base = os.path.splitext(os.path.basename(video_path))[0]
        directory = os.path.dirname(video_path)
        for ext in SUBTITLE_EXTS:
            candidate = os.path.join(directory, base + ext)
            if os.path.isfile(candidate):
                return candidate
        return None

    def find_all_subtitles(self, video_path: str) -> List[str]:
        """查找同目录下全部同名字幕（用于提示多字幕情况）"""
        base = os.path.splitext(os.path.basename(video_path))[0]
        directory = os.path.dirname(video_path)
        found = []
        for name in os.listdir(directory):
            nbase, ext = os.path.splitext(name)
            if nbase == base and ext.lower() in SUBTITLE_EXTS:
                found.append(os.path.join(directory, name))
        # 按 SUBTITLE_EXTS 优先级排序
        found.sort(key=lambda p: SUBTITLE_EXTS.index(os.path.splitext(p)[1].lower()))
        return found

    @staticmethod
    def build_output_path(input_path: str, used_paths: set) -> str:
        """生成不冲突的输出路径：原名 + _edited，冲突则追加 _1/_2…"""
        directory, filename = os.path.split(input_path)
        base, ext = os.path.splitext(filename)
        candidate = os.path.join(directory, f'{base}_edited{ext}')
        index = 1
        while os.path.exists(candidate) or candidate in used_paths:
            candidate = os.path.join(directory, f'{base}_edited_{index}{ext}')
            index += 1
        used_paths.add(candidate)
        return candidate

    def _subtitle_codec(self, output_path: str) -> str:
        """根据输出容器选择字幕编码"""
        ext = os.path.splitext(output_path)[1].lower()
        if ext in ('.mkv',):
            return self.SUB_CODEC_MKV
        # MP4/MOV/M4V 及其他容器统一用 mov_text（MOV 容器同样基于 QuickTime）
        return self.SUB_CODEC_MP4

    def build_command(self, task: ClipTask, tmp_output: str) -> List[str]:
        """构造 ffmpeg 命令

        语义约定（与页面一致）：
        - 字幕是否写入完全由 enable_subtitle 开关决定，与处理模式（流复制/重新编码）解耦；
          两种模式写入的都是软字幕轨道，不做硬字幕压制。
        - 裁剪秒数均为 0 时视为「不执行视频剪辑」，强制走流复制 remux，
          避免为只写字幕的任务做无意义的重编码。
        """
        cmd = [
            self._ffmpeg,
            '-hide_banner',
            '-nostdin',
            '-y',
        ]

        use_subtitle = bool(task.enable_subtitle and task.subtitle_path)
        trim_enabled = task.trim_start > 0 or task.trim_end > 0
        # 无裁剪时一律 remux；有裁剪时按用户所选模式
        use_stream_copy = (not trim_enabled) or (task.mode == ClipMode.STREAM_COPY)

        # 裁剪：流复制用输入定位（-ss 在 -i 前），重编码用输出定位（更精确）
        if use_stream_copy:
            cmd.extend(['-ss', f'{task.trim_start:.3f}', '-i', task.input_path])
        else:
            cmd.extend(['-i', task.input_path, '-ss', f'{task.trim_start:.3f}'])

        # 软字幕输入（仅在开关开启且找到同名字幕时）
        if use_subtitle:
            cmd.extend(['-i', task.subtitle_path])

        # -t 为剩余时长（总时长 - 开头 - 结尾）；无裁剪时不加，避免截掉尾部
        if trim_enabled:
            duration = task.duration - task.trim_start - task.trim_end
            cmd.extend(['-t', f'{max(duration, 0.1):.3f}'])

        # 流映射：保留源视频全部轨道，字幕作为追加轨道
        cmd.extend(['-map', '0'])
        if use_subtitle:
            cmd.extend(['-map', '1:0'])

        if use_stream_copy:
            cmd.extend(['-c', 'copy'])
        else:
            cmd.extend(['-c:v', 'libx264', '-crf', '23', '-preset', 'medium', '-c:a', 'copy'])
        if use_subtitle:
            cmd.extend(['-c:s', self._subtitle_codec(task.output_path)])

        # 进度输出：pipe:1 便于解析 out_time_ms
        cmd.extend(['-progress', 'pipe:1', '-nostats', tmp_output])
        return cmd

    def execute(self, task: ClipTask):
        """执行剪辑任务（在线程池中调用）"""
        # 临时文件必须保留目标扩展名，否则 ffmpeg 无法推断封装格式（exit code 234）
        tmp_output = build_temp_output_path(task.output_path)
        try:
            if not task.should_resume():
                task.update_status(ClipStatus.CANCELLED)
                return

            task.update_status(ClipStatus.CLIPPING)
            task.update_progress(0)

            # 读取时长（预览阶段已探测，这里兜底重读）
            if not getattr(task, 'duration', 0):
                task.duration = self.get_duration(task.input_path)

            cmd = self.build_command(task, tmp_output)
            self.logger.info(f'剪辑任务 {task.task_id}: {" ".join(cmd)}')

            process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding='utf-8', errors='ignore', bufsize=1,
                env=build_child_env(),
                **subprocess_kwargs()
            )
            with task.lock:
                task.process = process

            total = task.duration - task.trim_start - task.trim_end
            for line in process.stdout:
                line = line.strip()
                if line.startswith('out_time_ms='):
                    try:
                        elapsed_ms = int(line.split('=', 1)[1])
                        if total > 0:
                            task.update_progress(elapsed_ms / 1000.0 / total * 100)
                    except (ValueError, ZeroDivisionError):
                        pass
                elif line.startswith('progress=') and line.endswith('end'):
                    task.update_progress(100)

            return_code = process.wait()
            with task.lock:
                task.process = None

            if return_code != 0:
                if task.status == ClipStatus.CANCELLED:
                    self._cleanup_tmp(tmp_output)
                    return
                stderr = process.stderr.read()
                raise RuntimeError(f'ffmpeg 退出码 {return_code}: {stderr[-400:]}')

            os.replace(tmp_output, task.output_path)
            task.update_progress(100)
            task.update_status(ClipStatus.COMPLETED)
            self.logger.info(f'剪辑任务 {task.task_id} 完成: {task.output_path}')

        except Exception as e:
            self._cleanup_tmp(tmp_output)
            with task.lock:
                task.error_message = str(e)
            task.update_status(ClipStatus.FAILED)
            self.logger.error(f'剪辑任务 {task.task_id} 失败: {str(e)}')

    @staticmethod
    def _cleanup_tmp(path: str):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


class ClipTaskManager:
    """剪辑任务管理器 - 单例，独立于下载任务管理器"""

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
        self.processor = ClipProcessor(self.config, self.logger)

        self.tasks: List[ClipTask] = []
        self.tasks_lock = threading.Lock()
        self.task_counter = 0
        self.counter_lock = threading.Lock()
        self.used_output_paths = set()

        self.executor: Optional[ThreadPoolExecutor] = None
        self._executor_shutdown = False
        self.max_workers = self.config.get_max_concurrent_tasks()

    def _get_next_task_id(self) -> int:
        with self.counter_lock:
            self.task_counter += 1
            return self.task_counter

    def add_task(self, task: ClipTask) -> ClipTask:
        """添加并提交剪辑任务"""
        with self.tasks_lock:
            self.tasks.append(task)
        self.logger.info(f'添加剪辑任务 {task.task_id}: {task.video_name}')
        self._submit_task(task)
        return task

    def _submit_task(self, task: ClipTask):
        if not task.should_resume():
            return
        if self.executor is None or self._executor_shutdown:
            self.max_workers = self.config.get_max_concurrent_tasks()
            self.executor = ThreadPoolExecutor(max_workers=self.max_workers)
            self._executor_shutdown = False
        self.executor.submit(self._execute_task, task)

    def _execute_task(self, task: ClipTask):
        try:
            self.processor.execute(task)
        except Exception as e:
            self.logger.error(f'剪辑任务 {task.task_id} 执行异常: {str(e)}')
            with task.lock:
                task.error_message = str(e)
            task.update_status(ClipStatus.FAILED)

    def get_task(self, task_id: int) -> Optional[ClipTask]:
        with self.tasks_lock:
            for task in self.tasks:
                if task.task_id == task_id:
                    return task
        return None

    def get_all_tasks(self) -> List[ClipTask]:
        with self.tasks_lock:
            return list(self.tasks)

    def cancel_task(self, task_id: int) -> bool:
        """取消任务：终止 ffmpeg 进程并标记取消"""
        task = self.get_task(task_id)
        if not task:
            return False
        with task.lock:
            if task.status not in (ClipStatus.PENDING, ClipStatus.CLIPPING):
                return False
            task.status = ClipStatus.CANCELLED  # 直接赋值，避免锁重入
            process = task.process
        if process:
            try:
                process.terminate()
            except OSError:
                pass
        return True

    def clear_completed(self, also_failed: bool = True) -> int:
        """清除已完成（及失败/取消）的任务记录，返回清除数量"""
        removable = {ClipStatus.COMPLETED, ClipStatus.CANCELLED}
        if also_failed:
            removable.add(ClipStatus.FAILED)
        with self.tasks_lock:
            before = len(self.tasks)
            self.tasks = [t for t in self.tasks if t.status not in removable]
            removed = before - len(self.tasks)
        self.logger.info(f'清除剪辑任务记录 {removed} 条')
        return removed

    def shutdown(self):
        if self.executor:
            self.executor.shutdown(wait=False)
            self._executor_shutdown = True
