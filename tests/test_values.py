"""핵심가치·비전·인재상을 먼저 채우고 글에 잇는지, 끝에 피드백을 묻는지. 인물과 회사는 가상이다."""
import asyncio
import json
from urllib.parse import parse_qs, urlsplit

from jiwonjjak import core, server
from mcp import Client
from test_flow import GOOD, call
from test_flow import server as params
from test_folder import CARD

ROW = {'question': 1, 'n': 1, 'text': '월 결산을 9일에서 6일로 줄였습니다.', 'cards': ['E1']}
MINE = [{'kind': '핵심가치', 'text': '약속을 지킨다', 'url': '이용자'}, {'kind': '비전', 'text': '매일의 식탁을 가볍게', 'url': '이용자'}, {'kind': '인재상', 'text': '끝까지 해내는 사람', 'url': '이용자'}]


async def begin(c, company='라온유통'):
    await call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': 3, 'role_years': 3})
    await call(c, 'profile', action='save', cards=[CARD])
    await call(c, 'profile', action='confirm', ids=['E1'], user_reply='맞아요')
    await call(c, 'add_job', company=company, title='회계', posting='결산 담당', questions=[{'prompt': '개선 경험 (300자)'}])


def test_values_come_first(tmp_path):
    async def run():
        async with Client(params(tmp_path)) as c:
            await begin(c)
            text = await call(c, 'check_draft', ok=False, job_id='J1', paragraphs=[ROW])
            assert '핵심가치·비전·인재상' in text and '붙여넣어 주세요' in text and 'values_reply' in text  # 막을 때 갈 길을 같이 준다
            text = await call(c, 'company', job_id='J1', facts=MINE[:1])
            assert '비전·인재상 내용을 제가 찾지 못했어요' in text and '핵심가치·' not in text  # 빠진 것만 묻는다
            # 주소만 있고 원문에서 확인 못 한 것은 채운 것이 아니다. 이용자가 맞다고 주면 채워진다
            text = await call(c, 'company', job_id='J1', facts=[{**MINE[1], 'url': 'https://example.invalid/vision'}, MINE[2]])
            assert '찾지 못했어요' not in text and '맞는지만 묻는다: 비전 "매일의 식탁을 가볍게" https://example.invalid/vision' in text
            assert '비전부터' in await call(c, 'check_draft', ok=False, job_id='J1', paragraphs=[ROW])
            assert '찾지 못했어요' not in await call(c, 'company', job_id='J1', facts=[MINE[1]])
            assert len(json.loads((tmp_path / 'data.json').read_text())['jobs']['J1']['facts']) == 3  # 같은 글이 두 번 들어가지 않는다

            text = await call(c, 'check_draft', job_id='J1', paragraphs=[ROW])
            assert '인재상과 이어지지 않음' in text and '필수 검사 통과' in text  # 막지는 않고 한 번 고치게 한다
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[{**ROW, 'facts': ['F2']}])
            assert '이어지지 않음' not in text
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[{**ROW, 'text': '귀사의 인재상에 맞게 월 결산을 9일에서 6일로 줄였습니다.', 'facts': ['F2']}])
            assert '"인재상"이라는 말을 그대로 씀' in text
    asyncio.run(run())


def test_user_says_none_and_old_drafts(tmp_path):
    async def run():
        async with Client(params(tmp_path)) as c:
            await begin(c)
            await call(c, 'company', job_id='J1', values_reply='찾아봤는데 없음')
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[ROW])
            assert '이어지지 않음' not in text  # 없다고 한 회사에서는 잇기를 요구하지 않는다
            # 이전 버전에서 쓰던 글은 고칠 수 있어야 한다
            path = tmp_path / 'data.json'
            data = json.loads(path.read_text())
            del data['jobs']['J1']['values_reply']
            path.write_text(json.dumps(data, ensure_ascii=False))
            assert '필수 검사 통과' in await call(c, 'check_draft', job_id='J1', paragraphs=[ROW])
            # 이용자가 직접 쓴 글과 경력기술서 칸은 막지 않는다
            await call(c, 'add_job', company='마루상사', title='회계', posting='결산', questions=[{'prompt': '성장 과정 (300자)'}, {'prompt': '경력사항 (300자)', 'kind': '경력기술서'}])
            await call(c, 'check_draft', job_id='J2', paragraphs=[{**ROW, 'question': 2}])
            await call(c, 'check_draft', ok=False, job_id='J2', paragraphs=[ROW])
            await call(c, 'check_draft', job_id='J2', paragraphs=[ROW], written_by_user=True)
    asyncio.run(run())


