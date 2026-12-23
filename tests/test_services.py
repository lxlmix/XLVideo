import os

import pytest

from xlvideo.services import ServiceError
from xlvideo.services.batch_download import (
    MAX_BATCH_ITEMS, add_batch_tasks, parse_batch_text, parse_skip_params,
)
from xlvideo.services.file_manager import (
    batch_rename, check_conflicts, compute_new_name, validate_path,
)
from xlvideo.services.clip_service import (
    add_clip_tasks, parse_bool, parse_clip_number, preview_clip_tasks, validate_clip_items,
)
from xlvideo import tools_manager


class FakeTask:
    def __init__(self, task_id):
        self.task_id = task_id

    def to_dict(self):
        return {'task_id': self.task_id}


class FakeTaskManager:
    def __init__(self):
        self.calls = []

    def add_task(self, url, name, **kwargs):
        self.calls.append((url, name, kwargs))
        return FakeTask(len(self.calls))


class FakeProcessor:
    def get_duration(self, path):
        return 10.0

    def find_all_subtitles(self, path):
        return []

    def find_subtitle(self, path):
        return ''

    @staticmethod
    def build_output_path(path, used_paths):
        return path + '.out.mp4'


class FakeClipManager:
    def __init__(self):
        self.used_output_paths = set()
        self.tasks = []
        self.counter = 0
        self.processor = FakeProcessor()

    def _get_next_task_id(self):
        self.counter += 1
        return self.counter

    def add_task(self, task):
        self.tasks.append(task)
        return task


def test_parse_batch_text_rules():
    raw = (
        '\ufeff# 注释\n'
        '我的 视频 https://a.example/1\n'
        '另一个 名字 https://a.example/2\n'
        '重复 名称 https://a.example/2\n'
        '无链接名称\n'
        '只有链接\n'
    )
    parsed = parse_batch_text(raw)
    assert [item['name'] for item in parsed['submit_items']] == ['我的 视频', '另一个 名字']
    statuses = [row['status'] for row in parsed['rows']]
    assert statuses == ['ok', 'ok', 'duplicate', 'invalid', 'invalid']
    assert parsed['rows'][2]['reason'].startswith('与第 3 行链接重复')


def test_batch_add_dedupe_and_failure_details():
    manager = FakeTaskManager()
    result = add_batch_tasks(
        manager,
        [
            {'line': 1, 'name': 'A', 'url': 'https://a.example/1'},
            {'line': 2, 'name': 'B', 'url': 'https://a.example/1'},
            {'line': 3, 'name': '', 'url': 'https://a.example/2'},
            {'line': 4, 'name': 'D', 'url': 'ftp://bad'},
            {'line': 5, 'name': 'E', 'url': 'https://a.example/3'},
        ],
        headers={'Referer': 'https://a.example'},
        skip_start=1.5, skip_end=2.0, exact_cut=True,
    )
    assert (result['added'], result['skipped'], result['failed']) == (2, 1, 2)
    assert len(manager.calls) == 2
    assert manager.calls[0][2]['skip_start'] == 1.5
    assert manager.calls[0][2]['exact_cut'] is True
    assert result['results'][1]['status'] == 'skipped'


def test_batch_limit_and_skip_validation():
    with pytest.raises(ServiceError):
        add_batch_tasks(
            FakeTaskManager(), [{'name': 'a', 'url': 'https://a.example'}] * (MAX_BATCH_ITEMS + 1),
            headers={}, skip_start=0, skip_end=0, exact_cut=False,
        )
    assert parse_skip_params({'skip_start': 'x'})[3] == 'skip_start 必须是非负数字（秒）'
    assert parse_skip_params({'skip_start': -1})[3] == 'skip_start 必须是非负数字（秒）'


@pytest.mark.parametrize('mode,params,expected', [
    ('find_replace', {'find': '2026', 'replace': ''}, '视频'),
    ('add_prefix', {'prefix': 'P_'}, 'P_视频2026'),
    ('add_suffix', {'suffix': '_v2'}, '视频2026_v2'),
    ('sequential', {'format': '文件_{seq:03d}', 'start': 1, 'step': 2, 'pad': 3}, '文件_001'),
    ('delete_chars', {'direction': 'start', 'count': 2, 'replacement': 'XX'}, 'XX2026'),
    ('case_convert', {'case': 'upper'}, '视频2026'),
    ('regex_replace', {'pattern': r'(\d+)', 'replacement': r'[\1]'}, '视频[2026]'),
])
def test_compute_new_name_all_modes(mode, params, expected):
    base, ext = compute_new_name(mode, '视频2026.mp4', params, 0)
    assert (base, ext) == (expected, 'mp4')


