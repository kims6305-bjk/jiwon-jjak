"""실제 서버를 띄워 조건 입력부터 워드 저장까지. 인물과 회사는 가상이다."""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from docx import Document
from mcp import Client
from mcp.client import advertise
from mcp.client.stdio import StdioServerParameters
from mcp_types import ElicitResult

sys.path.insert(0, str(Path(__file__).parent))
from test_units import PRIVATE  # noqa: E402

GOOD = {'문항 답변': 23, '경험 근거': 22, '직무 적합': 17, '회사 연결': 12, '읽기 쉬움': 12}


def server(home):
    return StdioServerParameters(command=sys.executable, args=['-m', 'jiwonjjak.server'],
                                 env={**os.environ, 'JIWONJJAK_HOME': str(home), 'JIWONJJAK_NO_OPEN': '1'})


async def call(client, name, ok=True, **args):
    result = await client.call_tool(name, args)
    text = ''.join(getattr(c, 'text', '') for c in result.content)
    assert bool(result.is_error) != ok, text
    return text


@pytest.mark.parametrize('mode', ['auto', 'legacy'])
def test_form(tmp_path, mode):
    """입력창을 지원하는 앱: 새 규격과 옛 규격 모두."""
    asked = []

    async def answer(context, params):
        asked.append(params.requested_schema)
        return ElicitResult(action='accept', content={'kind': '경력', 'role': '회계', 'total_years': 5, 'role_years': 3, 'role_months': 2,
                                                      'regions': ['서울', '경기'], 'sizes': ['중견기업'], 'listed': '상장', 'has_files': True})

    async def run():
        async with Client(server(tmp_path), elicitation_callback=answer, mode=mode) as c:
            text = await call(c, 'set_conditions')
            assert '직무 경력 3년 2개월' in text and '서울, 경기' in text
            assert asked and set(asked[0]['required']) == {'kind', 'role'}
            assert '조건: 경력 · 회계' in await call(c, 'start')
    asyncio.run(run())


def test_card(tmp_path):
    """체크 카드를 지원하는 앱(Claude Desktop): 입력창 대신 카드가 뜬다."""
    async def never(context, params):
        raise AssertionError('카드가 되면 입력창을 띄우지 않는다')

    async def run():
        apps = [advertise('io.modelcontextprotocol/ui', {'mimeTypes': ['text/html;profile=mcp-app']})]
        async with Client(server(tmp_path), elicitation_callback=never, extensions=apps) as c:
            tool = next(t for t in (await c.list_tools()).tools if t.name == 'set_conditions')
            uri = tool.meta['ui']['resourceUri']
            page = (await c.read_resource(uri)).contents[0]
            assert page.mime_type == 'text/html;profile=mcp-app' and '희망 직무' in page.text and '/*SCHEMA*/' not in page.text
            text = await call(c, 'set_conditions')
            assert '체크 카드' in text and '현재값' not in text
            await call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': 5, 'total_months': 8, 'role_years': 5})
            now = json.loads((await call(c, 'set_conditions')).split('현재값: ')[1])
            assert (now['total_years'], now['total_months'], now['role_years'], now['role_months']) == (5, 8, 5, 0)
    asyncio.run(run())


def test_form_closed(tmp_path):
    async def answer(context, params):
        return ElicitResult(action='decline')

    async def run():
        async with Client(server(tmp_path), elicitation_callback=answer) as c:
            assert '저장되지 않았다' in await call(c, 'set_conditions')
            assert '조건: 없음' in await call(c, 'start')
    asyncio.run(run())


def test_questions_first(tmp_path):
    """문항을 먼저 부탁하고, 회사를 몰라도 문항만으로 저장·검사된다."""
    async def run():
        async with Client(server(tmp_path)) as c:
            ask = '그대로 복사해서 붙여넣어'
            await call(c, 'set_conditions', conditions={'kind': '신입', 'role': '마케팅'})
            await call(c, 'profile', action='save', cards=[{'title': '동아리 SNS', 'actions': '계정 운영', 'result': '팔로워 300명에서 1,200명'}])
            await call(c, 'profile', action='confirm', ids=['E1'], user_reply='맞아요')
            await call(c, 'add_job', ok=False)
            text = await call(c, 'add_job', questions=[{'prompt': '성과를 낸 경험을 쓰시오.\n0 / 700자'}])
            assert '회사 미정' in text and '문항 1: 700자' in text and '회사명과 공고를 이용자에게 묻고' in text
            await call(c, 'company', ok=False, job_id='J1')
            row = {'question': 1, 'n': 1, 'text': '팔로워를 300명에서 1,200명으로 늘렸습니다.', 'cards': ['E1']}
            assert '/700' in await call(c, 'check_draft', job_id='J1', paragraphs=[row])
            text = await call(c, 'add_job', job_id='J1', company='가온식품', title='마케팅 신입')
            assert '가온식품 · 마케팅 신입' in text and '회사 미정' not in text and '문항 1: 700자' in text
            assert ask in await call(c, 'add_job', company='나온식품', title='홍보 신입')
            assert ask in await call(c, 'start')
    asyncio.run(run())