def test_same_company_is_not_asked_twice(tmp_path, monkeypatch):
    monkeypatch.setenv('JIWONJJAK_HOME', str(tmp_path))
    monkeypatch.setattr(server.firm, 'official', lambda name, code='': ([], [], [], []))
    data = core.load()
    data['jobs'] = {i: {**server.new_job(core.load())[1], 'company': '라온유통', 'title': i} for i in ('J1', 'J2')}
    server.add_facts(data['jobs']['J1'], [dict(quote='', date='', **f) for f in MINE])
    core.save(data)
    assert '찾지 못했어요' not in server.company('J2') and server.missing_values(core.load()['jobs']['J2']) == []


def test_missing_values():
    job = {'company': '라온유통', 'facts': {}}
    assert server.missing_values(job) == list(core.VALUES)
    assert server.missing_values({**job, 'company': server.NO_COMPANY}) == []  # 회사를 모르면 먼저 회사를 묻는다
    assert server.missing_values({**job, 'facts': {'F1': {'kind': '비전', 'checked': '못 엶'}}}) == list(core.VALUES)
    assert server.missing_values({**job, 'facts': {'F1': {'kind': '비전', 'checked': '확인'}}}) == ['핵심가치', '인재상']


def test_feedback(tmp_path):
    async def run():
        async with Client(params(tmp_path)) as c:
            await begin(c)
            await call(c, 'company', job_id='J1', facts=MINE)
            await call(c, 'check_draft', job_id='J1', paragraphs=[{**ROW, 'facts': ['F3']}])
            await call(c, 'check_draft', job_id='J1', reviews=[{'question': 1, 'scores': GOOD}])
            assert '피드백으로 남기실' in await call(c, 'export', job_id='J1')
            await call(c, 'interview_prep', job_id='J1', questions=[{'text': '9일에서 6일의 기준은?', 'cards': ['E1']}])
            assert '피드백으로 남기실' in await call(c, 'export', job_id='J1', what='면접 준비')
            await call(c, 'feedback', ok=False)
            said = '라온유통 쓸 때 저장 위치를 못 찾았어요 & 글이 딱딱해요. 가온식품 얘기도요. 010-1234-5678'
            text = await call(c, 'feedback', text=said)
            assert '아직 남기지 않았다' in text and 'github.com' not in text and '라온유통' not in text and '가온식품' not in text and '1234' not in text
            text = await call(c, 'feedback', text=said, user_reply='응 남겨줘')
            url = text.split('](')[1].split(')\n')[0]
            sent = parse_qs(urlsplit(url).query)
            assert urlsplit(url).path.endswith('/issues/new') and '& 글이 딱딱해요' in sent['body'][0] and '버전 ' in sent['body'][0] and '1234' not in url and '[회사]' in sent['title'][0]
            assert '등록됐다고 말하지 않는다' in text
            assert '피드백으로 남기실' not in await call(c, 'export', job_id='J1', what='면접 준비')  # 한 번만 묻는다
            long = await call(c, 'feedback', text='가' * 500, user_reply='네')
            assert len(long.split('](')[1].split(')\n')[0]) < 8000  # 주소가 길면 GitHub가 거절한다
    asyncio.run(run())


def test_feedback_declined(tmp_path):
    async def run():
        async with Client(params(tmp_path)) as c:
            await begin(c)
            await call(c, 'feedback', declined=True)
            await call(c, 'interview_prep', job_id='J1', questions=[{'text': '9일에서 6일의 기준은?', 'cards': ['E1']}])
            assert '피드백으로 남기실' not in await call(c, 'export', job_id='J1', what='면접 준비')
    asyncio.run(run())
