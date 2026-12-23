"""桌面端新增标签页：批量下载、批量重命名、视频剪辑。

以 mixin 形式挂到 MainWindow 上，复用 xlvideo.services 的公共规则，
不改动原有主页/设置页的既有逻辑。
"""
import os

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QProgressBar, QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox,
    QFileDialog, QGroupBox, QFormLayout, QDoubleSpinBox, QSpinBox, QCheckBox,
    QComboBox, QStackedWidget, QTextEdit, QScrollArea, QSizePolicy,
    QAbstractSpinBox,
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont

from xlvideo.clip import VIDEO_EXTS, ClipStatus
from xlvideo.services import ServiceError
from xlvideo.tool_paths import base_tools_dir, effective_tool_dir
from xlvideo.services.batch_download import (
    MAX_BATCH_ITEMS, parse_batch_text, add_batch_tasks, build_task_headers, parse_skip_params,
)
from xlvideo.services.file_manager import (
    VALID_RENAME_MODES, batch_rename, check_conflicts, list_directory,
)
from xlvideo.services.clip_service import preview_clip_tasks, add_clip_tasks

RENAME_MODE_LABELS = {
    'find_replace': '查找替换',
    'add_prefix': '添加前缀',
    'add_suffix': '添加后缀',
    'sequential': '序号重命名',
    'delete_chars': '首尾替换',
    'case_convert': '大小写转换',
    'regex_replace': '正则替换',
}
CLIP_MODE_LABELS = {
    'stream_copy': '流复制（快）',
    'reencode': '重新编码（精确）',
}


