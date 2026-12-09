import os
import sys

import pytest

from xlvideo import tool_paths
from xlvideo.tool_paths import (
    base_tools_dir,
    binary_filename,
    build_child_env,
    dir_status,
    effective_tool_dir,
    resolve_tool_info,
    set_tools_dir,
)


class FakeConfig:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, section, key, fallback=None):
        return self.values.get((section, key), fallback)


@pytest.fixture(autouse=True)
def restore_tools_dir():
    original = tool_paths._TOOLS_DIR_OVERRIDE
    tool_paths._TOOLS_DIR_OVERRIDE = ''
    yield
    tool_paths._TOOLS_DIR_OVERRIDE = original


def touch(path: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write('test')
    return path


def test_default_tools_dir_uses_app_sibling(monkeypatch, tmp_path):
    app_dir = tmp_path / 'App'
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(app_dir / 'XLVideo.exe'))
    assert tool_paths.default_tools_dir() == str(app_dir / 'tools')


def test_configured_dir_beats_default(monkeypatch, tmp_path):
    custom = tmp_path / 'custom'
    base = tmp_path / 'base'
    monkeypatch.setattr(tool_paths, 'base_tools_dir', lambda: str(base))
    ffmpeg = touch(str(custom / binary_filename('ffmpeg')))
    config = FakeConfig({('tools', 'ffmpeg_dir'): str(custom)})

    path, source, directory = resolve_tool_info('ffmpeg', config)
    assert path == ffmpeg
    assert source == '自定义目录'
    assert directory == str(custom)


def test_missing_custom_binary_falls_back_to_default(monkeypatch, tmp_path):
    custom = tmp_path / 'custom'
    base = tmp_path / 'base'
    custom.mkdir()
    monkeypatch.setattr(tool_paths, 'base_tools_dir', lambda: str(base))
    fallback = touch(str(base / binary_filename('ffmpeg')))
    config = FakeConfig({('tools', 'ffmpeg_dir'): str(custom)})

    path, source, _ = resolve_tool_info('ffmpeg', config)
    assert path == fallback
    assert source == '默认 tools 目录'


def test_invalid_custom_dir_falls_back_and_reports(monkeypatch, tmp_path):
    base = tmp_path / 'base'
    monkeypatch.setattr(tool_paths, 'base_tools_dir', lambda: str(base))
    config = FakeConfig({('tools', 'ffmpeg_dir'): str(tmp_path / 'gone')})

    state = dir_status('ffmpeg', config)
    assert state['fell_back'] is True
    assert state['effective_dir'] == str(base)
    assert effective_tool_dir('ffmpeg', config) == str(base)


def test_ffprobe_uses_ffmpeg_sibling(monkeypatch, tmp_path):
    custom = tmp_path / 'custom'
    monkeypatch.setattr(tool_paths, 'base_tools_dir', lambda: str(tmp_path / 'base'))
    touch(str(custom / binary_filename('ffmpeg')))
    ffprobe = touch(str(custom / binary_filename('ffprobe')))
    config = FakeConfig({('tools', 'ffmpeg_dir'): str(custom)})

    path, source, _ = resolve_tool_info('ffprobe', config)
    assert path == ffprobe
    assert source == '自定义目录'


def test_legacy_single_file_path_is_supported(monkeypatch, tmp_path):
    legacy = touch(str(tmp_path / 'legacy' / binary_filename('ytdlp')))
    monkeypatch.setattr(tool_paths, 'base_tools_dir', lambda: str(tmp_path / 'base'))
    config = FakeConfig({('ytdlp', 'path'): legacy})

    path, source, _ = resolve_tool_info('ytdlp', config)
    assert path == legacy
    assert source == '旧配置路径'


def test_path_fallback_returns_bare_command(monkeypatch, tmp_path):
    monkeypatch.setattr(tool_paths, 'base_tools_dir', lambda: str(tmp_path / 'empty'))
    monkeypatch.setattr(tool_paths.shutil, 'which', lambda *a, **k: None)
    path, source, directory = resolve_tool_info('n_m3u8dl_re', FakeConfig())
    assert path == tool_paths.bare_command('n_m3u8dl_re')
    assert source == '系统 PATH'
    assert directory == ''


def test_build_child_env_includes_configured_and_default_dirs(monkeypatch, tmp_path):
    custom = tmp_path / 'custom'
    base = tmp_path / 'base'
    custom.mkdir()
    base.mkdir()
    monkeypatch.setattr(tool_paths, 'base_tools_dir', lambda: str(base))
    config = FakeConfig({('tools', 'ffmpeg_dir'): str(custom)})

    env = build_child_env(config)
    entries = env['PATH'].split(os.pathsep)
    assert str(custom) in entries
    assert str(base) in entries


def test_set_tools_dir_override():
    set_tools_dir('')
    assert base_tools_dir() == tool_paths.default_tools_dir()
