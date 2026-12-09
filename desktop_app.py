import sys
import os
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QProgressBar,
    QMessageBox, QFileDialog,
    QSpinBox, QDoubleSpinBox, QGroupBox, QFormLayout, QCheckBox,
    QScrollArea, QSizePolicy, QStackedWidget, QDialog, QFrame, QToolButton, QSlider,
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QObject, QUrl, QSize, QRectF
from PyQt6.QtGui import QFont, QDesktopServices, QFontMetrics, QPainter, QPixmap, QIcon, QColor, QPen
import json
from datetime import datetime
from threading import Thread

from xlvideo import __version__
from xlvideo.config import ConfigManager
from xlvideo.logger import LogManager
from xlvideo.task_manager import TaskManager
from xlvideo.clip import ClipTaskManager
from xlvideo.engine import DownloadStatus
from xlvideo.ytdlp_manager import YtDlpManager
from xlvideo.tools_manager import ToolsManager
from xlvideo.nm3u8_manager import Nm3u8Manager
from desktop_tabs import DesktopTabsMixin

class WebhookSignalEmitter(QObject):
    """用于在线程间发送信号的辅助类"""
    task_received = pyqtSignal(str, str, dict)  # title, url, metadata


class WebhookServer:
    """Webhook 服务器 - 接收浏览器插件推送"""

    def __init__(self, task_manager, logger, signal_emitter, port=5001):
        self.task_manager = task_manager
        self.logger = logger
        self.signal_emitter = signal_emitter
        self.port = port
        self.app = None
        self.thread = None
        self.running = False

    def start(self):
        """启动 webhook 服务器"""
        try:
            from flask import Flask, request, jsonify

            app = Flask(__name__)

            DATA_DIR = os.getenv('DATA_DIR', './downloads')
            os.makedirs(DATA_DIR, exist_ok=True)

            def save_to_txt(record: dict):
                """保存接收到的数据到文本文件（用于调试）"""
                filename = os.path.join(DATA_DIR, "received_data.txt")
                with open(filename, 'a', encoding='utf-8') as f:
                    f.write("=" * 50 + "\n")
                    f.write(f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                    f.write(f"Tab ID: {record.get('tabId', '未知')}\n")
                    f.write(f"动作: {record.get('action', '未知')}\n")
                    f.write("数据:\n")
                    data_content = record.get('data')
                    if isinstance(data_content, dict):
                        f.write(json.dumps(data_content, ensure_ascii=False, indent=2))
                    else:
                        f.write(str(data_content))
                    f.write("\n" + "=" * 50 + "\n\n")

            def process_webhook_data(data):
                """处理 webhook 数据"""
                action = data.get('action')
                payload = data.get('data')
                tab_id = data.get('tabId')

                if action not in ('catch', 'addKey'):
                    return jsonify({"error": f"Unsupported action: {action}"}), 400

                self.logger.info(f"Received {action} from tab {tab_id}")
                save_to_txt(data)

                if action == 'catch':
                    if not isinstance(payload, dict):
                        return jsonify({"error": "Expected data to be an object for action 'catch'"}), 400

                    title = payload.get('title', '')
                    url = payload.get('url', '')
                    name = payload.get('name')
                    size = payload.get('size')
                    headers = payload.get('requestHeaders', {})

                    self.logger.info(f"Captured file: name={name}, url={url}, size={size}, referer={headers.get('referer')}")

                    if url:
                        metadata = {
                            'headers': headers,
                            'referer': headers.get('referer', ''),
                            'captured_name': name,
                            'captured_size': size
                        }

                        # 通过信号发送到主线程处理
                        self.signal_emitter.task_received.emit(title if title else '', url, metadata)

                        return jsonify({
                            "status": "ok",
                            "message": "Catch data received and download task queued"
                        }), 200
                    else:
                        return jsonify({"status": "ok", "message": "Catch data received (no URL)"}), 200

                elif action == 'addKey':
                    if not isinstance(payload, str):
                        return jsonify({"error": "Expected data to be a base64 string for action 'addKey'"}), 400
                    self.logger.info(f"Received key (base64 length {len(payload)})")
                    return jsonify({"status": "ok", "message": "Key data received"}), 200

                return jsonify({"error": "Internal error"}), 500

            @app.route('/', methods=['POST'])
            def webhook_root():
                if not request.is_json:
                    return jsonify({"error": "Content-Type must be application/json"}), 415
                data = request.get_json()
                if not data:
                    return jsonify({"error": "Invalid JSON body"}), 400
                return process_webhook_data(data)

            @app.route('/webhook', methods=['POST'])
            def webhook():
                if not request.is_json:
                    return jsonify({"error": "Content-Type must be application/json"}), 415
                data = request.get_json()
                if not data:
                    return jsonify({"error": "Invalid JSON body"}), 400
                return process_webhook_data(data)

            @app.route('/health', methods=['GET'])
            def health_check():
                return jsonify({"status": "healthy", "timestamp": datetime.now().isoformat()}), 200

            self.app = app
            self.running = True

            # 在单独的线程中运行 Flask
            def run_flask():
                try:
                    app.run(host='127.0.0.1', port=self.port, debug=False, use_reloader=False)
                except OSError as e:
                    if 'Address already in use' in str(e) or 'errno 10048' in str(e).lower():
                        self.logger.error(f"端口 {self.port} 已被占用，请更换端口")
                    else:
                        self.logger.error(f"Webhook 服务器启动失败: {str(e)}")
                    self.running = False
                except Exception as e:
                    self.logger.error(f"Webhook 服务器启动失败: {str(e)}")
                    self.running = False

            self.thread = Thread(target=run_flask, daemon=True)
            self.thread.start()

            self.logger.info(f"Webhook 服务器已启动，监听端口: {self.port}")
            return True

        except ImportError:
            self.logger.error("缺少 Flask 依赖，无法启动 Webhook 服务器")
            return False
        except Exception as e:
            self.logger.error(f"启动 Webhook 服务器失败: {str(e)}")
            return False

    def stop(self):
        """停止 webhook 服务器（daemon 线程，进程退出即终止；
        Flask 的 werkzeug 无法在独立线程中优雅关闭，此处仅置标志位）"""
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
        self.logger.info("Webhook 服务器已停止（随进程退出）")


class NewTaskDialog(QDialog):
    """新建任务弹窗：复用原主页表单的全部 5 个字段，不丢跳过参数能力。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新建下载任务")
        self.setMinimumWidth(480)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(14)

        form = QFormLayout()
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("请输入视频链接...")
        self.url_input.setMinimumHeight(38)
        form.addRow("视频链接:", self.url_input)

        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("可选，留空则自动识别")
        self.name_input.setMinimumHeight(38)
        form.addRow("视频名称:", self.name_input)

        self.skip_start_input = QDoubleSpinBox()
        self.skip_start_input.setRange(0, 86400)
        self.skip_start_input.setDecimals(1)
        self.skip_start_input.setSuffix(" 秒")
        self.skip_start_input.setToolTip("不传输开头的这些秒数；m3u8 按分片边界切割")
        self.skip_start_input.setFixedWidth(130)

        self.skip_end_input = QDoubleSpinBox()
        self.skip_end_input.setRange(0, 86400)
        self.skip_end_input.setDecimals(1)
        self.skip_end_input.setSuffix(" 秒")
        self.skip_end_input.setToolTip("不传输结尾的这些秒数；直播流不支持分段下载")
        self.skip_end_input.setFixedWidth(130)

        skip_row = QHBoxLayout()
        skip_row.setSpacing(8)
        skip_row.addWidget(QLabel("跳过开头:"))
        skip_row.addWidget(self.skip_start_input)
        skip_row.addWidget(QLabel("跳过结尾:"))
        skip_row.addWidget(self.skip_end_input)
        skip_row.addStretch()
        form.addRow("", skip_row)

        self.exact_cut_checkbox = QCheckBox("精确切点（重编码，较慢）")
        self.exact_cut_checkbox.setToolTip("仅对 yt-dlp 通道生效；默认按关键帧对齐，切点可能有偏差")
        form.addRow("", self.exact_cut_checkbox)

        layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.addStretch()
        ok_btn = QPushButton("添加任务")
        ok_btn.clicked.connect(self.accept)
        ok_btn.setDefault(True)
        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("secondary")
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(ok_btn)
        buttons.addWidget(cancel_btn)
        layout.addLayout(buttons)

    def values(self):
        """返回表单值，供 MainWindow.add_download_task 复用同一解析路径。"""
        return {
            'url': self.url_input.text().strip(),
            'custom_name': self.name_input.text().strip(),
            'skip_start': self.skip_start_input.value(),
            'skip_end': self.skip_end_input.value(),
            'exact_cut': self.exact_cut_checkbox.isChecked(),
        }


class MainWindow(DesktopTabsMixin, QMainWindow):
    """主窗口类"""
    
    def __init__(self):
        super().__init__()
        
        # 初始化管理器
        self.config = ConfigManager()
        self.logger = LogManager()
        self.task_manager = TaskManager()
        self.clip_manager = ClipTaskManager()
        self.tools_manager = ToolsManager()
        self.tools_manager.detect()
        self.ytdlp_manager = YtDlpManager()
        self.nm3u8_manager = Nm3u8Manager()
        self.ytdlp_timer = QTimer(self)
        self.ytdlp_timer.timeout.connect(self.refresh_ytdlp_status)
        self.nm3u8_timer = QTimer(self)
        self.nm3u8_timer.timeout.connect(self.refresh_nm3u8_status)

        # 创建信号发射器
        self.signal_emitter = WebhookSignalEmitter()
        self.signal_emitter.task_received.connect(self.on_webhook_task_received)
        
        # 注册进度回调
        self.task_manager.register_progress_callback(self.on_progress_update)
        
        # 初始化界面
        self.init_ui()

        # 每天最多检查一次 yt-dlp 新版本，只提示不自动安装
        self.ytdlp_manager.maybe_check_async()
        QTimer.singleShot(800, self.refresh_ytdlp_status)

        # 启动定时刷新
        self.refresh_timer = QTimer()
        self.refresh_timer.timeout.connect(self.refresh_task_list)
        self.refresh_timer.start(1000)  # 每秒刷新一次

        # 启动 Webhook 服务器
        webhook_port = self.config.get_webhook_port()
        self.webhook_server = WebhookServer(self.task_manager, self.logger, self.signal_emitter, port=webhook_port)
        self.webhook_server.start()
        
        self.logger.info("桌面端应用启动")

    def on_webhook_task_received(self, title: str, url: str, metadata: dict):
        """在主线程中处理 Webhook 接收到的任务"""
        try:
            # 把插件抓到的请求头（Referer/UA 等）透传给下载器，防盗链站点必需
            headers = {}
            captured_headers = metadata.get('headers') or {}
            if isinstance(captured_headers, dict):
                for key in ('Referer', 'User-Agent', 'Origin', 'Cookie'):
                    value = captured_headers.get(key)
                    if value:
                        headers[key] = value
            task = self.task_manager.add_task(url, title, headers)
            self.logger.info(f"✓ 下载任务已添加 - Task ID: {task.task_id}, Title: {title}")
            self.refresh_task_list()
        except Exception as e:
            self.logger.error(f"✗ 添加下载任务失败: {str(e)}")
    
    def init_ui(self):
        """初始化用户界面：左侧导航 + 右侧 QStackedWidget"""
        self.setWindowTitle(f'XLVideo - 视频下载器 v{__version__}')
        app_icon = _app_icon_path()
        if app_icon:
            self.setWindowIcon(QIcon(app_icon))
        self.setGeometry(270, 190, 900, 600)
        self.setMinimumSize(900, 600)

        self.set_mac_style()

        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 左侧导航栏
        sidebar = QFrame()
        sidebar.setObjectName('sidebar')
        sidebar.setFixedWidth(80)
        sidebar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(6, 12, 6, 12)
        sidebar_layout.setSpacing(4)

        nav_items = [
            ('⬇', '下载任务'),
            ('≡', '批量下载'),
            ('✂', '视频剪辑'),
            ('✎', '批量重命名'),
        ]

        def add_nav(index: int, icon: str, text: str):
            btn = QToolButton()
            btn.setObjectName('navButton')
            btn.setIcon(self._make_nav_icon(icon))
            btn.setIconSize(QSize(24, 24))
            btn.setText(text)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setCheckable(True)
            btn.setFixedHeight(72)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda checked=False, i=index: self.switch_page(i))
            sidebar_layout.addWidget(btn)
            self.sidebar_buttons.append(btn)

        self.sidebar_buttons = []
        for index, (icon, text) in enumerate(nav_items):
            add_nav(index, icon, text)
        # 设置固定在左下角，仍是第 5 页（索引 4）
        sidebar_layout.addStretch(1)
        add_nav(4, '⚙', '设置')
        main_layout.addWidget(sidebar)

        # 右侧页面栈
        self.page_stack = QStackedWidget()
        self.page_stack.setObjectName('pageStack')
        self.page_stack.addWidget(self.create_home_tab())
        self.page_stack.addWidget(self._scroll_wrap(self.create_batch_download_tab()))
        self.page_stack.addWidget(self._scroll_wrap(self.create_clip_tab()))
        self.page_stack.addWidget(self._scroll_wrap(self.create_rename_tab()))
        self.page_stack.addWidget(self.create_settings_tab())
        main_layout.addWidget(self.page_stack, 1)

        self.switch_page(0)
        self._compact_inputs()
        self._compact_buttons()

    @staticmethod
    def _make_concurrency_icon() -> QPixmap:
        """绘制设置项的并发图标：方框 + 三条进度线"""
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        pen = QPen(QColor('#6b7785'))
        pen.setWidth(2)
        painter.setPen(pen)
        painter.setBrush(Qt.GlobalColor.transparent)
        painter.drawRoundedRect(QRectF(6, 7, 20, 18), 3, 3)
        pen.setWidth(2)
        painter.setPen(pen)
        painter.drawLine(10, 13, 17, 13)
        painter.drawLine(10, 17, 15, 17)
        painter.drawLine(10, 21, 19, 21)
        painter.end()
        return pixmap

    def _make_concurrency_row(self) -> QWidget:
        """最大任务数设置行：图标 + 标题/副标题 + 数值 + 横向滑块"""
        row = QWidget()
        row.setMinimumHeight(52)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        icon_label = QLabel()
        icon_label.setPixmap(self._make_concurrency_icon())
        icon_label.setFixedSize(32, 32)
        layout.addWidget(icon_label)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title = QLabel('最大任务数')
        title.setObjectName('settingTitle')
        subtitle = QLabel('最多能同时进行的任务数量')
        subtitle.setObjectName('settingSubtitle')
        text_col.addWidget(title)
        text_col.addWidget(subtitle)
        layout.addLayout(text_col, 1)

        value_label = QLabel(str(self.config.get_max_concurrent_tasks()))
        value_label.setObjectName('settingValue')
        value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        value_label.setFixedWidth(24)
        layout.addWidget(value_label)

        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(1, 10)
        slider.setSingleStep(1)
        slider.setPageStep(1)
        slider.setValue(self.config.get_max_concurrent_tasks())
        slider.setFixedWidth(240)
        slider.valueChanged.connect(lambda v: value_label.setText(str(v)))
        self.max_concurrent_slider = slider
        layout.addWidget(slider)
        return row

    @staticmethod
    def _make_nav_icon(char: str) -> QIcon:
        """把 Unicode 符号绘制成 32px 图标，避免小字号符号看不清"""
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        font = QFont('Segoe UI Symbol', 20)
        painter.setFont(font)
        painter.setPen(QColor('#6b7785'))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, char)
        painter.end()
        return QIcon(pixmap)

    def switch_page(self, index: int):
        """切换侧栏页面，同步导航选中态"""
        if index < 0 or index >= self.page_stack.count():
            return
        self.page_stack.setCurrentIndex(index)
        for i, btn in enumerate(self.sidebar_buttons):
            btn.setChecked(i == index)

    
    def set_mac_style(self):
        """浅灰白底 + 克制蓝灰强调色的统一风格"""
        self.setStyleSheet("""
            QMainWindow {
                background-color: #f4f6f9;
            }
            QWidget {
                background-color: #f4f6f9;
                color: #2b3440;
                font-size: 12px;
            }
            QScrollArea QWidget#qt_scrollarea_viewport {
                background-color: #f4f6f9;
            }
            QFrame#sidebar {
                background-color: #ffffff;
                border-right: 1px solid #e4e8ee;
            }
            QToolButton#navButton {
                background-color: transparent;
                border: none;
                border-left: 3px solid transparent;
                border-radius: 6px;
                color: #6b7785;
                font-size: 12px;
                font-weight: 500;
                padding: 6px 2px;
                text-align: center;
            }
            QToolButton#navButton::menu-indicator {
                image: none;
            }
            QToolButton#navButton:hover {
                background-color: #f0f3f8;
                color: #35496b;
            }
            QToolButton#navButton:checked {
                background-color: #eef2f9;
                border-left: 3px solid #3f5c8c;
                color: #3f5c8c;
                font-weight: 700;
            }
            QLabel {
                color: #2b3440;
                background: transparent;
            }
            QLabel#toolbarTitle {
                font-size: 15px;
                font-weight: 700;
                color: #2b3440;
            }
            QLabel#statsLabel {
                font-size: 12px;
                color: #7a8794;
            }
            QLabel#taskName {
                font-size: 13px;
                font-weight: 600;
                color: #2b3440;
            }
            QLabel#taskMeta {
                font-size: 11px;
                color: #7a8794;
            }
            QLabel#statusBadge {
                border-radius: 4px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            QLabel#emptyTitle {
                font-size: 16px;
                font-weight: 600;
                color: #5a6675;
            }
            QLabel#emptyHint {
                font-size: 12px;
                color: #98a2ae;
            }
            QLabel#settingTitle {
                font-size: 13px;
                font-weight: 600;
                color: #2b3440;
            }
            QLabel#settingSubtitle {
                font-size: 11px;
                color: #98a2ae;
            }
            QLabel#settingValue {
                font-size: 13px;
                font-weight: 600;
                color: #3f5c8c;
            }
            QLabel#depVersion {
                font-size: 13px;
                font-weight: 600;
                color: #2b3440;
            }
            QLabel#depStatus {
                font-size: 12px;
                color: #7a8794;
            }
            QFrame#taskCard {
                background-color: #ffffff;
                border: 1px solid #e4e8ee;
                border-radius: 10px;
            }
            QFrame#taskCard:hover {
                border: 1px solid #c9d4e4;
            }
            QFrame#toolbar {
                background-color: #ffffff;
                border: 1px solid #e4e8ee;
                border-radius: 10px;
            }
            QFrame#emptyState {
                background-color: transparent;
                border: none;
            }
            QProgressBar {
                border: none;
                border-radius: 5px;
                background-color: #eceff4;
                height: 10px;
                text-align: center;
                font-size: 10px;
                color: #5a6675;
            }
            QProgressBar::chunk {
                background-color: #5b7fb0;
                border-radius: 5px;
            }
            QProgressBar#cardProgress {
                height: 6px;
            }
            QProgressBar#cardProgress::chunk {
                background-color: #5b7fb0;
                border-radius: 3px;
            }
            QPushButton {
                padding: 5px 14px;
                border: 1px solid #3f5c8c;
                border-radius: 6px;
                background-color: #3f5c8c;
                color: #ffffff;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #4d6d9f;
                border-color: #4d6d9f;
            }
            QPushButton:pressed {
                background-color: #354e78;
            }
            QPushButton#secondary {
                background-color: #ffffff;
                border: 1px solid #dce2ea;
                color: #4a5563;
            }
            QPushButton#secondary:hover {
                background-color: #f4f7fb;
                border-color: #c9d4e4;
            }
            QPushButton#danger {
                background-color: #ffffff;
                border: 1px solid #e8c4c2;
                color: #c0524e;
            }
            QPushButton#danger:hover {
                background-color: #fdf2f1;
            }
            QPushButton#success {
                background-color: #2e9e6b;
                border-color: #2e9e6b;
                color: #ffffff;
            }
            QPushButton#success:hover {
                background-color: #35ad77;
            }
            QPushButton#cardBtn {
                padding: 2px 8px;
                border: 1px solid #dce2ea;
                border-radius: 4px;
                background-color: #ffffff;
                color: #5a6675;
                font-size: 11px;
                font-weight: 500;
                min-height: 18px;
            }
            QPushButton#cardBtn:hover {
                background-color: #eef2f9;
                color: #3f5c8c;
                border-color: #c9d4e4;
            }
            QTableWidget {
                border: 1px solid #e4e8ee;
                border-radius: 8px;
                background-color: #ffffff;
                gridline-color: #eef1f5;
                selection-background-color: #eef2f9;
            }
            QTableWidget::item {
                padding: 6px 8px;
                border-bottom: 1px solid #f0f2f5;
            }
            QTableWidget::item:selected {
                background-color: #eef2f9;
                color: #2b3440;
            }
            QHeaderView::section {
                background-color: #f7f9fc;
                padding: 8px;
                border: none;
                border-bottom: 1px solid #e4e8ee;
                color: #5a6675;
                font-weight: 600;
                font-size: 12px;
            }
            QGroupBox {
                border: 1px solid #e4e8ee;
                border-radius: 8px;
                margin-top: 12px;
                padding-top: 14px;
                background-color: #ffffff;
                font-weight: 600;
                font-size: 12px;
                color: #3b4756;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 10px;
                padding: 0 6px;
                background-color: transparent;
                color: #3f5c8c;
            }
            QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit {
                background-color: #ffffff;
                border: 1px solid #dce2ea;
                border-radius: 6px;
                padding: 4px 8px;
                font-size: 12px;
                color: #2b3440;
                selection-background-color: #5b7fb0;
                selection-color: #ffffff;
            }
            QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
            QComboBox:focus, QTextEdit:focus {
                border: 1px solid #5b7fb0;
            }
            QSpinBox::up-button, QSpinBox::down-button,
            QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
                border: none;
                background-color: transparent;
                width: 16px;
            }
            QCheckBox {
                font-size: 12px;
                color: #3b4756;
                background: transparent;
            }
            QSlider::groove:horizontal {
                border: none;
                height: 5px;
                border-radius: 3px;
                background-color: #e4e8ee;
            }
            QSlider::sub-page:horizontal {
                background-color: #3f5c8c;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                width: 16px;
                height: 16px;
                margin: -6px 0;
                border-radius: 8px;
                background-color: #ffffff;
                border: 2px solid #3f5c8c;
            }
            QSlider::handle:horizontal:hover {
                border-color: #4d6d9f;
                background-color: #f4f7fb;
            }
            QScrollArea {
                background: transparent;
                border: none;
            }
            QScrollBar:vertical {
                border: none;
                background-color: #f4f6f9;
                width: 10px;
                border-radius: 5px;
            }
            QScrollBar::handle:vertical {
                background-color: #cdd6e2;
                border-radius: 5px;
                min-height: 30px;
            }
            QScrollBar::handle:vertical:hover {
                background-color: #b6c2d2;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: none;
            }
            QScrollBar:horizontal {
                border: none;
                background-color: #f4f6f9;
                height: 10px;
                border-radius: 5px;
            }
            QScrollBar::handle:horizontal {
                background-color: #cdd6e2;
                border-radius: 5px;
                min-width: 30px;
            }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
                width: 0px;
            }
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
                background: none;
            }
            QTabWidget::pane {
                border: 1px solid #e4e8ee;
                border-radius: 8px;
                background-color: #ffffff;
            }
            QTabBar::tab {
                padding: 6px 14px;
                border: 1px solid transparent;
                background-color: #f4f6f9;
                color: #6b7785;
                font-size: 12px;
            }
            QTabBar::tab:selected {
                background-color: #ffffff;
                border-color: #e4e8ee;
                color: #3f5c8c;
            }
            QDialog {
                background-color: #f7f9fc;
            }
        """)

    def get_tab_style(self):
        """获取标签页样式"""
        return """
            QTabWidget::pane {
                border: none;
                background-color: transparent;
                margin-top: 8px;
            }
        """
    
    def create_home_tab(self) -> QWidget:
        """主页：顶部工具条 + 卡片任务列表 + 空状态"""
        home_widget = QWidget()
        layout = QVBoxLayout(home_widget)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        # ---- 工具条 ----
        toolbar = QFrame()
        toolbar.setObjectName('toolbar')
        toolbar.setFixedHeight(60)
        bar_layout = QHBoxLayout(toolbar)
        bar_layout.setContentsMargins(16, 0, 12, 0)
        bar_layout.setSpacing(12)

        title = QLabel('下载任务')
        title.setObjectName('toolbarTitle')
        bar_layout.addWidget(title)

        self.stats_label = QLabel('共 0 项 · 下载中 0 · 已完成 0')
        self.stats_label.setObjectName('statsLabel')
        bar_layout.addWidget(self.stats_label)
        bar_layout.addStretch(1)

        new_btn = QPushButton('新建任务')
        new_btn.clicked.connect(self.show_new_task_dialog)
        bar_layout.addWidget(new_btn)

        clear_btn = QPushButton('清空已完成')
        clear_btn.setObjectName('secondary')
        clear_btn.clicked.connect(self.clear_completed_tasks)
        bar_layout.addWidget(clear_btn)

        layout.addWidget(toolbar)

        # ---- 空状态 / 列表 堆叠 ----
        self.home_stack = QStackedWidget()

        empty_widget = QWidget()
        empty_widget.setObjectName('emptyState')
        empty_layout = QVBoxLayout(empty_widget)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.setSpacing(10)
        empty_title = QLabel('还没有下载任务')
        empty_title.setObjectName('emptyTitle')
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_hint = QLabel('点击下面的按钮添加第一个任务')
        empty_hint.setObjectName('emptyHint')
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_btn = QPushButton('新建任务')
        empty_btn.clicked.connect(self.show_new_task_dialog)
        empty_btn.setFixedWidth(120)
        empty_layout.addWidget(empty_title)
        empty_layout.addWidget(empty_hint)
        empty_layout.addSpacing(6)
        empty_layout.addWidget(empty_btn, 0, Qt.AlignmentFlag.AlignCenter)
        self.home_stack.addWidget(empty_widget)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        cards_host = QWidget()
        self.cards_layout = QVBoxLayout(cards_host)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(8)
        self.cards_layout.addStretch(1)
        scroll.setWidget(cards_host)
        self.home_stack.addWidget(scroll)

        layout.addWidget(self.home_stack, 1)

        self._task_cards = {}
        return home_widget

    def show_new_task_dialog(self):
        """打开新建任务弹窗；确认后走原有解析路径添加任务"""
        dialog = NewTaskDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.add_download_task(dialog.values())

    @staticmethod
    def _elide_text(text: str, label: QLabel, max_width: int) -> str:
        """按标签宽度省略文本，完整内容放 ToolTip"""
        metrics = QFontMetrics(label.font())
        return metrics.elidedText(text, Qt.TextElideMode.ElideRight, max_width)

    def _status_style(self, status) -> tuple:
        """状态 -> (文字, 背景色, 前景色)"""
        palette = {
            DownloadStatus.PENDING:    ('等待中', '#f1f3f6', '#7a8794'),
            DownloadStatus.DOWNLOADING:('下载中', '#e8f0fa', '#3f5c8c'),
            DownloadStatus.TRANSCODING:('转码中', '#f0ebf7', '#6d5a99'),
            DownloadStatus.PAUSED:     ('已暂停', '#fff3e0', '#b7791f'),
            DownloadStatus.COMPLETED:  ('已完成', '#e7f5ee', '#2e8b5e'),
            DownloadStatus.FAILED:     ('失败',   '#fdecec', '#c0524e'),
            DownloadStatus.CANCELLED:  ('已取消', '#f1f3f6', '#98a2ae'),
        }
        return palette.get(status, (status.value, '#f1f3f6', '#7a8794'))

    def _make_card_button(self, text: str, slot) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName('cardBtn')
        btn.setFixedHeight(24)
        btn.clicked.connect(slot)
        return btn

    def _build_card_actions(self, card: dict, task):
        """按任务状态重建卡片右侧操作按钮"""
        actions = card['actions']
        while actions.count():
            item = actions.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

        status = task.get_status()
        tid = task.task_id
        if status in (DownloadStatus.DOWNLOADING, DownloadStatus.TRANSCODING):
            actions.addWidget(self._make_card_button(
                '暂停', lambda checked=False, t=tid: self.pause_task(t)))
            actions.addWidget(self._make_card_button(
                '取消', lambda checked=False, t=tid: self.cancel_task(t)))
        elif status in (DownloadStatus.PENDING, DownloadStatus.PAUSED):
            actions.addWidget(self._make_card_button(
                '取消', lambda checked=False, t=tid: self.cancel_task(t)))
        else:
            actions.addWidget(self._make_card_button(
                '复制', lambda checked=False, t=task: self.copy_link(t)))
            if status == DownloadStatus.COMPLETED:
                actions.addWidget(self._make_card_button(
                    '打开目录', lambda checked=False: self.open_save_directory()))
            actions.addWidget(self._make_card_button(
                '删除', lambda checked=False, t=tid: self.delete_task(t)))

    def _create_task_card(self, task) -> dict:
        """创建一张任务卡片，返回控件引用字典"""
        frame = QFrame()
        frame.setObjectName('taskCard')
        frame.setMinimumHeight(78)
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        outer = QVBoxLayout(frame)
        outer.setContentsMargins(12, 9, 12, 9)
        outer.setSpacing(5)

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        name_label = QLabel()
        name_label.setObjectName('taskName')
        badge = QLabel()
        badge.setObjectName('statusBadge')
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row1.addWidget(name_label, 1)
        row1.addWidget(badge)
        outer.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        meta_label = QLabel()
        meta_label.setObjectName('taskMeta')
        actions = QHBoxLayout()
        actions.setSpacing(6)
        row2.addWidget(meta_label, 1)
        row2.addLayout(actions)
        outer.addLayout(row2)

        progress = QProgressBar()
        progress.setObjectName('cardProgress')
        progress.setTextVisible(False)
        progress.setFixedHeight(6)
        outer.addWidget(progress)

        card = {
            'frame': frame, 'name': name_label, 'badge': badge,
            'meta': meta_label, 'actions': actions, 'progress': progress,
            'status': None, 'url': '', 'signature': '',
        }
        self._build_card_actions(card, task)
        return card

    def open_save_directory(self):
        """打开配置中的保存目录（仅完成任务可见入口）"""
        path = os.path.abspath(self.config.get_save_directory())
        if not os.path.isdir(path):
            os.makedirs(path, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def create_settings_tab(self) -> QWidget:
        """创建设置标签"""
        settings_widget = QWidget()
        outer_layout = QVBoxLayout(settings_widget)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(12)
        layout.setContentsMargins(12, 12, 12, 12)
        scroll.setWidget(content)
        outer_layout.addWidget(scroll)
        
        # 下载设置
        download_group = QGroupBox("下载设置")
        download_layout = QFormLayout(download_group)
        download_layout.setSpacing(12)
        download_layout.setContentsMargins(16, 20, 16, 16)
        download_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        download_layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        
        # 保存目录
        dir_layout = QHBoxLayout()
        dir_layout.setSpacing(10)
        self.save_dir_input = QLineEdit()
        self.save_dir_input.setText(self.config.get_save_directory())
        self.save_dir_input.setReadOnly(True)
        self.save_dir_input.setMinimumHeight(44)
        browse_btn = QPushButton("浏览")
        browse_btn.setObjectName("secondary")
        browse_btn.setFixedWidth(80)
        browse_btn.setMinimumHeight(44)
        browse_btn.clicked.connect(self.browse_save_directory)
        dir_layout.addWidget(self.save_dir_input)
        dir_layout.addWidget(browse_btn)
        download_layout.addRow("保存目录:", dir_layout)
        
        # 最大并发数：图标 + 标题/副标题 + 数值 + 滑块
        concurrency_row = self._make_concurrency_row()
        download_layout.addRow('', concurrency_row)

        # 转换为MP4选项
        self.convert_to_mp4_checkbox = QCheckBox("下载完成后自动将非MP4格式视频转换为MP4")
        self.convert_to_mp4_checkbox.setChecked(self.config.get_convert_to_mp4())
        # 不设内联样式：字体、勾选框尺寸与状态色统一跟随全局 QCheckBox。
        download_layout.addRow("", self.convert_to_mp4_checkbox)
        self._style_form(download_layout)
        self._compact_group(download_group, top=4, bottom=8)

        layout.addWidget(download_group)

        # FFmpeg（视频剪辑依赖）
        layout.addWidget(self.build_ffmpeg_group())

        # yt-dlp 更新
        updater_group = QGroupBox("下载器更新（yt-dlp）")
        updater_layout = QFormLayout(updater_group)
        updater_layout.setSpacing(10)
        updater_layout.setContentsMargins(16, 20, 16, 16)
        updater_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        updater_layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.ytdlp_dir_line = self._make_readonly_line()
        updater_layout.addRow("目录:", self._tool_dir_row("ytdlp", self.ytdlp_dir_line))

        self.ytdlp_version_label = QLabel("未检测")
        self.ytdlp_version_label.setObjectName('depVersion')
        updater_layout.addRow("当前版本:", self.ytdlp_version_label)

        self.ytdlp_status_label = QLabel("正在读取…")
        self.ytdlp_status_label.setObjectName('depStatus')
        self.ytdlp_status_label.setWordWrap(True)
        self.ytdlp_status_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        updater_layout.addRow("状态:", self.ytdlp_status_label)

        self.ytdlp_progress = QProgressBar()
        self.ytdlp_progress.setRange(0, 100)
        self.ytdlp_progress.setMinimumHeight(18)
        self.ytdlp_progress.hide()
        updater_layout.addRow("", self.ytdlp_progress)

        updater_btns = QHBoxLayout()
        updater_btns.setSpacing(8)
        self.ytdlp_check_btn = QPushButton("检查更新")
        self.ytdlp_check_btn.setObjectName("secondary")
        self.ytdlp_check_btn.setMinimumHeight(40)
        self.ytdlp_check_btn.clicked.connect(self.check_ytdlp_update)
        self.ytdlp_update_btn = QPushButton("立即更新")
        self.ytdlp_update_btn.setObjectName("success")
        self.ytdlp_update_btn.setMinimumHeight(40)
        self.ytdlp_update_btn.clicked.connect(self.update_ytdlp)
        self.ytdlp_rollback_btn = QPushButton("回滚")
        self.ytdlp_rollback_btn.setObjectName("secondary")
        self.ytdlp_rollback_btn.setMinimumHeight(40)
        self.ytdlp_rollback_btn.clicked.connect(self.rollback_ytdlp)
        updater_btns.addWidget(self.ytdlp_check_btn)
        updater_btns.addWidget(self.ytdlp_update_btn)
        updater_btns.addWidget(self.ytdlp_rollback_btn)
        updater_btns.addStretch()
        updater_layout.addRow("", updater_btns)

        updater_hint = QLabel("下载/更新写入当前工具目录；保留上一版可回滚。")
        updater_hint.setWordWrap(True)
        updater_hint.setStyleSheet("color: #6c757d; font-size: 11px;")
        updater_layout.addRow("", updater_hint)
        self._style_form(updater_layout)
        self._compact_group(updater_group, top=4, bottom=8)

        layout.addWidget(updater_group)

        # N_m3u8DL-RE（m3u8 下载依赖）
        layout.addWidget(self.build_nm3u8_group())

        # Webhook 设置
        webhook_group = QGroupBox("推送接收设置")
        webhook_layout = QFormLayout(webhook_group)
        webhook_layout.setSpacing(12)
        webhook_layout.setContentsMargins(16, 20, 16, 16)
        webhook_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        webhook_layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # Webhook 端口设置
        self.webhook_port_spin = QSpinBox()
        self.webhook_port_spin.setMinimum(1024)
        self.webhook_port_spin.setMaximum(65535)
        self.webhook_port_spin.setValue(self.config.get_webhook_port())
        self.webhook_port_spin.setFixedWidth(100)
        self._flat_spin(self.webhook_port_spin)
        webhook_layout.addRow("Webhook 端口:", self.webhook_port_spin)

        # Webhook 状态信息
        webhook_info_layout = QVBoxLayout()
        webhook_info_layout.setSpacing(8)

        webhook_status_label = QLabel("✓ Webhook 服务器正在运行")
        webhook_status_label.setStyleSheet("""
            QLabel {
                color: #34c759;
                font-weight: 600;
                font-size: 13px;
            }
        """)
        webhook_info_layout.addWidget(webhook_status_label)

        webhook_desc_label = QLabel(f"浏览器插件可以推送到: http://localhost:{self.config.get_webhook_port()}/webhook")
        webhook_desc_label.setStyleSheet("""
            QLabel {
                color: #6c757d;
                font-size: 12px;
            }
        """)
        webhook_desc_label.setWordWrap(True)
        webhook_info_layout.addWidget(webhook_desc_label)

        webhook_layout.addRow("状态:", webhook_info_layout)
        self._style_form(webhook_layout)
        self._compact_group(webhook_group, top=4, bottom=8)

        layout.addWidget(webhook_group)
        
        # Cookies 设置
        cookies_group = QGroupBox("Cookies 设置（可选）")
        cookies_layout = QFormLayout(cookies_group)
        cookies_layout.setSpacing(12)
        cookies_layout.setContentsMargins(16, 20, 16, 16)
        cookies_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        cookies_layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        
        cookies_dir_layout = QHBoxLayout()
        cookies_dir_layout.setSpacing(10)
        self.cookies_input = QLineEdit()
        self.cookies_input.setText(self.config.get_cookies_file())
        self.cookies_input.setPlaceholderText("选择 cookies.txt 文件...")
        self.cookies_input.setMinimumHeight(44)
        cookies_browse_btn = QPushButton("浏览")
        cookies_browse_btn.setObjectName("secondary")
        cookies_browse_btn.setFixedWidth(80)
        cookies_browse_btn.setMinimumHeight(44)
        cookies_browse_btn.clicked.connect(self.browse_cookies_file)
        cookies_dir_layout.addWidget(self.cookies_input)
        cookies_dir_layout.addWidget(cookies_browse_btn)
        cookies_layout.addRow("Cookies 文件:", cookies_dir_layout)
        self._style_form(cookies_layout)
        self._compact_group(cookies_group, top=4, bottom=8)
        
        layout.addWidget(cookies_group)
        
        # 按钮区域
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(12)
        
        reset_btn = QPushButton("重置为默认")
        reset_btn.setObjectName("secondary")
        reset_btn.setMinimumHeight(44)
        reset_btn.clicked.connect(self.reset_settings)
        
        save_btn = QPushButton("保存设置")
        save_btn.setObjectName("success")
        save_btn.setMinimumHeight(44)
        save_btn.clicked.connect(self.save_settings)
        
        btn_layout.addStretch()
        btn_layout.addWidget(reset_btn)
        btn_layout.addWidget(save_btn)
        
        layout.addLayout(btn_layout)
        layout.addStretch()

        self.refresh_ytdlp_status()
        return settings_widget

    def refresh_ytdlp_status(self):
        """把 yt-dlp 管理器状态同步到设置页控件（只读内存快照）"""
        if not hasattr(self, 'ytdlp_status_label'):
            return
        try:
            state = self.ytdlp_manager.snapshot(verbose=True)
        except Exception as exc:
            self.ytdlp_status_label.setText(f'读取状态失败：{exc}')
            return

        current = state.get('current_version') or '未检测到'
        path = state.get('path') or ''
        ready = state.get('status') == 'idle' and current != '未检测到'
        if ready:
            self.ytdlp_version_label.setText(current)
            self.ytdlp_status_label.setText(f'（{path}）' if path else '')
        else:
            self.ytdlp_version_label.setText(current)
            self.ytdlp_status_label.setText(
                (state.get('message') or '').splitlines()[0]
            )

        show_bar = state.get('status') in ('downloading', 'installing', 'rolling_back')
        self.ytdlp_progress.setVisible(show_bar)
        self.ytdlp_progress.setValue(int(state.get('progress') or 0))

        busy = bool(state.get('busy'))
        needs_install = bool(state.get('needs_install'))
        self.ytdlp_check_btn.setEnabled(not busy)
        self.ytdlp_update_btn.setText('下载 yt-dlp' if needs_install else '立即更新')
        self.ytdlp_update_btn.setEnabled(
            not busy and bool(state.get('can_update'))
            and (needs_install or bool(state.get('update_available')))
        )
        self.ytdlp_rollback_btn.setEnabled(not busy and bool(state.get('can_rollback')))
        self._refresh_tool_dir_line('ytdlp')

        if busy:
            self.ytdlp_timer.start(1500)
        else:
            self.ytdlp_timer.stop()

    def check_ytdlp_update(self):
        self.ytdlp_manager.check_async()
        self.refresh_ytdlp_status()

    def update_ytdlp(self):
        self.ytdlp_manager.update_async()
        self.refresh_ytdlp_status()

    def rollback_ytdlp(self):
        reply = QMessageBox.question(
            self, "确认回滚",
            "确定回滚到上一个 yt-dlp 版本吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.ytdlp_manager.rollback_async()
            self.refresh_ytdlp_status()

    def add_download_task(self, values: dict):
        """添加下载任务：入参来自 NewTaskDialog.values()，解析路径与原表单一致"""
        url = values.get('url', '')
        custom_name = values.get('custom_name', '')

        if not url:
            QMessageBox.warning(self, "警告", "请输入视频链接！")
            return

        try:
            skip_start = values.get('skip_start', 0)
            skip_end = values.get('skip_end', 0)
            exact_cut = values.get('exact_cut', False)
            task = self.task_manager.add_task(
                url, custom_name,
                skip_start=skip_start, skip_end=skip_end, exact_cut=exact_cut,
            )
            self.logger.info(
                f"成功添加任务: {task.task_id}, skip={skip_start}/{skip_end}, exact_cut={exact_cut}"
            )
            self.refresh_task_list()
            QMessageBox.information(self, "成功", f"任务 {task.task_id} 已添加！")
        except Exception as e:
            self.logger.error(f"添加任务失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"添加任务失败: {str(e)}")

    def refresh_task_list(self):
        """增量刷新卡片列表：复用卡片控件，只更新变化的数据，避免闪烁和滚动跳动"""
        tasks = self.task_manager.get_all_tasks()
        self.refresh_clip_tasks()
        self.refresh_tools_status()

        # 工具条统计
        downloading = sum(
            1 for t in tasks
            if t.get_status() in (DownloadStatus.DOWNLOADING, DownloadStatus.TRANSCODING)
        )
        completed = sum(1 for t in tasks if t.get_status() == DownloadStatus.COMPLETED)
        self.stats_label.setText(
            f'共 {len(tasks)} 项 · 下载中 {downloading} · 已完成 {completed}'
        )

        # 空状态 / 列表切换
        self.home_stack.setCurrentIndex(0 if not tasks else 1)
        if not tasks:
            for tid, card in list(self._task_cards.items()):
                self.cards_layout.removeWidget(card['frame'])
                card['frame'].deleteLater()
                self._task_cards.pop(tid, None)
            return

        current_ids = {t.task_id for t in tasks}
        for tid in list(self._task_cards.keys()):
            if tid not in current_ids:
                card = self._task_cards.pop(tid)
                self.cards_layout.removeWidget(card['frame'])
                card['frame'].deleteLater()

        for index, task in enumerate(tasks):
            tid = task.task_id
            status = task.get_status()
            card = self._task_cards.get(tid)
            if card is None:
                card = self._create_task_card(task)
                self._task_cards[tid] = card
                self.cards_layout.insertWidget(index, card['frame'])
            elif card['status'] != status:
                self._build_card_actions(card, task)

            name = task.video_name or task.custom_name or task.url
            card['name'].setText(self._elide_text(name, card['name'], 360))
            card['name'].setToolTip(name)

            text, bg, fg = self._status_style(status)
            card['badge'].setText(text)
            card['badge'].setStyleSheet(
                f'background-color: {bg}; color: {fg};'
            )

            progress_value = int(task.get_progress())
            card['progress'].setValue(progress_value)
            type_text = task.download_type.value if task.download_type else '未知'
            meta = f'{type_text} · {progress_value}% · {task.url}'
            card['meta'].setText(self._elide_text(meta, card['meta'], 520))

            tips = [f'链接: {task.url}']
            if task.skip_start > 0:
                tips.append(f'跳过开头 {task.skip_start:g} 秒')
            if task.skip_end > 0:
                tips.append(f'跳过结尾 {task.skip_end:g} 秒')
            if task.exact_cut:
                tips.append('精确切点')
            if task.error_message:
                tips.append(f'错误: {task.error_message}')
            card['meta'].setToolTip(' · '.join(tips))
            card['status'] = status

    def pause_task(self, task_id: int):
        """暂停任务"""
        if self.task_manager.pause_task(task_id):
            self.logger.info(f"任务 {task_id} 已暂停")
            self.refresh_task_list()
    
    def cancel_task(self, task_id: int):
        """取消任务"""
        reply = QMessageBox.question(
            self,
            "确认",
            f"确定要取消任务 {task_id} 吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            if self.task_manager.cancel_task(task_id):
                self.logger.info(f"任务 {task_id} 已取消")
                self.refresh_task_list()
    
    def delete_task(self, task_id: int):
        """删除任务记录"""
        reply = QMessageBox.question(
            self,
            "确认",
            f"确定要删除任务 {task_id} 的记录吗？\n（不会删除已下载的文件）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            if self.task_manager.remove_task(task_id):
                self.logger.info(f"任务 {task_id} 记录已删除")
                self.refresh_task_list()
                QMessageBox.information(self, "成功", f"任务 {task_id} 已删除！")
    
    def copy_link(self, task):
        """复制下载链接"""
        clipboard = QApplication.clipboard()
        clipboard.setText(task.url)
        QMessageBox.information(self, "成功", "链接已复制到剪贴板！")

    def clear_completed_tasks(self):
        """清空已完成的任务"""
        completed_tasks = self.task_manager.get_tasks_by_status(DownloadStatus.COMPLETED)

        if not completed_tasks:
            QMessageBox.information(self, "提示", "没有已完成的任务需要清空")
            return

        reply = QMessageBox.question(
            self,
            "确认",
            f"确定要清空 {len(completed_tasks)} 个已完成的任务记录吗？\n（不会删除已下载的文件）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            count = 0
            for task in completed_tasks:
                if self.task_manager.remove_task(task.task_id):
                    count += 1

            self.logger.info(f"已清空 {count} 个已完成任务")
            self.refresh_task_list()
            QMessageBox.information(self, "成功", f"已清空 {count} 个已完成的任务！")
    
    def on_progress_update(self, task_id: int, progress: float):
        """进度更新回调：当前 UI 依赖定时刷新，此回调保留用于后续接入
        即时进度更新（如信号驱动刷新），避免改动回调注册机制"""
        pass  # 由定时刷新处理
    
    def browse_save_directory(self):
        """浏览保存目录"""
        directory = QFileDialog.getExistingDirectory(
            self,
            "选择保存目录",
            self.config.get_save_directory()
        )
        if directory:
            self.save_dir_input.setText(directory)
    
    def browse_cookies_file(self):
        """浏览 cookies 文件"""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 Cookies 文件",
            "",
            "文本文件 (*.txt);;所有文件 (*)"
        )
        if file_path:
            self.cookies_input.setText(file_path)
    
    def save_settings(self):
        """保存设置"""
        try:
            # 保存下载目录
            save_dir = self.save_dir_input.text()
            self.config.set('download', 'save_directory', save_dir)
            
            # 保存最大并发数
            max_concurrent = self.max_concurrent_slider.value()
            self.task_manager.update_max_concurrent_tasks(max_concurrent)
            
            # 保存 cookies 文件
            cookies_file = self.cookies_input.text()
            self.config.set('cookies', 'cookies_file', cookies_file)

            # 保存转码选项
            convert_to_mp4 = self.convert_to_mp4_checkbox.isChecked()
            self.config.set_convert_to_mp4(convert_to_mp4)

            # 保存 Webhook 端口
            webhook_port = self.webhook_port_spin.value()
            old_port = self.config.get_webhook_port()
            self.config.set_webhook_port(webhook_port)

            # 如果端口改变，提示用户重启应用
            if webhook_port != old_port:
                QMessageBox.information(
                    self,
                    "提示",
                    "Webhook 端口已修改，需要重启应用才能生效！"
                )
            
            self.logger.info("设置已保存")
            QMessageBox.information(self, "成功", "设置已保存！")
        except Exception as e:
            self.logger.error(f"保存设置失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"保存设置失败: {str(e)}")
    
    def reset_settings(self):
        """重置设置"""
        reply = QMessageBox.question(
            self,
            "确认",
            "确定要重置所有设置为默认值吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            self.config.reset_to_default()
            
            # 更新界面
            self.save_dir_input.setText(self.config.get_save_directory())
            self.max_concurrent_slider.setValue(self.config.get_max_concurrent_tasks())
            self.cookies_input.setText(self.config.get_cookies_file())
            self.convert_to_mp4_checkbox.setChecked(self.config.get_convert_to_mp4())
            self.webhook_port_spin.setValue(self.config.get_webhook_port())
            
            self.logger.info("设置已重置")
            QMessageBox.information(self, "成功", "设置已重置为默认值！")
    
    def closeEvent(self, event):
        """窗口关闭事件"""
        try:
            # 停止定时刷新
            if hasattr(self, 'refresh_timer'):
                self.refresh_timer.stop()
            if hasattr(self, 'ytdlp_timer'):
                self.ytdlp_timer.stop()
            if hasattr(self, 'nm3u8_timer'):
                self.nm3u8_timer.stop()

            # 停止 Webhook 服务器
            if hasattr(self, 'webhook_server'):
                self.webhook_server.stop()

            # 关闭任务管理器
            if hasattr(self, 'task_manager'):
                self.task_manager.shutdown()
            if hasattr(self, 'clip_manager'):
                self.clip_manager.shutdown()

            self.logger.info("桌面端应用关闭")
            event.accept()
        except Exception as e:
            self.logger.error(f"关闭应用时出错: {str(e)}")
            event.accept()  # 即使出错也要接受关闭事件


def _app_icon_path() -> str:
    """定位 app.ico，兼容源码运行与 PyInstaller 打包。

    打包后 app.ico 位于 _internal/（即 sys._MEIPASS），源码运行时位于项目根。
    """
    candidates = [
        os.path.join(getattr(sys, '_MEIPASS', ''), 'app.ico'),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'app.ico'),
        os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), 'app.ico'),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ''


def _set_win_app_user_model_id(app_id: str = 'XLVideo.Desktop.v1') -> None:
    """设置 Windows AppUserModelID，决定任务栏 / Alt+Tab 的图标与分组。

    PyInstaller 程序默认没有该 ID，Windows 会回退到通用图标（任务栏看不
    到 app.ico）。必须在创建 QApplication 之前、且在任何窗口显示之前调用。
    非 Windows 平台静默跳过。
    """
    if os.name != 'nt':
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        # 设置失败不影响应用主体功能，仅可能让任务栏图标回退为默认
        pass


def _force_win_taskbar_icon(hwnd: int) -> None:
    """用 Win32 API 直接给窗口设置图标，确保任务栏 / Alt+Tab 显示 app.ico。

    Qt 的 setWindowIcon 在某些情况下（尤其 PyInstaller 打包后）不会传递到
    Windows 任务栏。这里在窗口创建后直接用 LoadImageW 从文件加载图标，
    再用 WM_SETICON 设置大/小图标，绕过 Qt 的图标传递链。

    必须在窗口 show() 之后调用（此时原生窗口句柄已存在）。
    """
    if os.name != 'nt' or not hwnd:
        return
    try:
        import ctypes
        from ctypes import wintypes

        icon_path = _app_icon_path()
        if not icon_path:
            return

        u = ctypes.windll.user32
        u.LoadImageW.argtypes = [
            wintypes.HINSTANCE, ctypes.c_wchar_p, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        u.LoadImageW.restype = wintypes.HICON
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x10
        hicon = u.LoadImageW(None, icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE)
        if not hicon:
            return
        WM_SETICON = 0x0080
        ICON_SMALL, ICON_BIG = 0, 1
        u.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon)
        u.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon)
    except Exception:
        # 图标设置失败不影响主体功能
        pass


def main():
    """主函数"""
    _set_win_app_user_model_id()
    app = QApplication(sys.argv)

    # 应用级图标：任务栏 / Alt+Tab / 窗口未单独设置时的兜底
    icon_path = _app_icon_path()
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))
    
    # 设置应用程序字体 - 使用现代字体
    font = QFont("Microsoft YaHei UI", 10)
    font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
    app.setFont(font)
    
    # 创建并显示主窗口
    window = MainWindow()
    window.show()

    # 窗口显示后强制设置 Win32 图标，保证任务栏 / Alt+Tab 显示 app.ico
    _force_win_taskbar_icon(int(window.winId()))

    sys.exit(app.exec())


if __name__ == '__main__':
    main()
