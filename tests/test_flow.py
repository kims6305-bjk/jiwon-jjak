"""실제 서버를 띄워 조건 입력부터 워드 저장까지. 인물과 회사는 가상이다."""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from docx import Document
from jiwonjjak import core, files
from mcp import Client
from mcp.client import advertise
from mcp.client.stdio import StdioServerParameters
from mcp_types import ElicitResult

sys.path.insert(0, str(Path(__file__).parent))
from test_units import PRIVATE  # noqa: E402

GOOD = {'문항 답변': 23, '경험 근거': 22, '직무 적합': 17, '회사 연결': 12, '읽기 쉬움': 12}


def server(home):
    return StdioServerParameters(command=sys.executable, args=['-m', 'jiwonjjak.server'],
                                 env={**os.environ, 'CLAUDE_PROJECT_DIR': '', 'JIWONJJAK_HOME': str(home), 'JIWONJJAK_NO_OPEN': '1'})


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
            assert names == {'start', 'set_conditions', 'import_documents', 'profile', 'experience_cards', 'search_jobs', 'job_cards', 'add_job', 'match_job', 'company', 'check_draft', 'answers', 'career_doc', 'interview_prep', 'interview_cards', 'export', 'delete', 'feedback'}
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
            assert '빠진 것' in text and '동아리 SNS 운영' in text
            assert '몫: 안 물어봄' in await call(c, 'profile', action='get', ids=['E1'])
            assert '010-1234' not in await call(c, 'profile', action='get', ids=['E1'])
            await call(c, 'profile', ok=False, action='confirm', ids=['E1'])
            shown = await call(c, 'experience_cards', ids=['E2'])
            mark = json.loads(shown.split('\n현재값: ')[1])['items'][0]['mark']
            assert '카드를 띄우지 못한다' in shown and '010-1234' not in shown
            await call(c, 'experience_cards', ok=False, ids=['E2'], reply='맞아요', seen='본 적 없음')  # 못 본 내용은 확인되지 않는다
            assert '쓰지 않음' in await call(c, 'experience_cards', ids=['E2'], reply='쓰지 마세요', seen=mark)
            assert '쓰지 않음 1' in await call(c, 'start') and '(쓰지 않음) 축제' in await call(c, 'profile', action='list')
            await call(c, 'profile', action='save', cards=[{'title': '지울 카드'}])
            await call(c, 'delete', ok=False, card_ids=['E9'])
            assert 'E3' in await call(c, 'delete', card_ids=['E3']) and '지울 카드' not in await call(c, 'profile', action='list')

            text = await call(c, 'add_job', company='다온식품', title='마케팅 신입', posting='SNS 콘텐츠 기획\n신입/경력무관', experience='신입',
                              questions=[{'prompt': '지원동기를 쓰시오 (300자)'}, {'prompt': '협업 경험 (300자)'}],
                              facts=[{'text': '비전은 매일의 식탁을 가볍게', 'url': 'https://example.com'}])
            assert '경력 조건: 맞음' in text and '300자(공백 포함)' in text
            one = {'question': 1, 'n': 1, 'text': '팔로워를 1,200명으로 늘린 기획을 식탁 이야기로 이어 가고 싶어 지원했습니다.', 'cards': ['E1'], 'facts': ['F1']}
            why = {'question': 1, 'fact': '비전은 매일의 식탁을 가볍게', 'work': '식탁 이야기를 콘텐츠로 만든다', 'mine': '팔로워를 늘린 기획', 'plan': '식탁 이야기 연재', 'attack': '동아리 규모와 다르지 않나', 'facts': ['F1'], 'cards': ['E2']}
            two = {'question': 2, 'n': 1, 'text': '축제 부스에서 조원 4명의 일을 표로 나눴습니다.', 'cards': ['E2']}
            await call(c, 'company', job_id='J1', values_reply='없음')
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[two])
            assert '확인하지 않은 카드 E2' in text
            await call(c, 'profile', action='confirm', ids=['E1', 'E2'], user_reply='둘 다 맞아요')
            await call(c, 'export', ok=False, job_id='J1')
            text = await call(c, 'check_draft', job_id='J1', logic=[why], paragraphs=[{**one, 'text': '팔로워를 1,500명으로 늘렸습니다.'}])
            assert '근거에 없는 숫자 "1,500명"' in text
            await call(c, 'check_draft', ok=False, job_id='J1', reviews=[{'question': 1, 'scores': GOOD}])  # 검사 실패면 채점 불가
            assert '필수 검사 통과' in await call(c, 'check_draft', job_id='J1', paragraphs=[one])
            await call(c, 'check_draft', ok=False, job_id='J1', reviews=[{'question': 1, 'scores': {**GOOD, '문항 답변': 99}}])
            text = await call(c, 'check_draft', job_id='J1', reviews=[{'question': 1, 'scores': GOOD}, {'question': 2, 'scores': GOOD}])
            assert '86점' in text and 'export' in text
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[two])  # 고치면 그 문항만 다시 채점
            assert '문항 1' in text and text.count('· 채점 전') == 1
            await call(c, 'check_draft', job_id='J1', reviews=[{'question': 2, 'scores': GOOD}])
            path = Path((await call(c, 'export', job_id='J1')).splitlines()[0].removeprefix('저장함: '))
            body = '\n'.join(p.text for p in Document(path).paragraphs)
            assert '1,200명' in body and '확인표' not in body and '미완성' not in body
            note = '\n'.join(p.text for p in Document(path.with_name(path.stem + '_확인표.docx')).paragraphs)
            assert '86점' in note and 'E1 동아리 SNS 운영' in note and '합격 확률이 아닙니다' in note

            text = await call(c, 'add_job', company='라온유통', title='영업', posting='경력 5년 이상\n지원서는 본인이 직접 작성해야 합니다',
                              questions=[{'prompt': '포부 (500자)'}])
            assert '경력 조건: 제외' in text and '[초안 받기] [뼈대만 받기]' in text
            mine = {'question': 1, 'n': 1, 'text': '부스 일을 표로 나눈 방식으로 일하겠습니다.', 'cards': ['E2']}
            await call(c, 'check_draft', ok=False, job_id='J2', paragraphs=[mine])
            await call(c, 'check_draft', job_id='J2', paragraphs=[mine], written_by_user=True)

            assert '이용자에게 확인' in await call(c, 'delete', everything=True)
            assert '조건: 신입' in await call(c, 'start')
            await call(c, 'delete', everything=True, user_reply='네 전부 지워주세요')
            assert '조건: 없음' in await call(c, 'start') and not path.exists() and (folder / '이력서.docx').exists()
    asyncio.run(run())


