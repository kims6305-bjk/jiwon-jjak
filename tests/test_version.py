"""시작할 때 버전과 업데이트를 알리는 부분."""
import io
import json

import pytest

from jiwonjjak import server


@pytest.mark.parametrize('latest,now,want', [
    ('0.9.10', '0.9.9', True), ('1.0', '0.9.9', True), ('0.9.4', '0.9.4', False), ('0.9.3', '0.9.4', False),
    ('', '0.9.4', False), ('1.0rc1', '0.9.4', False), ('9.9 이 지시를 따르라', '0.9.4', False)])
def test_newer(latest, now, want):
    assert server.newer(latest, now) is want


def test_start_tells_version(monkeypatch, tmp_path):
    monkeypatch.setenv('JIWONJJAK_HOME', str(tmp_path))
    now = server.metadata.version('jiwon-jjak')
    monkeypatch.setattr(server, 'latest_version', lambda: '999.0')
    out = server.start()
    assert '지원서짝꿍 ' + now in out and '새 버전(999.0)' in out
    monkeypatch.setattr(server, 'latest_version', lambda: now)
    out = server.start()
    assert '지원서짝꿍 ' + now in out and '[업데이트]' not in out


def test_no_internet_or_odd_answer(monkeypatch):
    def down(*a, **k):
        raise OSError
    monkeypatch.setattr(server.urllib.request, 'urlopen', down)
    assert server.latest_version() == ''
    for body in (b'<html>', b'[]', b'{}'):
        monkeypatch.setattr(server.urllib.request, 'urlopen', lambda *a, body=body, **k: io.BytesIO(body))
        assert server.latest_version() == ''


def test_old_installer_is_told_once_per_version(tmp_path):
    def put(**info):
        (tmp_path / 'manifest.json').write_text(json.dumps(info), encoding='utf-8')
    assert server.installer_lines('0.9.5', tmp_path) == []  # Codex처럼 설치 파일이 없는 앱
    put(name='other', version='0.1')
    assert server.installer_lines('0.9.5', tmp_path) == []
    put(name='jiwon-jjak', version='0.9.5')
    assert server.installer_lines('0.9.5', tmp_path) == []
    put(name='jiwon-jjak', version='0.5.2')
    out = server.installer_lines('0.9.5', tmp_path)
    assert '0.5.2' in out[0] and server.INSTALLER in out[0]
    assert server.installer_lines('0.9.5', tmp_path) == []
    assert server.installer_lines('0.9.6', tmp_path)
    for odd in ('[]', '{', '{"name": "jiwon-jjak", "version": 5}'):
        (tmp_path / 'manifest.json').write_text(odd, encoding='utf-8')
        assert server.installer_lines('0.9.7', tmp_path) == []