def test_whole_flow(tmp_path):
    async def run():
        async with Client(server(tmp_path)) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert names == {'start', 'set_conditions', 'import_documents', 'profile', 'search_jobs', 'add_job', 'company', 'check_draft', 'answers', 'export', 'delete'}
            hints = {t.name: t.annotations for t in (await c.list_tools()).tools}
            assert [n for n, h in hints.items() if h.destructive_hint] == ['delete']  # 나머지는 항상 허용해도 지워지지 않는다
            assert '항상 허용' in await call(c, 'start')
            assert '입력창을 지원하지 않는다' in await call(c, 'set_conditions')
            await call(c, 'set_conditions', ok=False, conditions={'kind': '경력', 'role': '회계', 'total_years': 2, 'role_years': 3})
            await call(c, 'set_conditions', conditions={'kind': '신입', 'role': '마케팅', 'has_files': True})

            folder = tmp_path / '내 파일'
            doc = Document()
            for line in ('동아리 SNS 운영 2025.03~2025.12', '팔로워 300명에서 1,200명', *PRIVATE.splitlines()):
                doc.add_paragraph(line)
            doc.save(folder / '이력서.docx')
            assert '이력서.docx' in await call(c, 'import_documents')
            assert '1,200명' not in await call(c, 'import_documents', path='이력서.docx')  # 동의 전에는 내용을 주지 않는다
            text = await call(c, 'import_documents', path='이력서.docx', user_agreed=True)
            assert '1,200명' in text and '1234567' not in text and 'example' not in text
            await call(c, 'import_documents', ok=False, path='../../etc/x.docx', user_agreed=True)

            cards = [{'title': '동아리 SNS 운영', 'period': '2025.03~2025.12', 'actions': '주 2회 게시물 기획, 연락처 010-1234-5678',
                      'result': '팔로워 300명에서 1,200명', 'source': '이력서.docx'}, {'title': '축제 부스 운영', 'actions': '조원 4명의 일을 표로 나눔'}]
            text = await call(c, 'profile', action='save', cards=cards)
            assert '물어볼 것' in text and 'E1: 혼자/같이/보조' in text
            assert '몫: 안 물어봄' in await call(c, 'profile', action='get', ids=['E1'])
            assert '010-1234' not in await call(c, 'profile', action='get', ids=['E1'])
            await call(c, 'profile', ok=False, action='confirm', ids=['E1'])
            await call(c, 'profile', action='save', cards=[{'title': '지울 카드'}])
            await call(c, 'delete', ok=False, card_ids=['E9'])
            assert 'E3' in await call(c, 'delete', card_ids=['E3']) and '지울 카드' not in await call(c, 'profile', action='list')

            text = await call(c, 'add_job', company='다온식품', title='마케팅 신입', posting='SNS 콘텐츠 기획\n신입/경력무관', experience='신입',
                              questions=[{'prompt': '지원동기를 쓰시오 (300자)'}, {'prompt': '협업 경험 (300자)'}],
                              facts=[{'text': '비전은 매일의 식탁을 가볍게', 'url': 'https://example.com'}])
            assert '경력 조건: 맞음' in text and '300자(공백 포함)' in text
            one = {'question': 1, 'n': 1, 'text': '팔로워를 1,200명으로 늘린 기획을 식탁 이야기로 이어 가고 싶어 지원했습니다.', 'cards': ['E1'], 'facts': ['F1']}
            two = {'question': 2, 'n': 1, 'text': '축제 부스에서 조원 4명의 일을 표로 나눴습니다.', 'cards': ['E2']}
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[one, two])
            assert '확인하지 않은 카드 E1' in text
            await call(c, 'profile', action='confirm', ids=['E1', 'E2'], user_reply='둘 다 맞아요')
            await call(c, 'export', ok=False, job_id='J1')
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[{**one, 'text': '팔로워를 1,500명으로 늘렸습니다.'}])
            assert '근거에 없는 숫자 "1,500명"' in text
            await call(c, 'check_draft', ok=False, job_id='J1', reviews=[{'question': 1, 'scores': GOOD}])  # 검사 실패면 채점 불가
            assert '필수 검사 통과' in await call(c, 'check_draft', job_id='J1', paragraphs=[one])
            await call(c, 'check_draft', ok=False, job_id='J1', reviews=[{'question': 1, 'scores': {**GOOD, '문항 답변': 99}}])
            text = await call(c, 'check_draft', job_id='J1', reviews=[{'question': 1, 'scores': GOOD}, {'question': 2, 'scores': GOOD}])
            assert '86점' in text and 'export' in text
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[two])  # 고치면 그 문항만 다시 채점
            assert '문항 1' in text and text.count('채점 전') == 1
            await call(c, 'check_draft', job_id='J1', reviews=[{'question': 2, 'scores': GOOD}])
            path = Path((await call(c, 'export', job_id='J1')).splitlines()[0].removeprefix('저장함: '))
            body = '\n'.join(p.text for p in Document(path).paragraphs)
            assert '1,200명' in body and '확인표' not in body and '미완성' not in body
            note = '\n'.join(p.text for p in Document(path.with_name(path.stem + '_확인표.docx')).paragraphs)
            assert '86점' in note and 'E1 동아리 SNS 운영' in note and '합격 확률이 아닙니다' in note

            text = await call(c, 'add_job', company='라온유통', title='영업', posting='경력 5년 이상\n지원서는 본인이 직접 작성해야 합니다',
                              questions=[{'prompt': '포부 (500자)'}])
            assert '경력 조건: 제외' in text and '첨삭 모드' in text
            mine = {'question': 1, 'n': 1, 'text': '부스 일을 표로 나눈 방식으로 일하겠습니다.', 'cards': ['E2']}
            await call(c, 'check_draft', ok=False, job_id='J2', paragraphs=[mine])
            await call(c, 'check_draft', job_id='J2', paragraphs=[mine], written_by_user=True)

            assert '이용자에게 확인' in await call(c, 'delete', everything=True)
            assert '조건: 신입' in await call(c, 'start')
            await call(c, 'delete', everything=True, user_reply='네 전부 지워주세요')
            assert '조건: 없음' in await call(c, 'start') and not path.exists() and (folder / '이력서.docx').exists()
    asyncio.run(run())
