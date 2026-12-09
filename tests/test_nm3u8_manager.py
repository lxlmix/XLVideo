import zipfile

import pytest

from xlvideo import nm3u8_manager
from xlvideo.nm3u8_manager import Nm3u8Manager, parse_digest
from xlvideo.tool_paths import binary_filename


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status_code = status
        self.ok = status == 200

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError('HTTP %s' % self.status_code)

    def json(self):
        return self.payload


def test_parse_digest_accepts_github_and_plain_hex():
    value = 'a' * 64
    assert parse_digest('sha256:' + value) == value
    assert parse_digest(value.upper()) == value
    assert parse_digest('sha256:abc') == ''


def test_latest_asset_selects_platform_and_sha(monkeypatch):
    monkeypatch.setattr(nm3u8_manager.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(nm3u8_manager.platform, 'machine', lambda: 'AMD64')
    payload = {
        'tag_name': 'v0.6.0-beta',
        'assets': [
            {'name': 'N_m3u8DL-RE_v0.6.0-beta_linux-x64_20260629.tar.gz',
             'browser_download_url': 'https://example/linux', 'digest': 'sha256:' + 'b' * 64},
            {'name': 'N_m3u8DL-RE_v0.6.0-beta_win-x64_20260629.zip',
             'browser_download_url': 'https://example/win', 'digest': 'sha256:' + 'c' * 64},
            {'name': 'N_m3u8DL-RE_v0.6.0-beta_win-arm64_20260629.zip',
             'browser_download_url': 'https://example/arm', 'digest': 'sha256:' + 'd' * 64},
        ],
    }
    monkeypatch.setattr(nm3u8_manager.requests, 'get', lambda *a, **k: FakeResponse(payload))

    asset = Nm3u8Manager()._fetch_latest_asset()
    assert asset['name'].endswith('win-x64_20260629.zip')
    assert asset['url'] == 'https://example/win'
    assert asset['sha256'] == 'c' * 64
    assert asset['archive'] == 'zip'


def test_latest_asset_without_digest_is_rejected(monkeypatch):
    monkeypatch.setattr(nm3u8_manager.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(nm3u8_manager.platform, 'machine', lambda: 'AMD64')
    payload = {
        'tag_name': 'v0.7.0',
        'assets': [
            {'name': 'N_m3u8DL-RE_v0.7.0_win-x64_20270101.zip',
             'browser_download_url': 'https://example/win'},
        ],
    }
    monkeypatch.setattr(nm3u8_manager.requests, 'get', lambda *a, **k: FakeResponse(payload))

    with pytest.raises(RuntimeError, match='缺少 SHA256'):
        Nm3u8Manager()._fetch_latest_asset()


def test_fixed_asset_has_known_checksum(monkeypatch):
    monkeypatch.setattr(nm3u8_manager.platform, 'system', lambda: 'Windows')
    asset = Nm3u8Manager()._fixed_asset()
    assert asset['tag'] == 'v0.6.0-beta'
    assert len(asset['sha256']) == 64


def test_replace_binary_extracts_zip_member(tmp_path):
    archive_path = tmp_path / 'pkg.zip'
    with zipfile.ZipFile(archive_path, 'w') as archive:
        archive.writestr(binary_filename('n_m3u8dl_re'), b'new-binary')
    final_path = tmp_path / 'tools' / binary_filename('n_m3u8dl_re')
    final_path.parent.mkdir()

    Nm3u8Manager()._replace_binary(
        str(archive_path), str(final_path), {'archive': 'zip'}
    )
    assert final_path.read_bytes() == b'new-binary'