def test_replace_ends_edges():
    # 结尾删除（替换文本留空）
    assert compute_new_name(
        'delete_chars', '视频2026.mp4', {'direction': 'end', 'count': 2}, 0
    ) == ('视频20', 'mp4')
    # x=0 不改名（即使是替换文本非空）
    assert compute_new_name(
        'delete_chars', '视频2026.mp4', {'direction': 'start', 'count': 0, 'replacement': 'X'}, 0
    ) == ('视频2026', 'mp4')
    # x 超出标题长度：整个标题替换为替换文本
    assert compute_new_name(
        'delete_chars', '视频2026.mp4', {'direction': 'end', 'count': 99, 'replacement': '新标题'}, 0
    ) == ('新标题', 'mp4')
    # x 超出标题长度且替换为空：保持原名不变，不生成空名
    assert compute_new_name(
        'delete_chars', '视频2026.mp4', {'direction': 'start', 'count': 99, 'replacement': ''}, 0
    ) == ('视频2026', 'mp4')


def test_batch_rename_preview_conflict_and_execute(tmp_path):
    root = tmp_path / 'root'
    root.mkdir()
    (root / 'a.txt').write_text('a', encoding='utf-8')
    (root / 'b.txt').write_text('b', encoding='utf-8')
    (root / 'c_01.txt').write_text('c', encoding='utf-8')
    files = [str(root / 'a.txt'), str(root / 'b.txt')]

    preview = batch_rename(files, 'sequential',
                           {'format': 'c_{seq:02d}', 'start': 1, 'step': 1, 'pad': 2},
                           [str(root)], preview_only=True)
    assert preview['previews'][0]['new_name'] == 'c_01.txt'
    assert '目标文件已存在' in check_conflicts(preview['previews'])

    result = batch_rename(files, 'add_prefix', {'prefix': 'p_'}, [str(root)])
    assert result['success'] is True
    assert sorted(item['new'] for item in result['renamed']) == ['p_a.txt', 'p_b.txt']

    sanitized = batch_rename([str(root / 'p_a.txt')], 'add_prefix',
                             {'prefix': '../'}, [str(root)])
    assert sanitized['success'] is True
    # 路径分隔符被净化为下划线，文件仍留在根目录内
    assert sorted(p.name for p in root.iterdir()) == ['.._p_a.txt', 'c_01.txt', 'p_b.txt']


def test_validate_path_rejects_outside(tmp_path):
    root = tmp_path / 'allowed'
    root.mkdir()
    outside = tmp_path / 'outside.txt'
    outside.write_text('x', encoding='utf-8')
    real, err = validate_path(str(outside), [str(root)])
    assert real is None and err == '路径不在允许的目录范围内'


def test_clip_number_and_bool_parsing():
    assert parse_clip_number('', 'x') == (0.0, None)
    assert parse_clip_number('1.5', 'x') == (1.5, None)
    assert parse_clip_number('abc', 'x')[1] == 'x必须是数字'
    assert parse_bool('YES') is True
    assert parse_bool('0') is False
    assert parse_bool(None, True) is True
    with pytest.raises(ServiceError):
        validate_clip_items([])


def test_clip_preview_and_submit(tmp_path):
    root = tmp_path / 'videos'
    root.mkdir()
    video = root / 'v.mp4'
    video.write_bytes(b'fake')
    manager = FakeClipManager()
    items = [{'path': str(video), 'trim_start': 1, 'trim_end': 2, 'enable_subtitle': False}]

    preview = preview_clip_tasks(items, {}, manager.processor, [str(root)])
    assert preview['results'][0]['duration'] == 10.0
    assert preview['results'][0]['subtitle_path'] is None

    invalid = preview_clip_tasks(
        [{'path': str(video), 'trim_start': 6, 'trim_end': 5, 'enable_subtitle': False}],
        {}, manager.processor, [str(root)],
    )
    assert '裁剪时间无效' in invalid['results'][0]['error']

    submitted = add_clip_tasks(items, {'mode': 'stream_copy'}, manager, [str(root)], manager.processor)
    assert submitted['submitted'] == 1
    assert manager.tasks[0].output_path.endswith('.out.mp4')


def test_windows_ffmpeg_asset(monkeypatch):
    monkeypatch.setattr(tools_manager.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(tools_manager.platform, 'machine', lambda: 'AMD64')
    asset = tools_manager._current_asset()
    assert asset['archive'] == 'zip'
    assert asset['suffix'] == '.exe'
    assert 'win64-gpl' in asset['url']
    assert len(asset['sha256']) == 64
    assert tools_manager._is_supported_platform() is True