class DesktopTabsMixin:
    """为 MainWindow 提供三个新标签页及 FFmpeg 设置区。"""

    # ---------------- 通用小工具 ----------------

    def _make_readonly_line(self, placeholder='') -> QLineEdit:
        line = QLineEdit()
        line.setReadOnly(True)
        line.setPlaceholderText(placeholder)
        line.setMinimumHeight(22)
        return line

    def _make_button(self, text: str, object_name: str = 'secondary', width: int = 0) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(object_name)
        button.setMinimumHeight(24)
        if width:
            # 全局样式有 24px 左右内边距，固定宽度会把中文文字裁掉；
            # 这里只给最小宽度，让 sizeHint 决定最终宽度。
            button.setMinimumWidth(width)
        return button

    def _style_form(self, form: QFormLayout):
        """统一表单密度：标签至少 96px、字段拉伸、行距 10px。"""
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        for row in range(form.rowCount()):
            item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if item is not None and item.widget() is not None:
                item.widget().setMinimumWidth(96)

    def _compact_group(self, group: QGroupBox, top: int = 4, bottom: int = 8):
        """统一收紧分组上内边距，避免标题下第一行离顶部过远。"""
        group.setStyleSheet('QGroupBox { margin-top: 16px; padding-top: 4px; }')
        layout = group.layout()
        if layout is not None:
            margins = layout.contentsMargins()
            layout.setContentsMargins(margins.left(), top, margins.right(), bottom)

    @staticmethod
    def _flat_spin(spin):
        """去掉数字框的上下箭头并加高，让数字真正水平居中、不贴下边框。

        _compact_inputs 会把所有输入框压到 22px，字体较大时文字贴底；
        箭头按钮又占掉右侧空间，数字看起来偏左。这里统一处理纯数字框。
        键盘输入和鼠标滚轮调节仍然可用。
        """
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        spin.setProperty('compactExempt', True)
        spin.setMinimumHeight(30)
        spin.setMaximumHeight(30)
        return spin

    def _compact_inputs(self):
        """输入框高度统一缩到原来的一半（44/40 → 22）。"""
        for cls in (QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox):
            for widget in self.findChildren(cls):
                if widget.property('compactExempt'):
                    continue
                widget.setMinimumHeight(22)
                widget.setMaximumHeight(22)
                if isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                    widget.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def _compact_buttons(self):
        """按钮/复选框与 22px 输入框同高，避免行高被撑大。"""
        for cls in (QPushButton, QCheckBox):
            for widget in self.findChildren(cls):
                widget.setMinimumHeight(24)
                widget.setMaximumHeight(24)

    def _scroll_wrap(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(widget)
        return scroll

    def _tool_dir_text(self, tool: str) -> str:
        custom = (self.config.get_tool_dir(tool) or '').strip()
        return custom or effective_tool_dir(tool, self.config) or base_tools_dir()

    def _tool_dir_row(self, tool: str, line: QLineEdit) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        line.setMinimumHeight(40)
        line.setMinimumWidth(180)
        line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        line.setText(self._tool_dir_text(tool))
        line.setToolTip('自定义目录优先；留空使用应用同级 tools 目录')
        browse = self._make_button('浏览', width=76)
        browse.clicked.connect(lambda: self._browse_tool_dir(tool))
        reset = self._make_button('默认', width=64)
        reset.clicked.connect(lambda: self._reset_tool_dir(tool))
        layout.addWidget(line, 1)
        layout.addWidget(browse)
        layout.addWidget(reset)
        setattr(self, tool + '_dir_line', line)
        return row

    def _refresh_tool_dir_line(self, tool: str):
        line = getattr(self, tool + '_dir_line', None)
        if line is not None:
            line.setText(self._tool_dir_text(tool))

    def _tools_busy(self) -> bool:
        checks = (
            ('tools_manager', ('downloading', 'cancelling')),
            ('ytdlp_manager', ('checking', 'downloading', 'installing', 'rolling_back')),
            ('nm3u8_manager', ('checking', 'downloading', 'installing', 'cancelling')),
        )
        for attr, statuses in checks:
            manager = getattr(self, attr, None)
            if manager is None:
                continue
            try:
                state = manager.snapshot()
            except Exception:
                continue
            if state.get('busy') or state.get('status') in statuses:
                return True
        return False

    def _browse_tool_dir(self, tool: str):
        if self._tools_busy():
            self._warn('工具正在下载或更新，请完成后再切换目录')
            return
        start = self._tool_dir_text(tool)
        directory = QFileDialog.getExistingDirectory(self, '选择工具目录', start)
        if not directory:
            return
        if not os.path.isdir(directory):
            self._warn('目录不存在或不可访问')
            return
        if not os.access(directory, os.W_OK):
            self._warn('目录不可写，请选择可写入的目录')
            return
        self.config.set_tool_dir(tool, directory)
        self._refresh_tool_dir_line(tool)
        self._after_tool_dir_changed()

    def _reset_tool_dir(self, tool: str):
        if self._tools_busy():
            self._warn('工具正在下载或更新，请完成后再切换目录')
            return
        self.config.set_tool_dir(tool, '')
        self._refresh_tool_dir_line(tool)
        self._after_tool_dir_changed()

    def _after_tool_dir_changed(self):
        try:
            self.tools_manager.detect()
        except Exception:
            pass
        if hasattr(self, 'refresh_tools_status'):
            self.refresh_tools_status()
        if hasattr(self, 'refresh_ytdlp_status'):
            self.refresh_ytdlp_status()
        if hasattr(self, 'refresh_nm3u8_status'):
            self.refresh_nm3u8_status()

    @staticmethod
    def _short_ffmpeg_version(line: str) -> str:
        """ffmpeg -version 首行 → 短版本号，如 ffmpeg version 7.1.2 → 7.1.2"""
        import re
        match = re.search(r'version\s+(\d+(?:\.\d+)+)', line or '')
        return match.group(1) if match else (line or '').split(',')[0].strip() or '未知版本'

    def _fmt_size(self, size: int) -> str:
        if size < 1024:
            return '%d B' % size
        if size < 1024 * 1024:
            return '%.1f KB' % (size / 1024)
        return '%.1f MB' % (size / 1024 / 1024)

    @staticmethod
    def _make_file_cell(text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return item

    def _info(self, text: str):
        QMessageBox.information(self, '提示', text)

    def _warn(self, text: str):
        QMessageBox.warning(self, '提示', text)

    # ---------------- 批量下载 ----------------

    def create_batch_download_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(12)
        layout.setContentsMargins(12, 12, 12, 12)

        input_group = QGroupBox('批量任务列表（每行：名称 链接）')
        input_group.setStyleSheet('QGroupBox { margin-top: 16px; padding-top: 4px; }')
        input_layout = QVBoxLayout(input_group)
        input_layout.setContentsMargins(16, 4, 16, 4)
        input_layout.setSpacing(10)

        self.batch_text = QTextEdit()
        self.batch_text.setPlaceholderText(
            '名称1 https://example.com/video1\n'
            '名称2 https://example.com/video2\n\n'
            '名称可含空格，按最后一个空白拆分；# 开头为注释；单次最多 200 条'
        )
        self.batch_text.setMinimumHeight(160)
        input_layout.addWidget(self.batch_text)

        skip_layout = QHBoxLayout()
        skip_layout.setSpacing(10)
        self.batch_skip_start = QDoubleSpinBox()
        self.batch_skip_start.setRange(0, 86400)
        self.batch_skip_start.setDecimals(1)
        self.batch_skip_start.setMinimumHeight(40)
        self.batch_skip_start.setFixedWidth(72)
        self._flat_spin(self.batch_skip_start)
        self.batch_skip_end = QDoubleSpinBox()
        self.batch_skip_end.setRange(0, 86400)
        self.batch_skip_end.setDecimals(1)
        self.batch_skip_end.setMinimumHeight(40)
        self.batch_skip_end.setFixedWidth(72)
        self._flat_spin(self.batch_skip_end)
        self.batch_exact_cut = QCheckBox('精确切点（重编码，较慢）')
        self.batch_exact_cut.setMinimumHeight(40)
        skip_layout.addWidget(QLabel('跳过开头(秒):'))
        skip_layout.addWidget(self.batch_skip_start)
        skip_layout.addWidget(QLabel('跳过结尾(秒):'))
        skip_layout.addWidget(self.batch_skip_end)
        skip_layout.addWidget(self.batch_exact_cut)
        skip_layout.addStretch()
        input_layout.addLayout(skip_layout)
        layout.addWidget(input_group)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        preview_btn = self._make_button('检查 / 预览')
        preview_btn.clicked.connect(self.batch_preview)
        submit_btn = self._make_button('开始批量下载', 'success')
        submit_btn.clicked.connect(self.batch_submit)
        clear_btn = self._make_button('清空')
        clear_btn.clicked.connect(self.batch_text.clear)
        actions.addWidget(preview_btn)
        actions.addWidget(submit_btn)
        actions.addWidget(clear_btn)
        self.batch_summary = QLabel('尚未解析')
        self.batch_summary.setWordWrap(True)
        actions.addWidget(self.batch_summary, 1)
        layout.addLayout(actions)

        list_group = QGroupBox('解析结果')
        list_layout = QVBoxLayout(list_group)
        self.batch_preview_table = QTableWidget()
        self.batch_preview_table.setColumnCount(4)
        self.batch_preview_table.setHorizontalHeaderLabels(['行号', '名称', '链接', '检查结果'])
        header = self.batch_preview_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.batch_preview_table.setColumnWidth(0, 60)
        self.batch_preview_table.verticalHeader().setVisible(False)
        list_layout.addWidget(self.batch_preview_table)
        note = QLabel('提交后进度统一显示在「主页」任务列表。')
        note.setWordWrap(True)
        note.setStyleSheet('color: #6c757d; font-size: 12px;')
        list_layout.addWidget(note)
        self._compact_group(list_group, top=4, bottom=8)
        layout.addWidget(list_group)
        return widget

    def batch_preview(self):
        parsed = parse_batch_text(self.batch_text.toPlainText())
        rows = parsed['rows']
        self.batch_preview_table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = [
                str(row['line']), row['name'] or '-', row['url'] or '-',
                '可提交' if row['status'] == 'ok'
                else ('已跳过：' + row['reason'] if row['status'] == 'duplicate' else '无效：' + row['reason']),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if row['status'] != 'ok':
                    item.setForeground(Qt.GlobalColor.darkGray)
                self.batch_preview_table.setItem(row_index, col, item)
        invalid = sum(1 for r in rows if r['status'] == 'invalid')
        duplicate = sum(1 for r in rows if r['status'] == 'duplicate')
        self.batch_summary.setText(
            '共 %d 行 · 可提交 %d · 无效 %d · 重复 %d'
            % (len(rows), len(parsed['submit_items']), invalid, duplicate)
        )
        if not rows:
            self._warn('请先粘贴任务，每行格式：名称 链接')

    def batch_submit(self):
        parsed = parse_batch_text(self.batch_text.toPlainText())
        self.batch_preview()
        if not parsed['rows'] or not parsed['submit_items']:
            self._warn('没有可提交的任务，请先修正预览中标红的行')
            return
        if len(parsed['submit_items']) > MAX_BATCH_ITEMS:
            self._warn('单次最多提交 %d 条，当前 %d 条，请分批提交'
                       % (MAX_BATCH_ITEMS, len(parsed['submit_items'])))
            return

        data = {
            'skip_start': self.batch_skip_start.value(),
            'skip_end': self.batch_skip_end.value(),
            'exact_cut': self.batch_exact_cut.isChecked(),
            'user_agent': '',
            'referer': '',
        }
        skip_start, skip_end, exact_cut, error = parse_skip_params(data)
        if error:
            self._warn(error)
            return

        headers = build_task_headers(data, self.config)
        try:
            result = add_batch_tasks(
                self.task_manager, parsed['submit_items'], headers=headers,
                skip_start=skip_start, skip_end=skip_end, exact_cut=exact_cut,
            )
        except ServiceError as exc:
            self._warn(exc.message)
            return

        self.logger.info(
            '桌面端批量添加任务: 提交 %d, 成功 %d, 跳过 %d, 失败 %d'
            % (result['total'], result['added'], result['skipped'], result['failed'])
        )
        self._info(
            '已提交 %d 条：成功 %d · 跳过 %d · 失败 %d\n进度请到「主页」查看。'
            % (result['total'], result['added'], result['skipped'], result['failed'])
        )
        self.refresh_task_list()

    # ---------------- 目录浏览（重命名 / 剪辑共用） ----------------

    def _browse_root(self, kind: str):
        default = self.config.get('paths', kind + '_root', '') or self.config.get_save_directory()
        path = QFileDialog.getExistingDirectory(self, '选择目录', default)
        if not path:
            return
        self.config.set('paths', kind + '_root', path)
        setattr(self, kind + '_root', path)
        getattr(self, kind + '_root_input').setText(path)
        self._navigate(kind, path)

    def _navigate(self, kind: str, path: str):
        root = getattr(self, kind + '_root')
        try:
            listing = list_directory(path, [root])
        except ServiceError as exc:
            self._warn(exc.message)
            return

        files = listing['files']
        if kind == 'clip':
            files = [f for f in files if os.path.splitext(f['name'])[1].lower() in VIDEO_EXTS]
        setattr(self, kind + '_current', listing['current'])
        setattr(self, kind + '_entries', listing['directories'] + files)
        getattr(self, kind + '_breadcrumb').setText(listing['current'])
        self._render_file_table(kind)

    def _go_up(self, kind: str):
        root = getattr(self, kind + '_root')
        current = getattr(self, kind + '_current') or root
        parent = os.path.dirname(current)
        if parent == current or not (parent == root or parent.startswith(root + os.sep)):
            parent = root
        self._navigate(kind, parent)

    def _set_updating(self, kind: str, value: bool):
        setattr(self, '_' + kind + '_updating', value)

    def _is_updating(self, kind: str) -> bool:
        return bool(getattr(self, '_' + kind + '_updating', False))

    def _render_file_table(self, kind: str):
        table = getattr(self, kind + '_file_table')
        entries = getattr(self, kind + '_entries') or []
        selected = self.rename_selected if kind == 'rename' else self.clip_pending
        self._set_updating(kind, True)
        table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            if entry['type'] == 'directory':
                open_btn = QPushButton('打开')
                open_btn.setObjectName('secondary')
                open_btn.setFixedHeight(24)
                open_btn.setToolTip('进入此目录')
                open_btn.setStyleSheet(
                    'QPushButton { padding: 2px 10px; font-size: 12px; border-radius: 8px; }'
                )
                open_btn.clicked.connect(
                    lambda checked=False, p=entry['path'], k=kind: self._navigate(k, p)
                )
                table.setCellWidget(row, 0, open_btn)
            else:
                box = QCheckBox('选择')
                box.setFixedHeight(24)
                box.setStyleSheet('QCheckBox { padding: 0 4px; font-size: 12px; }')
                box.setToolTip('勾选加入待处理文件')
                box.setChecked(entry['path'] in selected)
                box.stateChanged.connect(
                    lambda state, p=entry['path'], k=kind: self._on_file_checked(
                        k, p, state == int(Qt.CheckState.Checked.value)
                    )
                )
                table.setCellWidget(row, 0, box)
            table.setItem(row, 1, self._make_file_cell(entry['name']))
            table.setItem(row, 2, self._make_file_cell(
                '-' if entry['type'] == 'directory' else self._fmt_size(entry['size'])
            ))
            table.setItem(row, 3, self._make_file_cell(
                '-' if entry['type'] == 'directory' else entry['modified']
            ))
        self._set_updating(kind, False)
        count = sum(1 for e in entries if e['type'] == 'file')
        getattr(self, kind + '_file_info').setText('%d 个文件' % count)
        self._refresh_select_all(kind, entries, selected)

    def _refresh_select_all(self, kind: str, entries: list, selected):
        select_all = getattr(self, kind + '_select_all', None)
        if select_all is None:
            return
        files = [e['path'] for e in entries if e['type'] == 'file']
        select_all.blockSignals(True)
        select_all.setChecked(bool(files) and all(path in selected for path in files))
        select_all.blockSignals(False)

    def _on_file_checked(self, kind: str, path: str, checked: bool):
        if self._is_updating(kind):
            return
        if kind == 'rename':
            if checked:
                self.rename_selected.add(path)
            else:
                self.rename_selected.discard(path)
        else:
            if checked and os.path.splitext(path)[1].lower() in VIDEO_EXTS:
                self.clip_pending[path] = self._clip_default_params()
            elif not checked:
                self.clip_pending.pop(path, None)
            self._render_clip_pending()
        entries = getattr(self, kind + '_entries') or []
        selected = self.rename_selected if kind == 'rename' else self.clip_pending
        self._refresh_select_all(kind, entries, selected)

    def _on_file_item_changed(self, kind: str, item: QTableWidgetItem):
        if self._is_updating(kind) or item.column() != 0:
            return
        entries = getattr(self, kind + '_entries') or []
        if item.row() >= len(entries):
            return
        entry = entries[item.row()]
        if entry['type'] != 'file':
            return
        checked = item.checkState() == Qt.CheckState.Checked
        self._on_file_checked(kind, entry['path'], checked)

    def _toggle_all_files(self, kind: str, checked: bool):
        table = getattr(self, kind + '_file_table')
        entries = getattr(self, kind + '_entries') or []
        self._set_updating(kind, True)
        for row, entry in enumerate(entries):
            if entry['type'] != 'file':
                continue
            box = table.cellWidget(row, 0)
            if not isinstance(box, QCheckBox):
                continue
            box.setChecked(checked)
            if kind == 'rename':
                if checked:
                    self.rename_selected.add(entry['path'])
                else:
                    self.rename_selected.discard(entry['path'])
            else:
                if checked:
                    self.clip_pending[entry['path']] = self._clip_default_params()
                else:
                    self.clip_pending.pop(entry['path'], None)
        self._set_updating(kind, False)
        if kind == 'clip':
            self._render_clip_pending()

    def _make_file_browser_group(self, kind: str, title: str) -> QGroupBox:
        group = QGroupBox(title)
        layout = QVBoxLayout(group)
        layout.setContentsMargins(16, 20, 16, 16)
        layout.setSpacing(8)

        root_layout = QHBoxLayout()
        root_layout.setSpacing(8)
        root_input = self._make_readonly_line('尚未选择目录')
        root_input.setFixedWidth(260)
        root_input.textChanged.connect(root_input.setToolTip)
        root_btn = self._make_button('选择目录', width=90)
        root_btn.clicked.connect(lambda: self._browse_root(kind))
        up_btn = self._make_button('返回上级', width=90)
        up_btn.clicked.connect(lambda: self._go_up(kind))
        refresh_btn = self._make_button('刷新', width=70)
        refresh_btn.clicked.connect(
            lambda: self._navigate(kind, getattr(self, kind + '_current') or getattr(self, kind + '_root'))
        )
        select_all = QCheckBox('全选文件')
        select_all.stateChanged.connect(
            lambda state: self._toggle_all_files(kind, state == int(Qt.CheckState.Checked.value))
        )
        info = QLabel('0 个文件')
        root_layout.addWidget(root_input)
        root_layout.addWidget(root_btn)
        root_layout.addWidget(up_btn)
        root_layout.addWidget(refresh_btn)
        root_layout.addWidget(select_all)
        root_layout.addWidget(info)
        layout.addLayout(root_layout)
        setattr(self, kind + '_root_input', root_input)
        setattr(self, kind + '_file_info', info)
        setattr(self, kind + '_select_all', select_all)

        breadcrumb = QLabel('请先选择目录')
        breadcrumb.setWordWrap(True)
        breadcrumb.setStyleSheet('color: #6c757d; font-size: 12px;')
        layout.addWidget(breadcrumb)
        setattr(self, kind + '_breadcrumb', breadcrumb)

        table = QTableWidget()
        table.setColumnCount(4)
        table.setHorizontalHeaderLabels(['选择', '名称', '大小', '修改时间'])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 90)
        table.setColumnWidth(2, 100)
        table.setColumnWidth(3, 150)
        table.setWordWrap(False)
        # 全局 QTableWidget::item 上下 padding 12px 会把单元格控件压扁/顶偏，
        # 文件浏览表单独收紧 padding 并抬高行高，让按钮/复选框与文字垂直居中。
        table.setStyleSheet('QTableWidget::item { padding: 4px 8px; }')
        table.verticalHeader().setDefaultSectionSize(40)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.itemChanged.connect(lambda item: self._on_file_item_changed(kind, item))
        table.itemDoubleClicked.connect(
            lambda item: self._navigate(kind, getattr(self, kind + '_entries')[item.row()]['path'])
            if item.column() == 1 and getattr(self, kind + '_entries')[item.row()]['type'] == 'directory'
            else None
        )
        layout.addWidget(table)
        setattr(self, kind + '_file_table', table)

        saved_root = self.config.get('paths', kind + '_root', '')
        root = saved_root if saved_root and os.path.isdir(saved_root) else ''
        if not root:
            default_dir = self.config.get_save_directory()
            root = default_dir if os.path.isdir(default_dir) else ''
        setattr(self, kind + '_root', root)
        setattr(self, kind + '_current', root)
        setattr(self, kind + '_entries', [])
        self._set_updating(kind, False)
        if root:
            root_input.setText(root)
            self._navigate(kind, root)
        self._compact_group(group, top=4, bottom=8)
        return group

    # ---------------- 批量重命名 ----------------

    def create_rename_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(12)
        layout.setContentsMargins(12, 12, 12, 12)

        self.rename_selected = set()
        layout.addWidget(self._make_file_browser_group('rename', '选择目录与文件'))

        mode_group = QGroupBox('批量重命名模式')
        # 全局 QGroupBox 的 padding-top 是 20px，模式组只有下拉框+参数，
        # 单独收紧到 4px，首个控件与上边框的距离约减半。
        mode_group.setStyleSheet('QGroupBox { margin-top: 16px; padding-top: 4px; }')
        mode_layout = QVBoxLayout(mode_group)
        mode_layout.setContentsMargins(16, 8, 16, 8)
        mode_layout.setSpacing(6)

        self.rename_mode_combo = QComboBox()
        for mode in VALID_RENAME_MODES:
            self.rename_mode_combo.addItem(RENAME_MODE_LABELS[mode], mode)
        self.rename_mode_combo.setFixedWidth(200)
        mode_layout.addWidget(self.rename_mode_combo)

        self.rename_param_stack = QStackedWidget()
        self.rename_param_stack.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        self.rename_widgets = {}
        specs = {
            'find_replace': [('find', '查找', QLineEdit), ('replace', '替换为', QLineEdit)],
            'add_prefix': [('prefix', '前缀文本', QLineEdit)],
            'add_suffix': [('suffix', '后缀文本', QLineEdit)],
            'sequential': [
                ('format', '格式（{seq} 占位符）', QLineEdit),
                ('start', '起始序号', QSpinBox), ('step', '步长', QSpinBox),
                ('pad', '补零位数', QSpinBox),
            ],
            'delete_chars': [
                ('direction', '替换位置', QComboBox),
                ('count', '字符数', QSpinBox),
                ('replacement', '替换为', QLineEdit),
            ],
            'regex_replace': [('pattern', '正则表达式', QLineEdit),
                              ('replacement', '替换为', QLineEdit)],
        }
        for mode in VALID_RENAME_MODES:
            page = QWidget()
            form = QFormLayout(page)
            form.setContentsMargins(8, 4, 8, 4)
            widgets = {}
            if mode == 'case_convert':
                combo = QComboBox()
                combo.setFixedWidth(200)
                combo.addItem('全小写', 'lower')
                combo.addItem('全大写', 'upper')
                combo.addItem('首字母大写', 'capitalize')
                combo.addItem('每个单词首字母大写', 'title')
                form.addRow('转换方式:', combo)
                widgets['case'] = combo
            else:
                for key, label, widget_type in specs.get(mode, []):
                    if widget_type is QComboBox:
                        control = QComboBox()
                        control.setMinimumHeight(40)
                        control.setFixedWidth(200)
                        control.addItem('开头', 'start')
                        control.addItem('结尾', 'end')
                        form.addRow(label + ':', control)
                        widgets[key] = control
                        continue
                    control = widget_type()
                    if widget_type is QLineEdit:
                        control.setMinimumHeight(40)
                        control.setFixedWidth(200)
                        if key == 'format':
                            control.setText('文件_{seq}')
                        if key == 'replacement':
                            control.setPlaceholderText('留空则删除这些字符')
                    else:
                        control.setMinimumHeight(40)
                        control.setFixedWidth(88)
                        control.setRange(0, 10000)
                        control.setValue({'start': 1, 'step': 1, 'pad': 2, 'count': 1}.get(key, 0))
                        self._flat_spin(control)
                    form.addRow(label + ':', control)
                    widgets[key] = control
            self._style_form(form)
            self.rename_param_stack.addWidget(page)
            self.rename_widgets[mode] = widgets
        self.rename_mode_combo.currentIndexChanged.connect(
            lambda index: self.rename_param_stack.setCurrentIndex(index)
        )
        self.rename_mode_combo.currentIndexChanged.connect(self._fit_rename_stack)
        mode_layout.addWidget(self.rename_param_stack)
        self._fit_rename_stack(self.rename_mode_combo.currentIndex())
        layout.addWidget(mode_group)

        action_layout = QHBoxLayout()
        preview_btn = self._make_button('预览')
        preview_btn.clicked.connect(self.rename_preview)
        execute_btn = self._make_button('执行批量重命名', 'success')
        execute_btn.clicked.connect(self.rename_execute)
        action_layout.addWidget(preview_btn)
        action_layout.addWidget(execute_btn)
        self.rename_conflict_label = QLabel('先预览，再执行')
        self.rename_conflict_label.setWordWrap(True)
        action_layout.addWidget(self.rename_conflict_label, 1)
        layout.addLayout(action_layout)

        self.rename_preview_table = QTableWidget()
        self.rename_preview_table.setColumnCount(2)
        self.rename_preview_table.setHorizontalHeaderLabels(['原文件名', '新文件名'])
        self.rename_preview_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.rename_preview_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.rename_preview_table.verticalHeader().setVisible(False)
        self.rename_preview_table.setMinimumHeight(180)
        layout.addWidget(self.rename_preview_table)
        return widget

    def _fit_rename_stack(self, index: int):
        """堆栈默认按最高页面撑高；切模式后按当前页收缩，去掉底部留白。"""
        page = self.rename_param_stack.widget(index)
        if page is None:
            return
        self.rename_param_stack.setFixedHeight(page.sizeHint().height())
        # QStackedWidget 的尺寸变化不会自动触发外层 QGroupBox 重新布局
        self.rename_param_stack.updateGeometry()
        parent = self.rename_param_stack.parentWidget()
        if parent is not None:
            parent.updateGeometry()
            if parent.layout() is not None:
                parent.layout().invalidate()

    def _rename_params(self) -> dict:
        mode = self.rename_mode_combo.currentData()
        widgets = self.rename_widgets.get(mode, {})
        params = {}
        for key, control in widgets.items():
            if isinstance(control, QComboBox):
                params[key] = control.currentData()
            elif isinstance(control, QSpinBox):
                params[key] = control.value()
            else:
                params[key] = control.text()
        return params

    def rename_preview(self):
        files = sorted(self.rename_selected)
        if not files:
            self._warn('请先勾选要重命名的文件')
            return
        mode = self.rename_mode_combo.currentData()
        try:
            result = batch_rename(files, mode, self._rename_params(),
                                  [self.rename_root], preview_only=True)
        except ServiceError as exc:
            self._warn(exc.message)
            return
        previews = result['previews']
        self.rename_preview_table.setRowCount(len(previews))
        for row, item in enumerate(previews):
            self.rename_preview_table.setItem(row, 0, QTableWidgetItem(item['old_name']))
            self.rename_preview_table.setItem(row, 1, QTableWidgetItem(
                item['new_name'] if item['changed'] else item['old_name'] + '（未变化）'
            ))
        conflict = check_conflicts(previews)
        self.rename_conflict_label.setText(
            '冲突：' + conflict if conflict else '预览 %d 项，无冲突' % len(previews)
        )

    def rename_execute(self):
        files = sorted(self.rename_selected)
        if not files:
            self._warn('请先勾选要重命名的文件')
            return
        reply = QMessageBox.question(
            self, '确认', '确定要对选中的 %d 个文件执行批量重命名吗？' % len(files),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        mode = self.rename_mode_combo.currentData()
        try:
            result = batch_rename(files, mode, self._rename_params(),
                                  [self.rename_root], preview_only=False)
        except ServiceError as exc:
            self._warn(exc.message)
            return
        self.rename_selected.clear()
        self._navigate('rename', self.rename_current)
        if result['errors']:
            detail = '\n'.join('%s: %s' % (e['old'], e['error']) for e in result['errors'][:10])
            self._warn('成功 %d 项，失败 %d 项：\n%s'
                       % (len(result['renamed']), len(result['errors']), detail))
        else:
            self._info('批量重命名完成，共 %d 项。' % len(result['renamed']))

    # ---------------- 视频剪辑 ----------------

    def _clip_default_params(self) -> dict:
        return {
            'trim_start': self.clip_global_start.value(),
            'trim_end': self.clip_global_end.value(),
            'mode': self.clip_global_mode.currentData(),
            'enable_subtitle': self.clip_global_subtitle.isChecked(),
        }

    def create_clip_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(12)
        layout.setContentsMargins(12, 12, 12, 12)

        self.clip_pending = {}
        self._clip_pending_rows = []
        self._clip_status_rows = {}
        layout.addWidget(self._make_file_browser_group('clip', '选择目录与视频'))

        global_group = QGroupBox('全局参数')
        global_layout = QVBoxLayout(global_group)
        global_layout.setContentsMargins(16, 12, 16, 12)
        global_layout.setSpacing(6)
        self.clip_global_start = QDoubleSpinBox()
        self.clip_global_end = QDoubleSpinBox()
        for spin in (self.clip_global_start, self.clip_global_end):
            spin.setRange(0, 86400)
            spin.setDecimals(1)
            spin.setMinimumHeight(40)
            spin.setFixedWidth(72)
            self._flat_spin(spin)
        self.clip_global_mode = QComboBox()
        for mode, label in CLIP_MODE_LABELS.items():
            self.clip_global_mode.addItem(label, mode)
        self.clip_global_mode.setMinimumHeight(40)
        self.clip_global_mode.setFixedWidth(140)
        self.clip_global_mode.setToolTip('流复制速度快；重新编码切点更精确但耗时')
        self.clip_global_subtitle = QCheckBox('写入软字幕')
        self.clip_global_subtitle.setToolTip('写入视频同目录、同名的字幕文件（软字幕轨道）')
        self.clip_global_subtitle.setMinimumHeight(40)
        apply_btn = self._make_button('应用全部')
        apply_btn.clicked.connect(self.clip_apply_global)

        param_row = QHBoxLayout()
        param_row.setSpacing(12)
        # 每个「标签 + 控件」打成一组，组内紧贴，组间留呼吸空间。
        for label_text, control in (
            ('开头(秒):', self.clip_global_start),
            ('结尾(秒):', self.clip_global_end),
            ('模式:', self.clip_global_mode),
        ):
            pair = QHBoxLayout()
            pair.setContentsMargins(0, 0, 0, 0)
            pair.setSpacing(2)
            pair.addWidget(QLabel(label_text))
            pair.addWidget(control)
            param_row.addLayout(pair)
        param_row.addWidget(self.clip_global_subtitle)
        param_row.addWidget(apply_btn)
        param_row.addStretch(1)
        global_layout.addLayout(param_row)

        self.clip_ffmpeg_label = QLabel('FFmpeg 状态检测中…')
        self.clip_ffmpeg_label.setWordWrap(True)
        self.clip_ffmpeg_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.clip_ffmpeg_label.setStyleSheet('color: #6c757d; font-size: 11px;')
        global_layout.addWidget(self.clip_ffmpeg_label)
        self._compact_group(global_group, top=4, bottom=4)
        layout.addWidget(global_group)

        pending_group = QGroupBox('待处理文件与任务')
        pending_layout = QVBoxLayout(pending_group)
        pending_layout.setContentsMargins(16, 20, 16, 16)
        pending_layout.setSpacing(8)
        action_layout = QHBoxLayout()
        preview_btn = self._make_button('预检参数')
        preview_btn.clicked.connect(self.clip_preview)
        submit_btn = self._make_button('批量提交', 'success')
        submit_btn.clicked.connect(self.clip_submit)
        clear_btn = self._make_button('清除已完成')
        clear_btn.clicked.connect(self.clip_clear_completed)
        action_layout.addWidget(preview_btn)
        action_layout.addWidget(submit_btn)
        action_layout.addWidget(clear_btn)
        action_layout.addStretch()
        pending_layout.addLayout(action_layout)

        self.clip_pending_table = QTableWidget()
        self.clip_pending_table.setColumnCount(9)
        self.clip_pending_table.setHorizontalHeaderLabels([
            '文件', '开头秒', '结尾秒', '模式', '字幕', '进度', '状态', '信息', '操作'
        ])
        header = self.clip_pending_table.horizontalHeader()
        for col in (1, 2, 3, 4, 5, 6, 7, 8):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
        self.clip_pending_table.setColumnWidth(1, 78)
        self.clip_pending_table.setColumnWidth(2, 78)
        self.clip_pending_table.setColumnWidth(3, 140)
        self.clip_pending_table.setColumnWidth(4, 64)
        self.clip_pending_table.setColumnWidth(5, 90)
        self.clip_pending_table.setColumnWidth(6, 80)
        self.clip_pending_table.setColumnWidth(7, 180)
        self.clip_pending_table.setColumnWidth(8, 70)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(50)
        self.clip_pending_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.clip_pending_table.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding
        )
        self.clip_pending_table.setMinimumWidth(0)
        self.clip_pending_table.verticalHeader().setVisible(False)
        self.clip_pending_table.setMinimumHeight(180)
        pending_layout.addWidget(self.clip_pending_table)

        self.clip_preview_label = QLabel('勾选视频后可预检裁剪参数与字幕')
        self.clip_preview_label.setWordWrap(True)
        pending_layout.addWidget(self.clip_preview_label)
        self._compact_group(pending_group, top=4, bottom=8)
        layout.addWidget(pending_group)
        self._render_clip_pending()
        return widget

    def _render_clip_pending(self):
        if not hasattr(self, 'clip_pending_table'):
            return
        paths = list(self.clip_pending)
        self._clip_pending_rows = list(paths)
        self._clip_status_rows = {}
        table = self.clip_pending_table
        table.setRowCount(len(paths))
        for row, path in enumerate(paths):
            params = self.clip_pending[path]
            table.setItem(row, 0, QTableWidgetItem(os.path.basename(path)))

            start_spin = QDoubleSpinBox()
            start_spin.setRange(0, 86400)
            start_spin.setDecimals(1)
            start_spin.setValue(params['trim_start'])
            self._flat_spin(start_spin)
            start_spin.valueChanged.connect(
                lambda value, p=path: self._clip_param_changed(p, 'trim_start', value)
            )
            table.setCellWidget(row, 1, start_spin)

            end_spin = QDoubleSpinBox()
            end_spin.setRange(0, 86400)
            end_spin.setDecimals(1)
            end_spin.setValue(params['trim_end'])
            self._flat_spin(end_spin)
            end_spin.valueChanged.connect(
                lambda value, p=path: self._clip_param_changed(p, 'trim_end', value)
            )
            table.setCellWidget(row, 2, end_spin)

            mode_combo = QComboBox()
            for mode, label in CLIP_MODE_LABELS.items():
                mode_combo.addItem(label, mode)
            mode_combo.setCurrentIndex(mode_combo.findData(params['mode']))
            mode_combo.setMinimumHeight(30)
            mode_combo.setMaximumHeight(30)
            mode_combo.currentIndexChanged.connect(
                lambda _index, p=path, combo=mode_combo: self._clip_param_changed(
                    p, 'mode', combo.currentData()
                )
            )
            table.setCellWidget(row, 3, mode_combo)

            subtitle = QCheckBox()
            subtitle.setChecked(params['enable_subtitle'])
            subtitle.stateChanged.connect(
                lambda state, p=path: self._clip_param_changed(
                    p, 'enable_subtitle', state == int(Qt.CheckState.Checked.value)
                )
            )
            table.setCellWidget(row, 4, subtitle)

            progress = QProgressBar()
            progress.setRange(0, 100)
            table.setCellWidget(row, 5, progress)
            table.setItem(row, 6, QTableWidgetItem('等待中'))
            table.setItem(row, 7, QTableWidgetItem(''))

            remove_btn = self._make_button('移除', width=60)
            remove_btn.clicked.connect(lambda _checked, p=path: self._clip_remove(p))
            table.setCellWidget(row, 8, remove_btn)

    def _clip_param_changed(self, path: str, key: str, value):
        if path in self.clip_pending:
            self.clip_pending[path][key] = value

    def _clip_remove(self, path: str):
        self.clip_pending.pop(path, None)
        table = getattr(self, 'clip_file_table', None)
        if table is not None:
            self._set_updating('clip', True)
            for row, entry in enumerate(getattr(self, 'clip_entries') or []):
                if entry['path'] == path:
                    table.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
                    break
            self._set_updating('clip', False)
        self._render_clip_pending()

    def clip_apply_global(self):
        params = self._clip_default_params()
        for path in self.clip_pending:
            self.clip_pending[path] = dict(params)
        self._render_clip_pending()
        self._info('已应用到全部 %d 个待处理文件。' % len(self.clip_pending))

    def _clip_items(self) -> list:
        return [
            {'path': path, **dict(params)}
            for path, params in self.clip_pending.items()
        ]

    def clip_preview(self):
        items = self._clip_items()
        if not items:
            self._warn('请先勾选视频文件')
            return
        try:
            result = preview_clip_tasks(
                items, {'enable_subtitle': self.clip_global_subtitle.isChecked()},
                self.clip_manager.processor, [self.clip_root],
            )
        except ServiceError as exc:
            self._warn(exc.message)
            return
        errors = sum(1 for r in result['results'] if r.get('error'))
        warnings = sum(1 for r in result['results'] if r.get('warning'))
        self.clip_preview_label.setText(
            '预检 %d 项：%d 项有问题，%d 项有提示。详情见各任务「信息」列。'
            % (len(result['results']), errors, warnings)
        )
        for row, entry in enumerate(result['results']):
            if row >= len(self._clip_pending_rows):
                break
            info = entry.get('error') or entry.get('warning') or '可提交'
            item = self.clip_pending_table.item(row, 7)
            if item is None:
                item = QTableWidgetItem('')
                self.clip_pending_table.setItem(row, 7, item)
            item.setText(info)
        self.refresh_clip_tasks()

    def clip_submit(self):
        items = self._clip_items()
        if not items:
            self._warn('请先勾选视频文件')
            return
        data = {'mode': self.clip_global_mode.currentData()}
        try:
            result = add_clip_tasks(
                items, data, self.clip_manager, [self.clip_root], self.clip_manager.processor,
            )
        except ServiceError as exc:
            self._warn(exc.message)
            return
        self._info('%s\n失败明细见各任务「信息」列。' % result['message'])
        self.refresh_clip_tasks()

    def clip_clear_completed(self):
        removed = self.clip_manager.clear_completed()
        self._info('已清除 %d 条剪辑任务记录。' % removed)
        self.refresh_clip_tasks()

    def refresh_clip_tasks(self):
        if not hasattr(self, 'clip_pending_table'):
            return
        tasks = {}
        for task in self.clip_manager.get_all_tasks():
            tasks[os.path.normcase(os.path.abspath(task.input_path))] = task
        for row, path in enumerate(self._clip_pending_rows):
            task = tasks.get(os.path.normcase(os.path.abspath(path)))
            if task is None:
                continue
            progress = self.clip_pending_table.cellWidget(row, 5)
            if isinstance(progress, QProgressBar):
                progress.setValue(int(task.progress))
            status_item = self.clip_pending_table.item(row, 6)
            if status_item is not None:
                status_item.setText(task.status.value)
            info_item = self.clip_pending_table.item(row, 7)
            if info_item is not None:
                info = task.error_message or task.warning_message
                if info and info_item.text() != info:
                    info_item.setText(info)

            running = task.status in (ClipStatus.PENDING, ClipStatus.CLIPPING)
            if self._clip_status_rows.get(row) != (running, task.task_id):
                self._clip_status_rows[row] = (running, task.task_id)
                action_widget = QWidget()
                action_widget.setStyleSheet('background-color: transparent;')
                action_layout = QHBoxLayout(action_widget)
                action_layout.setContentsMargins(4, 2, 4, 2)
                if running:
                    cancel_btn = self._make_button('取消', width=58)
                    cancel_btn.clicked.connect(
                        lambda _checked, tid=task.task_id: self.clip_cancel_task(tid)
                    )
                    action_layout.addWidget(cancel_btn)
                self.clip_pending_table.setCellWidget(row, 8, action_widget)

    def clip_cancel_task(self, task_id: int):
        reply = QMessageBox.question(
            self, '确认', '确定要取消剪辑任务 %d 吗？' % task_id,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes and self.clip_manager.cancel_task(task_id):
            self.logger.info('剪辑任务 %d 已取消' % task_id)
            self.refresh_clip_tasks()

    # ---------------- FFmpeg 设置 ----------------

    def build_ffmpeg_group(self) -> QGroupBox:
        group = QGroupBox('FFmpeg（视频剪辑依赖）')
        layout = QFormLayout(group)
        layout.setContentsMargins(16, 20, 16, 16)
        layout.setSpacing(10)
        self.ffmpeg_dir_line = self._make_readonly_line()
        layout.addRow('目录:', self._tool_dir_row('ffmpeg', self.ffmpeg_dir_line))
        self.ffmpeg_status_label = QLabel('正在检测…')
        self.ffmpeg_status_label.setObjectName('depStatus')
        self.ffmpeg_status_label.setWordWrap(True)
        self.ffmpeg_status_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        layout.addRow('状态:', self.ffmpeg_status_label)
        self.ffmpeg_progress = QProgressBar()
        self.ffmpeg_progress.setRange(0, 100)
        self.ffmpeg_progress.setMinimumHeight(18)
        self.ffmpeg_progress.hide()
        layout.addRow('', self.ffmpeg_progress)

        buttons = QHBoxLayout()
        self.ffmpeg_detect_btn = self._make_button('重新检测')
        self.ffmpeg_detect_btn.clicked.connect(self.detect_ffmpeg)
        self.ffmpeg_install_btn = self._make_button('下载 FFmpeg', 'success')
        self.ffmpeg_install_btn.clicked.connect(self.install_ffmpeg)
        self.ffmpeg_cancel_btn = self._make_button('取消下载')
        self.ffmpeg_cancel_btn.clicked.connect(self.cancel_ffmpeg)
        buttons.addWidget(self.ffmpeg_detect_btn)
        buttons.addWidget(self.ffmpeg_install_btn)
        buttons.addWidget(self.ffmpeg_cancel_btn)
        buttons.addStretch()
        layout.addRow('', buttons)

        hint = QLabel('默认安装到应用同级 tools/；已配置自定义目录时下载到该目录。')
        hint.setWordWrap(True)
        hint.setStyleSheet('color: #6c757d; font-size: 11px;')
        layout.addRow('', hint)
        self._style_form(layout)
        self._compact_group(group, top=4, bottom=8)
        self.refresh_tools_status()
        return group

    def refresh_tools_status(self):
        if not hasattr(self, 'ffmpeg_status_label'):
            return
        try:
            state = self.tools_manager.snapshot(verbose=True)
        except Exception as exc:
            self.ffmpeg_status_label.setText('读取状态失败：%s' % exc)
            return
        if state.get('status') == 'ready':
            version = self._short_ffmpeg_version(state.get('version') or '')
            path = state.get('ffmpeg_path') or ''
            self.ffmpeg_status_label.setText(version + (f'（{path}）' if path else ''))
        else:
            self.ffmpeg_status_label.setText(
                (state.get('message') or '').splitlines()[0]
            )
        busy = state.get('status') in ('downloading', 'cancelling')
        self.ffmpeg_progress.setVisible(busy)
        self.ffmpeg_progress.setValue(int(state.get('progress') or 0))
        self.ffmpeg_detect_btn.setEnabled(not busy)
        needs_install = bool(state.get('needs_install'))
        self.ffmpeg_install_btn.setText('下载到当前目录' if needs_install else '重新下载')
        self.ffmpeg_install_btn.setEnabled(
            bool(state.get('can_install')) and not busy and needs_install
        )
        self.ffmpeg_cancel_btn.setEnabled(busy)
        self._refresh_tool_dir_line('ffmpeg')
        if hasattr(self, 'clip_ffmpeg_label'):
            first_line = (state.get('message') or '').splitlines()[0]
            self.clip_ffmpeg_label.setText(first_line)

    def detect_ffmpeg(self):
        self.tools_manager.detect()
        self.refresh_tools_status()

    def install_ffmpeg(self):
        self.tools_manager.install()
        self.refresh_tools_status()

    def cancel_ffmpeg(self):
        self.tools_manager.cancel()
        self.refresh_tools_status()

    # ---------------- N_m3u8DL-RE 设置 ----------------

    def build_nm3u8_group(self) -> QGroupBox:
        group = QGroupBox('N_m3u8DL-RE（m3u8 下载依赖）')
        layout = QFormLayout(group)
        layout.setContentsMargins(16, 20, 16, 16)
        layout.setSpacing(10)
        self.nm3u8_dir_line = self._make_readonly_line()
        layout.addRow('目录:', self._tool_dir_row('n_m3u8dl_re', self.nm3u8_dir_line))
        self.nm3u8_status_label = QLabel('正在检测…')
        self.nm3u8_status_label.setObjectName('depStatus')
        self.nm3u8_status_label.setWordWrap(True)
        self.nm3u8_status_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        layout.addRow('状态:', self.nm3u8_status_label)
        self.nm3u8_progress = QProgressBar()
        self.nm3u8_progress.setRange(0, 100)
        self.nm3u8_progress.setMinimumHeight(18)
        self.nm3u8_progress.hide()
        layout.addRow('', self.nm3u8_progress)

        buttons = QHBoxLayout()
        self.nm3u8_detect_btn = self._make_button('重新检测')
        self.nm3u8_detect_btn.clicked.connect(self.detect_nm3u8)
        self.nm3u8_download_btn = self._make_button('下载最新版', 'success')
        self.nm3u8_download_btn.clicked.connect(self.install_nm3u8)
        self.nm3u8_fixed_btn = self._make_button('恢复固定版本')
        self.nm3u8_fixed_btn.setToolTip('恢复固定的 v0.6.0-beta')
        self.nm3u8_fixed_btn.clicked.connect(self.restore_nm3u8)
        self.nm3u8_cancel_btn = self._make_button('取消下载')
        self.nm3u8_cancel_btn.clicked.connect(self.cancel_nm3u8)
        buttons.addWidget(self.nm3u8_detect_btn)
        buttons.addWidget(self.nm3u8_download_btn)
        buttons.addWidget(self.nm3u8_fixed_btn)
        buttons.addWidget(self.nm3u8_cancel_btn)
        buttons.addStretch()
        layout.addRow('', buttons)

        hint = QLabel(
            '「下载/更新」点击时才查询 GitHub 最新版并校验 SHA256；'
            '查询失败直接报错，不自动降级。固定版本用于恢复已知可用版本。'
        )
        hint.setWordWrap(True)
        hint.setStyleSheet('color: #6c757d; font-size: 11px;')
        layout.addRow('', hint)
        self._style_form(layout)
        self._compact_group(group, top=4, bottom=8)
        self.refresh_nm3u8_status()
        return group

    def refresh_nm3u8_status(self):
        if not hasattr(self, 'nm3u8_status_label') or not hasattr(self, 'nm3u8_manager'):
            return
        try:
            state = self.nm3u8_manager.snapshot()
        except Exception as exc:
            self.nm3u8_status_label.setText('读取状态失败：%s' % exc)
            return
        if state.get('status') in ('ready', 'idle') and (state.get('version') or ''):
            version = state['version'].splitlines()[0] if state['version'] else ''
            path = state.get('path') or ''
            self.nm3u8_status_label.setText(version + (f'（{path}）' if path else ''))
        else:
            self.nm3u8_status_label.setText(
                (state.get('message') or '').splitlines()[0]
            )
        busy = bool(state.get('busy'))
        self.nm3u8_progress.setVisible(busy)
        self.nm3u8_progress.setValue(int(state.get('progress') or 0))
        needs_install = bool(state.get('needs_install'))
        self.nm3u8_download_btn.setText('下载最新版' if needs_install else '更新到最新版')
        self.nm3u8_download_btn.setEnabled(bool(state.get('can_install')) and not busy)
        self.nm3u8_fixed_btn.setEnabled(bool(state.get('can_install')) and not busy)
        self.nm3u8_cancel_btn.setEnabled(busy)
        self.nm3u8_detect_btn.setEnabled(not busy)
        self._refresh_tool_dir_line('n_m3u8dl_re')
        if hasattr(self, 'nm3u8_timer'):
            if busy:
                self.nm3u8_timer.start(1500)
            else:
                self.nm3u8_timer.stop()

    def detect_nm3u8(self):
        self.refresh_nm3u8_status()

    def install_nm3u8(self):
        self.nm3u8_manager.download_latest_async()
        self.refresh_nm3u8_status()

    def restore_nm3u8(self):
        reply = QMessageBox.question(
            self, '确认恢复',
            '确定下载并恢复固定的 N_m3u8DL-RE v0.6.0-beta 吗？当前版本会被替换。',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.nm3u8_manager.restore_fixed_async()
        self.refresh_nm3u8_status()

    def cancel_nm3u8(self):
        self.nm3u8_manager.cancel()
        self.refresh_nm3u8_status()
