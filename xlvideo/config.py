import os
import sys
import configparser
import threading


def _app_root() -> str:
    """应用根目录：打包后为 exe 所在目录，源码运行时为项目根。

    兼容两种打包器（与 xlvideo.tool_paths.app_dir() 同一规则，但不 import 该
    模块以避免循环导入）：
    - PyInstaller：设置 sys.frozen=True，sys.executable 即主 exe。
    - Nuitka：不设 sys.frozen，但注入 __compiled__ 全局；此时 sys.executable
      指向捆绑的 python.exe，真正的主 exe 在 sys.argv[0]。
    """
    is_packaged = bool(getattr(sys, 'frozen', False)) or '__compiled__' in globals()
    if getattr(sys, 'frozen', False) and sys.executable:
        return os.path.dirname(os.path.abspath(sys.executable))
    if is_packaged:
        if sys.argv and sys.argv[0]:
            return os.path.dirname(os.path.abspath(sys.argv[0]))
        if sys.executable:
            return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ConfigManager:
    """配置管理器 - 单例模式（线程安全）"""
    
    _instance = None
    _instance_lock = threading.Lock()
    _config = None
    
    def __new__(cls):
        """确保只有一个配置管理器实例（线程安全）"""
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._load_config()
        return cls._instance
    
    def _load_config(self):
        """加载配置文件"""
        self._config = configparser.ConfigParser()
        # 保护配置文件的写入（多个请求线程并发保存设置时防止写坏文件）
        self._write_lock = threading.Lock()
        
        # 配置文件路径：
        # - Docker 通过 XLVIDEO_CONFIG_DIR=/app/config 指定，config.ini 与 cookies txt 同处该目录
        # - 桌面端未设置该环境变量，保持项目根目录 config.ini，旧配置不失效
        config_dir = os.getenv('XLVIDEO_CONFIG_DIR', '').strip()
        if config_dir:
            config_dir = os.path.abspath(config_dir)
            os.makedirs(config_dir, exist_ok=True)
            config_path = os.path.join(config_dir, 'config.ini')
        else:
            config_path = os.path.join(_app_root(), 'config.ini')

        # 如果配置文件不存在，创建默认配置
        if not os.path.exists(config_path):
            self._create_default_config(config_path)
        
        # 读取配置文件
        self._config.read(config_path, encoding='utf-8')
        self.config_path = config_path
    
    def _create_default_config(self, config_path):
        """创建默认配置文件"""
        default_config = configparser.ConfigParser()
        
        # 下载配置
        default_config['download'] = {
            'save_directory': './downloads',
            'max_concurrent_tasks': '3',
            'convert_to_mp4': 'false'
        }
        
        # Cookies 配置
        default_config['cookies'] = {
            'cookies_file': ''
        }
        
        # FFmpeg 配置
        default_config['ffmpeg'] = {
            'ffmpeg_path': ''
        }
        
        # N_m3u8DL-RE 配置
        default_config['n_m3u8dl_re'] = {
            'n_m3u8dl_re_path': ''
        }

        # 外部工具目录（桌面端可选；为空时使用应用同级 tools 目录）
        default_config['tools'] = {
            'ffmpeg_dir': '',
            'ytdlp_dir': '',
            'n_m3u8dl_re_dir': ''
        }

        # Webhook 配置
        default_config['webhook'] = {
            'port': '5001'
        }

        # 请求头配置（可选，用于防盗链站点；为空则使用下载器默认）
        default_config['request'] = {
            'user_agent': '',
            'referer': ''
        }

        # yt-dlp 更新配置：auto_check 控制每日后台检查，last_check 记录上次检查时间
        default_config['ytdlp'] = {
            'auto_check': 'true',
            'last_check': ''
        }

        # 写入配置文件
        with open(config_path, 'w', encoding='utf-8') as f:
            default_config.write(f)
    
    def get(self, section, key, fallback=None):
        """
        获取配置项
        
        Args:
            section: 配置节名称
            key: 配置键名称
            fallback: 默认值
            
        Returns:
            配置值
        """
        try:
            return self._config.get(section, key)
        except (configparser.NoSectionError, configparser.NoOptionError):
            return fallback
    
    def getint(self, section, key, fallback=0):
        """获取整数类型配置项"""
        try:
            return self._config.getint(section, key)
        except (configparser.NoSectionError, configparser.NoOptionError, ValueError):
            return fallback
    
    def set(self, section, key, value):
        """
        设置配置项并立即保存到文件（线程安全）
        
        Args:
            section: 配置节名称
            key: 配置键名称
            value: 配置值
        """
        with self._write_lock:
            # 确保节存在
            if not self._config.has_section(section):
                self._config.add_section(section)
            
            # 设置值
            self._config.set(section, key, str(value))
            
            # 立即保存到文件
            with open(self.config_path, 'w', encoding='utf-8') as f:
                self._config.write(f)
    
    def get_default_save_dir(self):
        """获取默认保存目录（项目根/downloads），同时作为相对路径的解析基准"""
        return os.path.join(_app_root(), 'downloads')

    def get_save_directory(self):
        """获取下载保存目录

        绝对路径原样使用；相对路径以默认保存目录为基准解析。
        例如 Docker 下输入 video -> /app/downloads/video，输入 ./downloads -> /app/downloads。
        """
        save_dir = self.get('download', 'save_directory', './downloads')

        if os.path.isabs(save_dir):
            resolved = save_dir
        else:
            rel = str(save_dir).strip().replace('\\', '/')
            while rel.startswith('./'):
                rel = rel[2:]
            base = self.get_default_save_dir()
            # 兼容历史默认值 './downloads'：等价于默认保存目录本身
            resolved = base if rel in ('', 'downloads') else os.path.join(base, rel)

        # 确保目录存在
        os.makedirs(resolved, exist_ok=True)
        return resolved
    
    def get_max_concurrent_tasks(self):
        """获取最大并发任务数"""
        return self.getint('download', 'max_concurrent_tasks', 3)
    
    def get_config_dir(self):
        """获取配置文件所在目录（cookies txt 的默认位置）"""
        return os.path.dirname(os.path.abspath(self.config_path))

    def list_cookie_files(self):
        """列出配置目录下的 txt 文件（供设置页 Cookies 选择器使用）"""
        config_dir = self.get_config_dir()
        files = []
        try:
            for name in os.listdir(config_dir):
                if not name.lower().endswith('.txt'):
                    continue
                full = os.path.join(config_dir, name)
                if os.path.isfile(full):
                    files.append(full)
        except OSError:
            pass
        return sorted(files)

    def get_cookies_file(self):
        """获取 cookies 文件路径"""
        return self.get('cookies', 'cookies_file', '')
    
    def get_ffmpeg_path(self):
        """获取 FFmpeg 路径"""
        return self.get('ffmpeg', 'ffmpeg_path', '')
    
    def get_n_m3u8dl_re_path(self):
        """获取 N_m3u8DL-RE 路径"""
        return self.get('n_m3u8dl_re', 'n_m3u8dl_re_path', '')

    def get_tool_dir(self, tool: str) -> str:
        """获取自定义工具目录（ffmpeg / ytdlp / n_m3u8dl_re）"""
        keys = {
            'ffmpeg': 'ffmpeg_dir',
            'ytdlp': 'ytdlp_dir',
            'n_m3u8dl_re': 'n_m3u8dl_re_dir',
        }
        key = keys.get(tool)
        if not key:
            raise KeyError('未知工具: %s' % tool)
        return (self.get('tools', key, '') or '').strip()

    def set_tool_dir(self, tool: str, path: str):
        """设置自定义工具目录；空串表示恢复默认应用同级 tools。"""
        keys = {
            'ffmpeg': 'ffmpeg_dir',
            'ytdlp': 'ytdlp_dir',
            'n_m3u8dl_re': 'n_m3u8dl_re_dir',
        }
        key = keys.get(tool)
        if not key:
            raise KeyError('未知工具: %s' % tool)
        self.set('tools', key, (path or '').strip())


    def get_webhook_port(self):
        """获取 Webhook 端口"""
        return self.getint('webhook', 'port', 5001)

    def set_webhook_port(self, port: int):
        """设置 Webhook 端口"""
        self.set('webhook', 'port', str(port))

    def get_convert_to_mp4(self):
        """获取是否转换为MP4格式的选项"""
        value = self.get('download', 'convert_to_mp4', 'false')
        return value.lower() in ('true', '1', 'yes', 'on')

    def set_convert_to_mp4(self, enabled: bool):
        """设置是否转换为MP4格式"""
        self.set('download', 'convert_to_mp4', str(enabled).lower())

    def get_user_agent(self):
        """获取自定义 User-Agent（空字符串表示使用下载器默认）"""
        return self.get('request', 'user_agent', '') or ''

    def set_user_agent(self, value: str):
        """设置自定义 User-Agent"""
        self.set('request', 'user_agent', (value or '').strip())

    def get_referer(self):
        """获取自定义 Referer（空字符串表示不附加）"""
        return self.get('request', 'referer', '') or ''

    def set_referer(self, value: str):
        """设置自定义 Referer"""
        self.set('request', 'referer', (value or '').strip())

    def get_ytdlp_auto_check(self) -> bool:
        """是否允许每日后台检查 yt-dlp 新版本（只提示，不自动安装）"""
        value = self.get('ytdlp', 'auto_check', 'true')
        return str(value).lower() in ('true', '1', 'yes', 'on')

    def set_ytdlp_auto_check(self, enabled: bool):
        self.set('ytdlp', 'auto_check', str(bool(enabled)).lower())

    def get_ytdlp_last_check(self) -> str:
        """上次检查更新时间（ISO 8601，UTC）"""
        return self.get('ytdlp', 'last_check', '') or ''

    def set_ytdlp_last_check(self, value: str):
        self.set('ytdlp', 'last_check', (value or '').strip())

    def get_allowed_directories(self):
        """
        获取 docker 镜像内可访问的保存目录白名单。

        Web 端运行在容器内，宿主机目录只有通过 volume 挂载进容器后才能访问。
        该白名单由环境变量 XLVIDEO_ALLOWED_DIRS 提供（逗号分隔的绝对路径），
        默认回退为容器内的 /app/downloads（docker-compose 已挂载）。
        前端保存目录下拉框只能从白名单中选择，避免填写宿主机无法访问的路径。
        """
        raw = os.getenv('XLVIDEO_ALLOWED_DIRS', '')
        dirs = [d.strip() for d in raw.split(',') if d.strip()]
        # 去重并过滤空值
        seen = set()
        result = []
        for d in dirs:
            if d not in seen:
                seen.add(d)
                result.append(d)
        if not result:
            result = ['/app/downloads']
        return result

    def reset_to_default(self):
        """重置为默认配置"""
        self._create_default_config(self.config_path)
        self._load_config()