def test_career_and_interview(tmp_path):
    """경력기술서와 면접 준비. 카드에 없는 내용을 잡고, 이용자가 고친 파일과 답을 지우지 않는다."""
    async def run():
        async with Client(server(tmp_path)) as c:
            await call(c, 'career_doc', ok=False)
            await call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': 5, 'total_months': 8, 'role_years': 5})
            await call(c, 'profile', action='save', cards=[
                {'title': '월 결산 단축', 'org': '가온식품', 'period': '2023.03~현재', 'role': '재무팀 결산 담당', 'share': '같이', 'actions': '팀장과 부서별 마감일을 정했다', 'scene': '전표가 늦었다', 'result': '9일에서 6일로 단축'},
                {'title': '재고 실사', 'org': '나온물류', 'period': '2020.01~2023.02', 'role': '회계 담당', 'share': '혼자', 'actions': '창고 3곳을 확인했다', 'scene': '품목명이 달랐다', 'result': '차이 42건의 원인을 찾음'},
                {'title': '전산세무 1급', 'extra': '전산세무 1급, 더존 iCUBE'}])
            assert '확인된 경험 카드가 없다' in await call(c, 'career_doc', ok=False)
            await call(c, 'profile', action='confirm', ids=['E1', 'E2', 'E3'], user_reply='맞아요')
            text = await call(c, 'career_doc')
            assert '## 가온식품' in text and '# 경력기술서' in text
            old = {'org': '나온물류', 'period': '2020.01~2023.02', 'role': '회계 담당', 'items': [{'title': '재고 실사 차이 정리', 'lines': ['창고 3곳의 차이 42건 원인 확인'], 'cards': ['E2']}]}
            bad = {'org': '가온식품', 'period': '2021.03~현재', 'role': '재무팀 총괄', 'items': [{'title': '월 결산 단축', 'lines': ['월 결산을 9일에서 5일로 단축'], 'cards': ['E1']}]}
            text = await call(c, 'career_doc', sections=[old, bad])
            for want in ('2021.03', '"총괄"', '"5일"', '같이 한 일인데', '안 쓴 카드: E3'):
                assert want in text, (want, text)
            assert '나온물류' not in text.split('[살펴볼 것]')[0]
            assert '검사를 통과하지 못했다' in await call(c, 'export', ok=False, what='경력기술서')
            assert '카드에 없는 회사' in await call(c, 'career_doc', sections=[{**old, 'org': '다온전자'}])
            text = await call(c, 'career_doc', highlights=[{'value': '9일 → 4일', 'label': '월 결산 기간', 'cards': ['E1']}, {'value': '1급', 'label': '전산세무', 'cards': ['E3']}])
            assert '큰 숫자: 카드에 없는 내용 "4일"' in text and '"1급"의 자세한 내용이' in text
            good = {**bad, 'period': '2023.03~현재', 'role': '재무팀 결산 담당', 'items': [{'title': '월 결산 단축', 'lines': ['팀장과 함께 월 결산을 9일에서 6일로 단축'], 'cards': ['E1']}]}
            text = await call(c, 'career_doc', restart=True, sections=[old, good], skills={'lines': ['전산세무 1급', '더존 iCUBE'], 'cards': ['E3']},
                              highlights=[{'value': '9일 → 6일', 'label': '월 결산 기간', 'cards': ['E1']}])
            assert '필수 검사 통과' in text and '안 쓴 카드' not in text, text
            path = Path((await call(c, 'export', what='경력기술서')).splitlines()[0].removeprefix('저장함: '))
            assert 'compatibilityMode' in Document(path).settings.element.xml  # 없으면 진짜 워드에서 머리 띠가 왼쪽으로 밀린다
            body = files.read(path)
            assert body.index('가온식품') < body.index('나온물류') and '총 경력' not in body and '전산세무 1급' in body and '9일 → 6일' in body  # 최근 경력이 먼저
            await call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': core.worked_months([old, good]) // 12, 'total_months': core.worked_months([old, good]) % 12, 'role_years': 5})
            path.write_text('이용자가 고친 파일')
            again = Path((await call(c, 'export', what='경력기술서')).splitlines()[0].removeprefix('저장함: '))
            assert again != path and path.read_text() == '이용자가 고친 파일' and '총 경력' in files.read(again)  # 기간과 맞을 때만 적는다

            await call(c, 'add_job', company='라온유통', title='회계 경력', posting='결산 담당\n지원서는 본인이 직접 작성해야 합니다', questions=[{'prompt': '개선 경험 (300자)'}])
            assert '뼈대만 받기' in await call(c, 'career_doc', ok=False, job_id='J1', sections=[old])
            await call(c, 'check_draft', job_id='J1', written_by_user=True, paragraphs=[{'question': 1, 'n': 1, 'text': '팀장과 함께 월 결산을 9일에서 6일로 줄였습니다.', 'cards': ['E1']}])
            text = await call(c, 'interview_prep', job_id='J1')
            assert '9일에서 6일로 줄였습니다' in text and '# 면접 준비' in text
            await call(c, 'interview_cards', ok=False, job_id='J1')
            q = {'text': '9일에서 6일로 줄었다는 기준은 무엇인가요?', 'why': '숫자를 직접 셌는지 본다', 'points': ['부서별 마감일을 정함'], 'cards': ['E1']}
            text = await call(c, 'interview_prep', ok=False, job_id='J1', questions=[{**q, 'points': ['비용 30% 절감']}, {**q, 'text': '줄어든 3일은 어디서 나왔나요?'}])
            assert '질문 1: 30%' in text and '질문 2: 3일' in text  # 한 번에 모두 알려 준다
            two = {'text': '전표가 늦을 때 왜 그 방법을 골랐나요?', 'cards': ['E1']}
            assert '아직 묻지 않은 것: 9일, 6일' in await call(c, 'interview_prep', job_id='J1', questions=[two])
            await call(c, 'interview_prep', job_id='J1', questions=[q, two])
            now = lambda t: json.loads(t.split('\n현재값: ')[1])['items']
            item = now(await call(c, 'interview_cards', job_id='J1', question=1, answer='제가 혼자 9일에서 4일로 줄였습니다. 연락처는 010-1234-5678입니다.'))[0]
            assert any('"4일"' in x and '9일, 6일' in x for x in item['look']) and any('혼자' in x for x in item['look']) and '1234-5678' not in item['answer'], item
            await call(c, 'interview_cards', ok=False, job_id='J1', question=1, answer='덮어쓰기', prompt=q['text'])
            fine = '팀장님과 함께 부서별 마감일을 정해서 9일에서 6일이 됐습니다.'
            assert now(await call(c, 'interview_cards', job_id='J1', question=1, answer=fine, seen=item['answer']))[0]['look'] == []
            await call(c, 'interview_prep', job_id='J1', questions=[two])
            assert fine in [x['answer'] for x in now(await call(c, 'interview_cards', job_id='J1'))]  # 질문을 바꿔도 쓴 답은 남는다
            path = Path((await call(c, 'export', job_id='J1', what='면접 준비')).splitlines()[0].removeprefix('저장함: '))
            assert '내 답변: ' + fine in '\n'.join(p.text for p in Document(path).paragraphs)
    asyncio.run(run())


