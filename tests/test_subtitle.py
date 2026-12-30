"""문항 소제목: 달게 하고, 글자수에 세고, 본문 검사는 그대로 하고, 빼 달라면 뺀다."""
import asyncio
import json
from pathlib import Path

from docx import Document
from jiwonjjak import core
from mcp import Client
from test_flow import GOOD, call
from test_flow import server as params
from test_folder import CARD

BODY = '월 결산을 9일에서 6일로 줄였습니다.'
HEAD = '[마감일을 정해 결산 3일을 줄이다]\n'


def test_subtitle(tmp_path):
    async def run():
        async with Client(params(tmp_path)) as c:
            await call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': 3, 'role_years': 3})
            await call(c, 'profile', action='save', cards=[{**CARD, 'result': '9일에서 6일로 3일 단축'}])
            await call(c, 'profile', action='confirm', ids=['E1'], user_reply='맞아요')
            await call(c, 'add_job', company='라온유통', title='회계', posting='결산 담당', questions=[
                {'prompt': '개선 경험 (500자)'}, {'prompt': '한 줄 소개 (100자)'}, {'prompt': '성과 경험 (소제목 없이 500자)'}])
            await call(c, 'company', job_id='J1', values_reply='없음')
            row = lambda n, text: {'question': n, 'n': 1, 'text': text, 'cards': ['E1']}
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[row(1, BODY), row(2, '결산 담당입니다.'), row(3, '전표 마감일을 정했습니다.')])
            assert text.count('소제목이 없음') == 1 and '문항 1: 소제목이 없음' in text  # 짧은 칸과 소제목을 막은 문항은 뺀다
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[row(1, HEAD + BODY)])
            assert '소제목이 없음' not in text and '문항 1 · {}/500'.format(len(HEAD + BODY)) in text and '필수 검사 통과' in text
            # 소제목도 근거 검사를 받고, 소제목의 숫자로 본문 첫 문장 검사를 넘기지 못한다
            assert '근거에 없는 숫자' in await call(c, 'check_draft', job_id='J1', paragraphs=[row(1, '[결산 5일을 줄이다]\n' + BODY)])
            assert '첫 문장에 결과가 없음' in await call(c, 'check_draft', job_id='J1', paragraphs=[row(1, HEAD + '마감일을 정했습니다. 9일에서 6일로 줄였습니다.')])
            # 직접 쓴 글에는 권하지 않는다
            assert '소제목이 없음' not in await call(c, 'check_draft', job_id='J1', paragraphs=[row(1, BODY)], written_by_user=True)

            await call(c, 'check_draft', job_id='J1', paragraphs=[row(1, HEAD + BODY)])
            await call(c, 'check_draft', job_id='J1', reviews=[{'question': n, 'scores': GOOD} for n in (1, 2, 3)])
            rows = Document((await call(c, 'export', job_id='J1')).splitlines()[0].removeprefix('저장함: ')).paragraphs
            at = next(i for i, p in enumerate(rows) if p.text == HEAD.strip())
            assert rows[at].runs[0].bold and rows[at + 1].text == BODY  # 워드에서는 굵게, 본문과 다른 줄

            text = await call(c, 'check_draft', job_id='J1', subtitle='빼기')
            drafts = json.loads((tmp_path / 'data.json').read_text())['jobs']['J1']['drafts']
            assert drafts['1'][0]['text'] == BODY and '소제목이 없음' not in text
            assert '소제목이 없음' not in await call(c, 'check_draft', job_id='J1', paragraphs=[row(1, BODY)])  # 다음부터도 권하지 않는다
            assert '문항 1: 소제목이 없음' in await call(c, 'check_draft', job_id='J1', subtitle='넣기')
    asyncio.run(run())


def test_pattern():
    assert core.SUBTITLE.match(HEAD) and core.SUBTITLE.match('[비 예보 있는 날만 판 묶음 메뉴]')
    for no in ('[회사] 소개를 맡았습니다.', '저는 [마감일]을 정했습니다.', '[확인 필요: 기간]\n본문'):
        assert not core.SUBTITLE.search(no), no
