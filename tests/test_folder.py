"""완성한 파일이 저장되는 곳과 사용법."""
import asyncio
import os
from pathlib import Path

import pytest
from jiwonjjak import core, server
from mcp import Client
from test_flow import call
from test_flow import server as params

CARD = {'title': '월 결산 단축', 'org': '가온식품', 'period': '2023.03~현재', 'role': '결산 담당', 'share': '혼자', 'actions': '마감일을 정했다', 'scene': '전표가 늦었다', 'result': '9일에서 6일로 단축'}


def test_saves_where_claude_code_was_opened(tmp_path):
    """켠 폴더가 다르면 파일도 그 폴더에, 경험은 한곳에."""
    home = tmp_path / '보관'
    places = [tmp_path / '취업 한화', tmp_path / 'b']

    async def run(folder, first):
        p = params(home)
        p.env['CLAUDE_PROJECT_DIR'] = str(folder)
        async with Client(p) as c:
            assert str(folder) in await call(c, 'start')
            text = await call(c, 'start', step='help')
            assert str(folder) in text and str(home) in text and '{' not in text
            if first:
                await call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': 3, 'role_years': 3})
                await call(c, 'profile', action='save', cards=[CARD])
                await call(c, 'profile', action='confirm', ids=['E1'], user_reply='맞아요')
                await call(c, 'add_job', company='라온유통', title='회계', posting='결산 담당', questions=[{'prompt': '개선 경험 (300자)'}])
                await call(c, 'company', job_id='J1', values_reply='없음')
                await call(c, 'check_draft', job_id='J1', paragraphs=[{'question': 1, 'n': 1, 'text': '월 결산을 9일에서 6일로 줄였습니다.', 'cards': ['E1']}])
                await call(c, 'interview_prep', job_id='J1', questions=[{'text': '9일에서 6일의 기준은?', 'cards': ['E1']}])
                await call(c, 'career_doc', sections=[{'org': '가온식품', 'period': '2023.03~현재', 'role': '결산 담당', 'items': [{'title': '월 결산 단축', 'lines': ['월 결산을 9일에서 6일로 단축'], 'cards': ['E1']}]}])
            for args in ({'job_id': 'J1'}, {'what': '경력기술서'}, {'job_id': 'J1', 'what': '면접 준비'}):
                text = await call(c, 'export', allow_unfinished=True, **args)
                path = Path(text.splitlines()[0].removeprefix('저장함: '))
                assert path.exists() and path.parent == folder and '깃으로' not in text
    for i, folder in enumerate(places):
        folder.mkdir()
        asyncio.run(run(folder, i == 0))
        assert len(list(folder.glob('*.docx'))) == 4  # 자소서, 확인표, 경력기술서, 면접 준비
    assert not (home / '완성본').exists() and (home / 'data.json').exists()

    async def wipe():
        async with Client(params(home)) as c:
            assert '다른 폴더에 저장한 파일은 남는다' in await call(c, 'delete', everything=True)
            await call(c, 'delete', everything=True, user_reply='네')
    asyncio.run(wipe())
    assert len(list(places[0].glob('*.docx'))) == 4  # 이용자 폴더는 건드리지 않는다


def test_out_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('JIWONJJAK_HOME', str(tmp_path / 'h'))
    monkeypatch.delenv('CLAUDE_PROJECT_DIR', raising=False)
    assert server.out_dir() == core.home() / '완성본'  # Claude Desktop
    monkeypatch.setenv('CLAUDE_PROJECT_DIR', str(tmp_path / '없는 폴더'))
    assert server.out_dir() == core.home() / '완성본'  # 못 쓰는 곳이면 원래 자리
    monkeypatch.setenv('CLAUDE_PROJECT_DIR', str(tmp_path))
    (tmp_path / 'c').mkdir()
    assert server.out_dir() == tmp_path and server.out_dir(str(tmp_path / 'c')) == tmp_path / 'c'  # 말한 폴더가 먼저
    for bad in ('취업', str(tmp_path / '없는 폴더')):
        with pytest.raises(ValueError):
            server.out_dir(bad)


def test_git_notice(tmp_path):
    assert '커밋' not in server.saved(tmp_path / 'a.docx')
    (tmp_path / '.git').mkdir()
    assert '커밋' in server.saved(tmp_path / 'sub' / 'a.docx')


@pytest.mark.skipif(os.name == 'nt' or not hasattr(os, 'geteuid') or os.geteuid() == 0, reason='권한 시험')
def test_read_only_folder(tmp_path, monkeypatch):
    monkeypatch.setenv('JIWONJJAK_HOME', str(tmp_path / 'h'))
    locked = tmp_path / 'locked'
    locked.mkdir()
    locked.chmod(0o500)
    monkeypatch.setenv('CLAUDE_PROJECT_DIR', str(locked))
    assert server.out_dir() == core.home() / '완성본'