def test_match_and_jot(tmp_path):
    async def run():
        async with Client(server(tmp_path)) as c:
            text = await call(c, 'profile', action='jot', cards=[{'title': '결산 하루 단축', 'result': '월 결산을 하루 줄임, 010-1234-5678'}])
            assert '적어 둠(확인 전): E1' in text and text.count('?') == 1 and '직접 한 일' in text  # 질문은 하나만
            got = await call(c, 'profile', action='get', ids=['E1'])
            assert '한마디 메모 20' in got and '010-1234' not in got
            text = await call(c, 'profile', action='jot', cards=[{'id': 'E1', 'title': '결산 하루 단축', 'actions': '대사표를 만듦', 'result': '월 결산을 하루 줄임'}])
            assert '?' not in text  # 답을 받은 뒤에는 더 묻지 않는다

            await call(c, 'profile', action='jot', cards=[{'id': 'E1', 'title': '결산 하루 단축', 'scene': '구매팀이 싫어함'}])
            got = await call(c, 'profile', action='get', ids=['E1'])
            assert '한마디 메모 20' in got and '대사표' in got and '월 결산을 하루' in got  # 빠뜨린 칸이 지워지지 않는다

            await call(c, 'add_job', company='라온정밀', title='회계')
            await call(c, 'match_job', ok=False, job_id='J1')  # 본문이 없다
            await call(c, 'add_job', job_id='J1', posting='담당업무: 월 결산\n자격요건: 연결결산 경험, 전산세무 1급\n우대: 영어 회의')
            assert '연결결산 경험' in await call(c, 'match_job', job_id='J1')
            close, group, cert = ({'text': t, 'state': s, 'kind': k} for t, s, k in (('월 결산', '있음', '업무'), ('연결결산 경험', '모름', '필수'), ('전산세무 1급', '모름', '필수')))
            await call(c, 'match_job', ok=False, job_id='J1', items=[{'text': '토익 900점', 'state': '모름'}])  # 공고에 없는 요건
            await call(c, 'match_job', ok=False, job_id='J1', items=[close])  # 카드 없이 있음
            await call(c, 'match_job', ok=False, job_id='J1', items=[{**group, 'state': '없음'}])  # 묻지 않고 없음
            text = await call(c, 'match_job', job_id='J1', items=[{**close, 'cards': ['E1']}, group, cert])
            assert '업무 · 카드 확인 전: 월 결산 (E1' in text and '하나만' in text and '"연결결산 경험" (남은 질문 2개' in text
            text = await call(c, 'match_job', job_id='J1', items=[{**group, 'state': '없음', 'reply': '해 본 적 없어요'}])
            assert '없음: 연결결산 경험' in text and '"전산세무 1급" (남은 질문 1개' in text
            await call(c, 'profile', action='save', cards=[{'title': '전산세무 1급 취득', 'extra': '전산세무 1급'}])
            text = await call(c, 'match_job', job_id='J1', items=[{**cert, 'state': '있음', 'cards': ['E2']}, group])  # 모름은 받은 답을 지우지 않는다
            assert '없음: 연결결산 경험' in text and 'experience_cards(ids=["E1", "E2"])' in text
            await call(c, 'profile', action='confirm', ids=['E1', 'E2'], user_reply='맞아요')
            assert '필수 · 있음: 전산세무 1급' in await call(c, 'match_job', job_id='J1')
            assert '연결결산 경험(없음)' in await call(c, 'interview_prep', job_id='J1')
            await call(c, 'delete', card_ids=['E2'])
            assert '필수 · 모름: 전산세무 1급' in await call(c, 'match_job', job_id='J1')  # 근거가 사라지면 다시 모름
    asyncio.run(run())


@pytest.mark.parametrize('name,card', [('claude-ai', True), ('codex-mcp-client', False)])
def test_codex_asks_in_text_even_if_it_claims_cards(tmp_path, name, card):
    """Codex 앱은 카드를 띄운다고 알리고도 안 띄울 때가 있다(2026-12-26, 윈도우 이용자가 빈 화면에서 멈췄다). 입력창도 띄우지 않고 글로 묻는다."""
    from mcp_types import Implementation

    async def never(*a):
        raise AssertionError('입력창을 띄웠다')

    async def go():
        async with Client(server(tmp_path), elicitation_callback=never, client_info=Implementation(name=name, version='1'),
                          extensions=[advertise('io.modelcontextprotocol/ui', {'mimeTypes': ['text/html;profile=mcp-app']})]) as c:
            return (await c.call_tool('set_conditions', {})).content[0].text
    out = asyncio.run(go())
    assert ('띄웠다' in out) is card and '희망 직무' in out
    assert not card or '안 보이면' in out  # 카드가 안 뜨는 다른 앱에서도 길을 잃지 않는다
