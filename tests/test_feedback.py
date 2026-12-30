"""2026-12-25 처음부터 끝까지 써 보며 나온 불편. 회사 관계 예시만 공개된 회사 이름을 쓰고, 나머지는 가상이다."""
import asyncio
import json

import pytest
from mcp import Client
from test_flow import call, server

from jiwonjjak import core, files, jobs

SELF = '회계결산 담당\n경력 5년 이상\n지원서는 본인이 직접 작성해야 하며, 내용이 허위로 판명될 경우 취소될 수 있습니다.'
BAN = '회계결산 담당\n생성형 AI를 활용한 작성은 불이익이 있을 수 있습니다'


# ---------- 작성 조건: 애매하면 고르게, AI 금지면 뼈대만 ----------
@pytest.mark.parametrize('text,kind', [
    (SELF, '본인'), ('입사지원서는 반드시 본인이 작성하여 주시기 바랍니다', '본인'),
    (BAN, '금지'), ('자기소개서 작성 시 ChatGPT 사용 금지', '금지'), (SELF + '\n' + BAN, '금지'),
    ('AI로 작성한 자기소개서는 불합격 처리됩니다', '금지'), ('생성형 AI 사용이 확인되면 합격이 취소됩니다', '금지'), ('GPT 등을 활용한 지원서는 무효 처리', '금지'), ('AI 도구를 활용하지 마십시오', '금지'),
    ('AI 대필 여부를 검사합니다', '본인'), ('타인이 대신 작성한 경우 불합격', '본인'), ('대리 작성 시 합격 취소', '본인'), ('AI 활용은 자유입니다', ''), ('AI 기반 심사로 탈락자를 가립니다', ''), ('AI 역량검사 불참 시 탈락', ''),
    ('AI 사업부 채용(지역 제한 있음)', ''), ('AI 도구 활용 능력 우대, 나이 제한 있음', ''), ('AI 활용 경험자 우대 / 허위 기재 시 합격 취소', ''), ('AI 활용에 제한이 없습니다', ''), ('AI를 써도 불이익은 없습니다', ''), ('AI 마케팅 회사입니다. 재무제표를 직접 작성한 경험', ''), ('', '')])
def test_writing_rule(text, kind):
    assert core.writing_rule(text)[0] == kind


def test_quote_is_a_whole_sentence_and_quarter_is_not_a_minute():
    assert core.writing_rule(SELF)[1].endswith('취소될 수 있습니다')
    assert core.missing_numbers('2026년 1분기 말 24개', '2026년 1분기 24개') == [] and core.missing_numbers('3분기에', '1분기에') == ['3분기']


async def ready(c, posting, question='개선한 경험 (300자)'):
    await call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': 8, 'total_months': 10, 'role_years': 8, 'role_months': 10})
    await call(c, 'profile', action='save', cards=[{'title': '결산 단축', 'org': '가온식품', 'share': '혼자', 'actions': '대사표를 만들었다', 'scene': '양식이 달랐다', 'result': '9일에서 6일로 단축'}])
    await call(c, 'profile', action='confirm', ids=['E1'], user_reply='맞아요')
    await call(c, 'add_job', company='라온유통', title='회계 경력', posting=posting, questions=[{'prompt': question}])


def test_choose_then_reach_interview(tmp_path):
    """한화오션에서 막힌 길: 고르고 → 초안 저장 → 검사 → 채점 → 워드 → 면접까지 이어진다."""
    good = {'문항 답변': 23, '경험 근거': 22, '직무 적합': 17, '회사 연결': 12, '읽기 쉬움': 12}
    row = {'question': 1, 'n': 1, 'text': '대사표를 만들어 결산을 9일에서 6일로 줄였습니다.', 'cards': ['E1']}

    async def run():
        async with Client(server(tmp_path)) as c:
            await ready(c, SELF)
            text = await call(c, 'check_draft', ok=False, job_id='J1', paragraphs=[row])
            low = {**good, '경험 근거': 5}
            assert '초안 받기' in text and '뼈대만 받기' in text and '본인이 직접 작성' in text   # 막을 때 갈 길을 준다
            await call(c, 'answers', ok=False, job_id='J1', choice='초안 받기')                   # 이용자의 답 없이 AI가 고르지 못한다
            await call(c, 'answers', job_id='J1', choice='뼈대만 받기', reply='뼈대만요')
            assert 'written_by_user' in await call(c, 'check_draft', ok=False, job_id='J1', paragraphs=[row])
            await call(c, 'answers', job_id='J1', choice='초안 받기', reply='초안 주세요')          # 마음을 바꿀 수 있다
            await call(c, 'company', job_id='J1', values_reply='없음')
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[row])
            assert '자소서 1/1' in text and '채점' in text
            assert '점수가 낮다' in await call(c, 'check_draft', job_id='J1', reviews=[{'question': 1, 'scores': low}])
            assert 'interview_prep' in (await call(c, 'export', job_id='J1', allow_unfinished=True)).split('돌아온다: ')[1]   # 미완성으로 저장해도 면접으로 이어진다
            text = await call(c, 'check_draft', job_id='J1', reviews=[{'question': 1, 'scores': good}])
            assert 'export' in text
            assert '면접' in await call(c, 'export', job_id='J1')
            assert 'interview_prep' in (await call(c, 'start')).split('[다음]')[1].split('\n')[0]

            await call(c, 'check_draft', job_id='J1', paragraphs=[{**row, 'text': '대사표를 고쳐 결산을 9일에서 6일로 줄였습니다.'}])
            assert '채점' in (await call(c, 'start')).split('[다음]')[1].split('\n')[0]                              # 저장한 뒤 고치면 다시 검사한다
            await call(c, 'add_job', company='나래물산', title='회계', posting=BAN, questions=[{'prompt': '개선한 경험 (300자)'}])
            assert '금지' in await call(c, 'answers', ok=False, job_id='J2', choice='초안 받기', reply='초안 주세요')
            await call(c, 'check_draft', ok=False, job_id='J2', paragraphs=[row])
            await call(c, 'check_draft', job_id='J2', paragraphs=[row], written_by_user=True)
    asyncio.run(run())


def test_every_answer_says_where_we_are(tmp_path):
    async def run():
        async with Client(server(tmp_path)) as c:
            await ready(c, '결산 담당')
            for name, args in (('profile', {'action': 'list'}), ('match_job', {'job_id': 'J1'}), ('answers', {'job_id': 'J1'}), ('experience_cards', {})):
                text = await call(c, name, **args)
                assert '[현재 위치]' in text and '돌아온다' in text, name
                if '\n현재값: ' in text:
                    json.loads(text.split('\n현재값: ')[1])  # 카드가 읽는 값은 깨지지 않는다
            assert '[현재 위치]' not in await call(c, 'profile', action='jot', cards=[{'title': '한마디', 'result': '하루 줄임'}])
            await call(c, 'add_job', company='나래물산', title='재무', posting='재무 담당')
            await call(c, 'answers', job_id='J1')
            await call(c, 'company', job_id='J1', values_reply='없음')
            await call(c, 'check_draft', job_id='J1', paragraphs=[{'question': 1, 'n': 1, 'text': '대사표를 만들었습니다.', 'cards': ['E1']}])
            assert '라온유통' in (await call(c, 'start')).split('[다음]')[1].split('\n')[0]  # 마지막에 다룬 공고로 돌아온다
    asyncio.run(run())


# ---------- 지원동기의 논리 ----------
PHILLY = ['별도결산에서 해 온 자동화를 연결결산까지 넓히고 싶어 한화오션에 지원했습니다.',
          '한화시스템과 함께 인수한 한화필리조선소의 자산은 2024년 말 3,274억 원에서 2026년 6월 말 1조 570억 원으로 늘었습니다. 해외 법인이 커질수록 모아야 할 결산 자료도 많아집니다.']
ASSET = {'text': '한화시스템과 함께 인수한 한화필리조선소 자산이 2024년 말 3,274억 원에서 2026년 6월 말 1조 570억 원으로 늘었다', 'url': 'https://example.com', 'checked': '확인'}


@pytest.mark.parametrize('text,hit', [
    ('우리 회사를 선택한 이유', 1), ('입사하고 싶은 이유를 쓰시오', 1), ('당사에 관심을 갖게 된 계기', 1), ('왜 가온이어야 하는지', 1), ('지원한 직무를 선택한 이유', 1), ('지원하게 된 동기', 1), ('지원 배경', 1),
    ('팀원에게 동기를 부여한 경험', 0), ('동기 부여 경험', 0), ('지원 분야의 전문성을 높인 경험', 0), ('프로젝트에서 그 방법을 선택한 이유', 0), ('입사 후 포부', 0)])
def test_motive_words(text, hit):
    assert bool(core.MOTIVE.search(text)) == bool(hit)


def test_trade_secret_warning():
    def look(posting, text):
        job = {'company': '라온', 'title': '', 'posting': posting, 'facts': {}, 'questions': [{'prompt': '경험', 'limit': None, 'unit': 'chars'}], 'drafts': {'1': [{'text': text, 'cards': ['E1'], 'facts': []}]}}
        return [w for w in core.check({'conditions': None, 'cards': {'E1': {'title': text, 'confirmed': True}}, 'jobs': {}}, job)[1] if '영업비밀' in w[2]]
    warn = '전/현직 직장의 영업비밀 침해사례가 발생하지 않도록 유의'
    assert look(warn, '정기 세무조사에 대응했습니다.') and look(warn, '매출 3,464억 회사의 결산을 맡았습니다.')
    assert not look(warn, '대사표로 결산을 9일에서 6일로 줄였습니다.') and not look('결산 담당', '정기 세무조사에 대응했습니다.')


def relation(paragraphs, stakes=(), *facts):
    job = {'company': '한화오션', 'group': '한화', 'title': '회계결산', 'posting': '회계결산', 'stakes': [list(s) for s in stakes],
           'facts': {'F%d' % n: f for n, f in enumerate(facts, 1)}, 'questions': [{'prompt': '지원 동기', 'limit': None, 'unit': 'chars'}],
           'drafts': {'1': [{'text': t, 'cards': ['E1'], 'facts': ['F%d' % n for n in range(1, len(facts) + 1)]} for t in paragraphs]}, 'reviews': {}, 'rounds': {}}
    data = {'conditions': None, 'cards': {'E1': {'title': '별도결산 자동화', 'confirmed': True}}, 'jobs': {'J1': job}}
    return [e[2] for e in core.check(data, job)[0] if '관계' in e[2]]


def test_group_company_is_not_always_consolidated():
    owned = [('한화오션엔지니어링㈜', 100.0), ('한화오션에코텍(주)', 98.5), ('신안우이해상풍력 주식회사', 26.3)]
    fact = lambda text: {'text': text, 'url': 'https://example.com', 'checked': '확인'}
    bad = relation(PHILLY, owned, ASSET)
    assert len(bad) == 1 and '한화필리조선소' in bad[0]                                               # 한화시스템은 함께 산 상대라 묻지 않는다
    assert relation(PHILLY, (), ASSET)                                                                 # 지분 표가 없어도 잡는다
    assert relation(PHILLY, owned, ASSET, fact('한화오션은 지분 40%를 가진 한화필리조선소를 관계기업으로 분류한다'))   # 확인해 보니 연결이 아니다
    says = PHILLY[:1] + ['한화필리조선소는 지분 40%의 관계기업이라 지분법으로 반영합니다.']
    assert not relation(says, owned, fact('한화오션은 지분 40%를 가진 한화필리조선소를 관계기업으로 분류한다'))       # 사실대로 쓰면 통과
    for name in ('한화오션엔지니어링', '한화오션에코텍'):
        assert not relation([PHILLY[0], name + '의 결산 자료를 같은 양식으로 모으겠습니다.'], owned), name
    assert relation([PHILLY[0], '신안우이해상풍력의 결산도 맡겠습니다.', '한화신안풍력 자회사도 봅니다.'], owned)
    assert not relation(['한화오션에서는 결산 자료를 ERP 원장과 연결해 만들겠습니다.', '한화필리조선소 기사를 보고 지원했습니다.'], owned, ASSET)  # 연결결산 이야기가 아니다
    assert not relation(['한화오션의 연결결산을 한화오션에서 배우겠습니다. 한화그룹의 자회사도 봅니다.'], owned)


def test_motive_needs_reason_first(tmp_path):
    """지원동기는 회사 조사와 네 칸 논리가 있어야 쓴다."""
    row = {'question': 1, 'n': 1, 'text': '대사표를 만든 방식으로 매장 50곳의 결산을 맞추고 싶어 지원했습니다.', 'cards': ['E1'], 'facts': ['F1']}
    why = {'question': 1, 'fact': '매장이 50곳이다', 'work': '매장마다 자료를 모아 결산한다', 'mine': '대사표로 양식을 맞췄다', 'plan': '매장 자료 양식을 맞춘다',
           'attack': '매장 결산은 해 본 적이 없지 않나', 'facts': ['F1'], 'cards': ['E1']}

    async def run():
        async with Client(server(tmp_path)) as c:
            await ready(c, '결산 담당', '지원하게 된 동기를 써 주세요 (300자)')
            assert 'company' in await call(c, 'check_draft', ok=False, job_id='J1', paragraphs=[{**row, 'facts': ['P']}])
            await call(c, 'add_job', job_id='J1', facts=[{'text': '매장은 50곳이다', 'url': '이용자'}])
            await call(c, 'company', job_id='J1', values_reply='없음')
            assert 'logic' in await call(c, 'check_draft', ok=False, job_id='J1', paragraphs=[row])
            assert 'F9' in await call(c, 'check_draft', ok=False, job_id='J1', paragraphs=[row], logic=[{**why, 'facts': ['F9']}])
            await call(c, 'check_draft', ok=False, job_id='J1', paragraphs=[row], logic=[{**why, 'cards': []}])
            await call(c, 'profile', action='save', cards=[{'id': 'E1', 'title': '결산 단축', 'org': '가온식품', 'share': '혼자', 'actions': '대사표를 만들었다', 'result': '9일에서 6일'}])
            assert '확인하지 않은 카드 E1' in await call(c, 'check_draft', job_id='J1', paragraphs=[row], logic=[why])   # 저장은 되고 확인만 남는다
            await call(c, 'profile', action='confirm', ids=['E1'], user_reply='맞아요')
            assert '필수 검사 통과' in await call(c, 'check_draft', job_id='J1', paragraphs=[row], logic=[why])
            assert '필수 검사 통과' in await call(c, 'check_draft', job_id='J1', paragraphs=[row])          # 고칠 때는 다시 내지 않는다
            assert '매장 결산은 해 본 적이' in await call(c, 'interview_prep', job_id='J1')                # 반박할 곳은 면접 질문의 재료가 된다
    asyncio.run(run())


# ---------- 경험 질문과 파일 ----------
def test_questions_use_names_and_share_is_asked_per_card(tmp_path):
    async def run():
        async with Client(server(tmp_path)) as c:
            text = await call(c, 'profile', action='save', cards=[{'title': '결산 자동화', 'actions': '표를 만듦'}, {'title': '세무조사 대응', 'actions': '자료를 냄'}])
            assert '결산 자동화' in text and '한 번에 하나' in text and 'E1:' not in text
            edit = [{'id': 'E1', 'title': '결산 자동화', 'share': '혼자'}, {'id': 'E2', 'title': '세무조사 대응', 'share': '혼자'}]
            assert '몫' in await call(c, 'profile', action='save', cards=edit)
            assert (await call(c, 'profile', action='get')).count('몫: 안 물어봄') == 2          # "혼자했어" 한마디를 모든 카드에 넣지 않는다
            await call(c, 'profile', action='save', cards=[edit[0], {**edit[1], 'share': '같이'}])
            assert '몫: 안 물어봄' not in await call(c, 'profile', action='get')                     # 경험마다 다르게 답한 것은 그대로 저장한다
    asyncio.run(run())


def test_long_file_is_read_to_the_end(tmp_path):
    from docx import Document

    async def run():
        async with Client(server(tmp_path)) as c:
            await call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': 5, 'role_years': 5, 'has_files': True})
            assert '채팅' in await call(c, 'import_documents') and True
            doc = Document()
            for n in range(900):
                doc.add_paragraph('현재 회사에서 한 일 줄 {}'.format(n))
            doc.add_paragraph('나온물류 2020.01~2023.02 회계')
            doc.save(tmp_path / '내 파일' / '긴이력서.docx')
            text = await call(c, 'import_documents', path='긴이력서.docx', user_agreed=True)
            assert '나온물류' not in text and 'offset=12000' in text
            text = await call(c, 'profile', action='save', cards=[{'title': '결산', 'actions': '함'}])
            assert '긴이력서.docx' in text and 'offset=12000' in text                                # 덜 읽고 넘어가지 않는다
            assert '나온물류' in await call(c, 'import_documents', path='긴이력서.docx', user_agreed=True, offset=12000)
            assert '긴이력서.docx' not in await call(c, 'profile', action='list')
    asyncio.run(run())


# ---------- 경력기술서 칸 ----------
def test_career_boxes(tmp_path):
    prompt = '직장경력 재직 회사 및 기간 별 수행한 프로젝트들을 나열하고 성과를 작성해주시기 바랍니다. (회사별 500자 내외)'

    async def run():
        async with Client(server(tmp_path)) as c:
            await call(c, 'profile', action='save', cards=[
                {'title': '재고 실사', 'org': '나온물류', 'period': '2020.01~2023.02', 'share': '혼자', 'actions': '창고 3곳 확인', 'scene': '없음', 'result': '차이 42건 원인 확인'},
                {'title': '결산 단축', 'org': '가온식품', 'period': '2023.03~현재', 'share': '혼자', 'actions': '대사표', 'scene': '없음', 'result': '9일에서 6일'}])
            await call(c, 'profile', action='confirm', ids=['E1', 'E2'], user_reply='맞아요')
            text = await call(c, 'add_job', company='라온유통', title='회계')
            assert '경력기술서' in text and '아직 몰라요' in text
            text = await call(c, 'add_job', job_id='J1', questions=[{'prompt': '개선 경험 (300자)'}, {'prompt': prompt}])
            assert '문항 3: 500자' in text and '문항 4' not in text
            items = json.loads((await call(c, 'answers', job_id='J1')).split('\n현재값: ')[1])['items']
            assert ['가온식품' in items[1]['prompt'], '나온물류' in items[2]['prompt']] == [True, True] and [x['kind'] for x in items] == ['자소서', '경력기술서', '경력기술서']
            text = await call(c, 'check_draft', job_id='J1', paragraphs=[{'question': 2, 'n': 1, 'text': '결산 단축\n- 대사표를 만들어 9일에서 6일로 단축', 'cards': ['E2']}])
            assert '첫 문장에' not in text                                                           # 자소서 말투로 고치라고 하지 않는다
            # 나중에 이전 직장 카드가 생기면 칸이 늘고, 이미 쓴 글은 제자리에 남는다
            await call(c, 'add_job', company='마루상사', title='회계', questions=[{'prompt': prompt}, {'prompt': '개선 경험 (300자)'}])
            await call(c, 'company', job_id='J2', values_reply='없음')
            await call(c, 'check_draft', job_id='J2', paragraphs=[{'question': 3, 'n': 1, 'text': '대사표를 만들었습니다.', 'cards': ['E2']}])
            await call(c, 'profile', action='save', cards=[{'title': '전표 입력', 'org': '다온상회', 'period': '2018.01~2019.12', 'actions': '전표'}, {'title': '총무', 'org': '가온대학교 동아리', 'actions': '회비'}])
            items = json.loads((await call(c, 'answers', job_id='J2')).split('\n현재값: ')[1])['items']
            assert '바뀌었어요' in await call(c, 'answers', ok=False, job_id='J2', question=3, text='옛 카드에서 쓴 글', prompt='개선 경험 (300자)')  # 다른 회사 칸에 저장되지 않는다
            assert [x['prompt'][:6] for x in items] == ['[가온식품]', '[나온물류]', '[다온상회]', '개선 경험 '] and [bool(x['text']) for x in items] == [False, False, False, True]
            text = await call(c, 'add_job', company='다온상사', title='회계', no_questions=True)
            assert 'career_doc' in text and '그대로 복사해서' not in text                             # 문항을 몰라도 멈추지 않는다
            assert 'career_doc' in (await call(c, 'start')).split('[다음]')[1].split('\n')[0]
    asyncio.run(run())


# ---------- 공고 거르기와 총경력 ----------
@pytest.mark.parametrize('text,want', [
    ('경영/재무/회계 관련학과 졸업(예정)자 또는 회계 업무 경력 3년 이하(관련학과 전공필수)', '경력 3년 이하'),
    ('모집 직무분야 관련 2년제 또는 3년제 대학 졸업자로서 해당 직무분야 근무경력 1년 이상인 자', '경력 1년 이상'),
    ('5년 이상의 실무 경험이 있으신 분 (박사 졸업 예정자 지원 가능)', '경력 5년 이상'), ('학사 졸업 후 경력 5년 이상', '경력 5년 이상'),
    ('졸업 후 2년 이내인 분(인턴 경험 우대)', ''), ('대학 졸업 후 3년 이상 지난 경력 단절자', ''), ('4년제 대학교 졸업, 회계 경험자', '')])
def test_years_next_to_graduation(text, want):
    assert jobs.years_in(text) == want


def listing(title, **kw):
    return {'id': 'x', 'company': '가람', 'title': title, 'exp': '경력무관', 'loc': '서울', 'duties': '', 'url': 'u', 'body': '', **kw}


def test_over_limit_job_is_dropped():
    cond = {'kind': '경력', 'role': '회계', 'total_months': 106, 'role_months': 106, 'regions': [], 'sizes': [], 'listed': '상관없음', 'avoid': ''}
    body = '- 경영/재무/회계 관련학과 졸업(예정)자 또는 회계 업무 경력 3년 이하(관련학과 전공필수)'
    assert jobs.judge(listing('별도 회계 담당자', exp='', body=body, body_exp=''), cond, ['회계'], {})[0] == '제외'  # 전에 빈칸으로 저장된 것도
    assert jobs.judge(listing('회계 담당자', exp='경력 5년 이상'), cond, ['회계'], {})[0] == '맞음'


@pytest.mark.parametrize('title,extra,types,verdict', [
    ('회계 담당자(계약직)', '', ['정규직'], '제외'), ('회계 기간제근로자', '', ['정규직'], '제외'), ('회계 파견직', '', ['정규직', '인턴'], '제외'), ('회계 담당자', '정규직', ['정규직'], '맞음'),
    ('회계 담당자', '', ['정규직'], '확인 필요'), ('회계 담당자', '', [], '맞음'), ('회계 담당자(계약직)', '', [], '맞음'), ('회계 담당자(계약직)', '', ['계약직'], '맞음'),
    ('회계 무기계약직', '', ['정규직'], '확인 필요'), ('회계 계약직(정규직 전환 가능)', '', ['정규직'], '확인 필요'), ('회계 정규직/계약직', '', ['정규직'], '확인 필요'),
    ('회계 담당자', '계약직', ['정규직'], '제외'), ('계약관리 회계 담당', '정규직', ['정규직'], '맞음')])
def test_contract_type(title, extra, types, verdict):
    cond = {'kind': '경력', 'role': '회계', 'total_months': 60, 'role_months': 60, 'regions': [], 'sizes': [], 'listed': '상관없음', 'avoid': '', 'types': types}
    assert jobs.judge(listing(title, type=extra), cond, ['회계'], {})[0] == verdict


def test_total_career_from_periods(tmp_path):
    async def run():
        async with Client(server(tmp_path)) as c:
            base = {'kind': '경력', 'role': '회계', 'types': ['정규직']}
            text = await call(c, 'set_conditions', conditions=base, periods=[
                {'start': '2020.01', 'end': '2020.12', 'same_role': True}, {'start': '2020.07', 'end': '2021.06'}, {'start': '2022.01', 'end': '2022.03', 'same_role': True}])
            assert '총 경력 1년 9개월' in text and '직무 경력 1년 3개월' in text and '정규직' in text and '월 단위' in text  # 겹친 달은 한 번, 쉰 달은 빼고
            await call(c, 'set_conditions', ok=False, conditions=base, periods=[{'start': '2021.05', 'end': '2020.01'}])
    asyncio.run(run())


# ---------- 다른 모델의 재점검(2026-12-26)에서 재현한 것 ----------
@pytest.mark.parametrize('text', [
    '코로나와 경기 침체로 2022년 매출이 20% 줄었을 때 거래처 12곳을 다시 만났습니다', '서울 본사로 2021년에 옮겨 연결 결산을 맡았습니다', '부산 이전으로 3개월 동안 통근이 어려워 기차에서 공부했습니다',
    '경기 화성시 공장으로 3개월 파견을 갔습니다', '대전 지점으로 2명이 옮겼습니다', '경기 침체로 12% 줄었습니다', '강원 산불로 2주간 배송이 멈췄을 때', '서울 강남구 매장 3곳 매출 1위'])
def test_experience_is_not_an_address(text):
    assert files.mask(text) == (text, {})


@pytest.mark.parametrize('text,secret', [('주소: 서울특별시 마포구 양화로 188 가상타워 3층', '양화로'), ('경기 화성시 동탄대로 123', '동탄대로'), ('세종 한누리대로 2130', '한누리'), ('서울 성동구 왕십리로 12길 3-4, 201호', '왕십리'),
                                         ('부산 해운대구 우동 1408번지', '1408'), ('제주 첨단로 242', '첨단로')])
def test_address_is_still_hidden(text, secret):
    assert secret not in files.mask(text)[0]


@pytest.mark.parametrize('text,want', [
    ('지원동기를 500자 이상 1000자 이내로', (1000, 'chars')), ('성장과정 (최소 300자, 최대 700자)', (700, 'chars')), ('500~800자', (800, 'chars')), ('0 / 700자', (700, 'chars')), ('최소 500자 이상', (None, 'chars')),
    ('1,000자 이내, 공백 제외', (1000, 'nospace')), ('300자 이상', (None, 'chars')), ('700자 내외', (700, 'chars')), ('최대 1000byte (한글 500자)', (1000, 'bytes'))])
def test_limit_is_the_maximum(text, want):
    assert core.parse_limit(text) == want


@pytest.mark.parametrize('text,kind', [
    ('당사는 AI 서류평가 시스템을 활용하며, 허위 기재 시 불합격 처리됩니다.', ''), ('자기소개서 작성 시 생성형 AI 사용을 금합니다.', '금지'), ('자기소개서를 AI로 작성하면 안 됩니다', '금지'), ('AI로 작성한 자소서는 받지 않습니다', '금지'), ('생성형 AI를 활용하여 작성하셔도 무방하나, 허위 사실 기재 시 불이익이 있을 수 있습니다.', ''),
    ('AI 활용은 금지하지 않으나 사실 확인 책임은 지원자에게 있습니다.', ''), ('담당업무: 사내 AI 활용 가이드 수립 및 사용 제한 정책 운영', ''), ('우대사항: 생성형 AI 활용 경험, AI 서비스 사용 제한 환경에서의 개발 경험', ''),
    ('AI가 쓴 자기소개서는 탈락 처리합니다', '금지'), ('AI 도구의 도움을 받아 작성한 지원서는 평가에서 제외됩니다', '금지'), ('생성형 AI를 활용하여 작성한 경우, 불합격 처리됩니다', '금지'), ('AI 사용을 허용하지 않습니다', '금지'),
    ('AI를 사용하지 않도록 유의해 주세요', '금지'), ('유의사항: 자기소개서 작성 시 AI 사용 금지', '금지'), ('AI 작성 여부를 검증하며 적발 시 불합격 처리합니다', '금지'), ('생성형 AI에 의존하지 않고 본인의 경험을 중심으로 써 주세요', '본인')])
def test_writing_rule_second_look(text, kind):
    assert core.writing_rule(text)[0] == kind


@pytest.mark.parametrize('text,hit', [('동기와 갈등이 있었던 경험', 0), ('동료나 입사 동기와 협력한 경험', 0), ('한 가지 일에 몰입하게 된 동기', 0), ('지원 동기와 입사 후 포부', 1), ('입사 동기 및 포부', 1), ('동기를 써 주세요', 1),
                                      ('이직 사유', 1), ('당사 지원 사유', 1), ('우리 회사여야 하는 이유', 1), ('당사에 지원하신 동기', 1)])
def test_motive_second_look(text, hit):
    assert bool(core.MOTIVE.search(text)) == bool(hit)


def test_relation_false_alarms():
    def look(company, text, group=''):
        return core.relations({'company': company, 'group': group}, text, [])
    assert not look('삼성물산 건설부문', '삼성물산의 해외 법인이 늘어 연결 결산 일정이 빠듯합니다.', '삼성')
    assert not look('HD현대중공업', '현대중공업의 자회사 결산을 돕고 싶습니다.', 'HD현대')
    assert not look('가나테크', '데이터엔지니어링 팀과 자회사 자료를 맞췄습니다.') and not look('가나상사', '포스코인터내셔널과 거래하며 종속회사 결산을 맡았습니다.')
    assert look('한화오션', '연결결산을 맡고 싶습니다. 한화필리조선소의 결산도 봅니다.', '한화') and look('가나상사', '가나물산홀딩스의 자회사 결산도 맡겠습니다.')[0][0] is False


@pytest.mark.parametrize('text,want', [('50년 이상의 업력과 경험을 가진 회사입니다.', ''), ('30년 이상의 역사와 경험', ''), ('- 신입 또는 경력 2년 이하', '신입/경력 2년 이하'), ('회계 경력 30년 이하', '경력 30년 이하')])
def test_years_second_look(text, want):
    assert jobs.years_in(text) == want


def test_other_company_name_is_not_a_plain_word():
    def errors(name, text):
        me = {'company': '라온', 'title': '', 'posting': '', 'facts': {}, 'questions': [{'prompt': '경험', 'limit': None, 'unit': 'chars'}], 'drafts': {'1': [{'text': text, 'cards': ['E1'], 'facts': []}]}}
        return [e for e in core.check({'conditions': None, 'cards': {'E1': {'title': '설명회', 'confirmed': True}}, 'jobs': {'J1': me, 'J2': {**me, 'company': name}}}, me)[0] if '다른 지원' in e[2]]
    assert not errors('기아', '초기 아이디어는 표였습니다.') and not errors('대상', '구매팀을 대상으로 설명회를 열었습니다.')
    assert errors('기아', '기아에서 일하고 싶습니다.') and errors('라온 유통', '라온유통에 가고 싶습니다.')


def test_words_are_not_lost(tmp_path):
    """이용자가 쓴 글과 카드가 저장 과정에서 사라지지 않는다."""
    values = lambda t: json.loads(t.split('\n현재값: ')[1])['items']

    async def run():
        async with Client(server(tmp_path)) as c:
            await ready(c, '결산 담당')
            # 한 칸만 보낸 저장이 나머지를 지우지 않는다. 일부러 비운 칸은 비운다
            await call(c, 'profile', action='save', cards=[{'id': 'E1', 'title': '결산 단축', 'extra': 'ERP'}])
            got = await call(c, 'profile', action='get', ids=['E1'])
            assert '대사표를 만들었다' in got and '9일에서 6일' in got and '몫: 혼자' in got and 'ERP' in got
            await call(c, 'profile', action='save', cards=[{'id': 'E1', 'title': '결산 단축', 'extra': '-'}])
            assert 'ERP' not in await call(c, 'profile', action='get', ids=['E1'])
            await call(c, 'profile', action='confirm', ids=['E1'], user_reply='맞아요')
            # 카드에서 여러 줄로 쓴 글을 한 문단으로 다시 보내도 겹치지 않고, 한 문단만 고치면 나머지는 남는다
            text = '대사표를 만들었습니다.\n\n양식이 달랐습니다.\n9일에서 6일로 줄였습니다.'
            assert values(await call(c, 'answers', job_id='J1', question=1, text=text))[0]['text'] == text      # 띄운 줄도 그대로
            await call(c, 'check_draft', job_id='J1', written_by_user=True, paragraphs=[{'question': 1, 'n': 1, 'text': text, 'cards': ['E1']}])
            assert values(await call(c, 'answers', job_id='J1'))[0]['text'] == text
            await call(c, 'answers', job_id='J1', question=1, text='첫 줄입니다.\n둘째 줄입니다.', seen=text)
            await call(c, 'check_draft', job_id='J1', written_by_user=True, paragraphs=[{'question': 1, 'n': 1, 'text': '첫 줄을 고쳤습니다.', 'cards': ['E1']}])
            assert values(await call(c, 'answers', job_id='J1'))[0]['text'] == '첫 줄을 고쳤습니다.\n둘째 줄입니다.'
            await call(c, 'check_draft', ok=False, job_id='J1', replace_questions=[1])                          # 새 글 없이 지우지 않는다
            # 같은 문항의 글자수 제한은 쓴 뒤에도 바로잡는다
            await call(c, 'add_job', ok=False, job_id='J1', questions=[{'prompt': '다른 문항 (300자)'}])
            assert '문항 1: 600자' in await call(c, 'add_job', job_id='J1', questions=[{'prompt': '개선한 경험 (300자)', 'limit': 600}])
            assert values(await call(c, 'answers', job_id='J1'))[0]['text'].startswith('첫 줄을')
            # 면접: 질문 순서가 바뀐 옛 카드의 답은 막고, 채팅으로는 고칠 수 있다
            one, two = {'text': '결산을 어떻게 줄였나요?', 'cards': ['E1']}, {'text': '왜 지원했나요?', 'cards': []}
            await call(c, 'interview_prep', job_id='J1', questions=[one, two])
            await call(c, 'interview_prep', job_id='J1', questions=[two, one])
            await call(c, 'interview_cards', ok=False, job_id='J1', question=1, answer='대사표로 줄였습니다', prompt=one['text'])
            await call(c, 'interview_cards', job_id='J1', question=2, answer='대사표로 줄였습니다', prompt=one['text'])
            await call(c, 'interview_cards', ok=False, job_id='J1', question=2, answer='옛 카드', prompt=one['text'], seen='')
            assert values(await call(c, 'interview_cards', job_id='J1', question=2, answer='양식을 맞춰 줄였습니다'))[1]['answer'] == '양식을 맞춰 줄였습니다'
    asyncio.run(run())


def test_no_dead_ends(tmp_path):
    next_of = lambda t: t.split('[다음]')[1].split('\n')[0]

    async def run():
        async with Client(server(tmp_path)) as c:
            await ready(c, SELF)
            for posting in (SELF, BAN):  # 문항을 모르는데 작성 조건이 있는 공고
                job_id = (await call(c, 'add_job', company='다온상사', title='회계 ' + posting[-5:], posting=posting, no_questions=True)).split('J')[1][0]
                assert ' · 완성' not in await call(c, 'start')
                if posting is SELF:
                    assert 'answers' in next_of(await call(c, 'start'))
                    await call(c, 'answers', job_id='J' + job_id, choice='초안 받기', reply='초안 주세요')
                    assert 'career_doc' in next_of(await call(c, 'start'))
                    await call(c, 'career_doc', job_id='J' + job_id, sections=[{'org': '가온식품', 'items': [{'title': '결산 단축', 'lines': ['9일에서 6일로 단축'], 'cards': ['E1']}]}])
                else:
                    assert 'career_doc' not in next_of(await call(c, 'start'))
                assert 'interview_prep' in next_of(await call(c, 'start'))
            # 회사 이름을 고치거나 카드를 빼면 빈 칸이 남지 않는다
            await call(c, 'add_job', company='마루상사', title='회계', questions=[{'prompt': '회사별 수행 업무 (회사별 500자)'}, {'prompt': '개선 경험 (300자)'}])
            boxes = lambda t: [(x['prompt'][:9], bool(x['text'])) for x in json.loads(t.split('\n현재값: ')[1])['items']]
            await call(c, 'company', job_id='J4', values_reply='없음')
            await call(c, 'check_draft', job_id='J4', paragraphs=[{'question': 1, 'n': 1, 'text': '대사표로 9일에서 6일로 단축', 'cards': ['E1']}, {'question': 2, 'n': 1, 'text': '대사표를 만들었습니다.', 'cards': ['E1']}])
            await call(c, 'profile', action='save', cards=[{'id': 'E1', 'title': '결산 단축', 'org': '가온식품(주)'}])
            assert boxes(await call(c, 'answers', job_id='J4')) == [('[가온식품] 회사', True), ('개선 경험 (30', True)]
            await call(c, 'profile', action='save', cards=[{'title': '전표', 'org': '나온상회', 'actions': '전표 입력'}])
            assert [b for _, b in boxes(await call(c, 'answers', job_id='J4'))] == [True, False, True]
            await call(c, 'delete', card_ids=['E2'])
            assert [b for _, b in boxes(await call(c, 'answers', job_id='J4'))] == [True, True]
    asyncio.run(run())


def test_file_outside_folder_and_stop_reading(tmp_path):
    from docx import Document

    async def run():
        async with Client(server(tmp_path / '자료')) as c:
            await call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': 5, 'role_years': 5})
            doc = Document()
            for n in range(900):
                doc.add_paragraph('현재 회사에서 한 일 줄 {}'.format(n))
            doc.save(tmp_path / '밖.docx')
            await call(c, 'import_documents', path=str(tmp_path / '밖.docx'), user_agreed=True)
            text = await call(c, 'profile', action='save', cards=[{'title': '결산', 'actions': '함'}])
            assert str(tmp_path / '밖.docx') in text                                                  # 안내대로 부르면 열린다
            await call(c, 'profile', action='confirm', ids=['E1'], user_reply='맞아요. 파일은 그만 읽자')
            assert '안 읽은 파일' not in await call(c, 'start')
    asyncio.run(run())


# ---------- 2차 재점검: 분명할 때만 막고, 애매하면 이용자가 고른다 ----------
@pytest.mark.parametrize('text', [
    '당사는 AI를 활용하여 서류를 검토하며 허위 기재 시 불합격 처리됩니다.', 'AI를 활용한 표절 검사 결과 타 지원서와 유사도가 높을 경우 불합격 처리됩니다.', 'AI 기반 서류 검토를 사용하므로 오탈자가 있으면 감점될 수 있습니다.',
    '담당업무: AI 학습 데이터 활용 제한 사항 검토', '담당업무: 생성형 AI 사용 금지 업종 고객 대상 컨설팅', 'AI가 써 준 듯한 자기소개서는 좋은 평가를 받기 어렵습니다', '지원서에 AI의 흔적이 보이면 면접에서 확인합니다', 'AI 챗봇 사용 중 발생한 결제 취소 문의 처리', 'AI 사용 시 출처를 밝히지 않으면 감점됩니다'])
def test_unsure_rule_never_blocks(text):
    assert core.writing_rule(text)[0] != '금지'


def test_unsure_rule_asks():
    assert core.writing_rule('AI가 써 준 듯한 자기소개서는 좋은 평가를 받기 어렵습니다')[0] == '본인' and core.writing_rule('지원서에 AI의 흔적이 보이면 면접에서 확인합니다')[0] == '본인'
    assert core.writing_rule('자기소개서 작성에 AI를 활용하셔도 됩니다') == ('', '') and core.writing_rule('AI 서비스 기획서 작성') == ('', '')
    assert core.writing_rule('평가방법 : AI를 활용하여 아래 항목에 대하여 자기소개서 평가') == ('', '')


@pytest.mark.parametrize('text', ['경기 침체로 2020~2021년 매출이 줄었을 때 다시 잡았습니다', '부산물 처리로 20톤을 줄였습니다', '매출 확대전략 실행으로 3단계 심사를 통과했습니다', '인천 물류센터로 2톤 트럭을 보냈다', '울산 공장으로 3교대 출근'])
def test_typed_words_are_never_an_address(text):
    assert files.mask(text, typed=True) == (text, {})
    assert files.mask('연락처 010-1234-5678', typed=True)[1] == {'전화번호': 1}


@pytest.mark.parametrize('text,want', [('국문 1000자, 영문 2000자 이내', 1000), ('한글 500자(영문 1,000자) 이내', 500), ('400자 미만은 평가에서 제외됩니다', None), ('(최소 글자수 500자)', None), ('500자 미만으로 작성', 500), ('700자 이내, 400자 미만 시 감점', 700)])
def test_limit_third_look(text, want):
    assert core.parse_limit(text)[0] == want


@pytest.mark.parametrize('text,hit', [('입사 동기가 실수했을 때 어떻게 도왔는지', 0), ('입사 동기 중 가장 친한 사람과 협업한 경험', 0), ('왜 그 방법이어야 했는지 판단 근거를 서술', 0), ('왜 가온이어야 하는지', 1), ('입사 동기를 쓰시오', 1)])
def test_motive_third_look(text, hit):
    assert bool(core.MOTIVE.search(text)) == bool(hit)


def checked(company, text, group='', others=()):
    me = {'company': company, 'group': group, 'title': '', 'posting': '', 'facts': {}, 'questions': [{'prompt': '경험', 'limit': None, 'unit': 'chars'}], 'drafts': {'1': [{'text': text, 'cards': ['E1'], 'facts': []}]}}
    return core.check({'conditions': None, 'cards': {'E1': {'title': '설명회', 'confirmed': True}}, 'jobs': {'J1': me, **{n: {**me, 'company': n} for n in others}}}, me)


@pytest.mark.parametrize('company,group,text', [
    ('두산에너빌리티', '두산', '해상풍력 사업이 커지면서 자회사 결산이 늘어납니다.'), ('현대모비스', '현대자동차', '미래모빌리티 투자가 늘면서 해외 법인 연결 결산이 늘었습니다.'), ('롯데케미칼', '롯데', '롯데월드타워로 본사를 옮긴 뒤 해외 법인 결산을 봅니다.'),
    ('한화오션', '한화', '삼성중공업과 수주를 다투는 가운데 해외 법인을 늘렸습니다.')])
def test_unsure_company_is_only_a_warning(company, group, text):
    assert not [e for e in checked(company, text, group)[0] if '관계' in e[2]]


def test_common_word_company_is_only_a_warning():
    for name, text in (('대상', '신입사원 대상 교육을 맡았습니다.'), ('라인', '생산 라인의 불량을 줄였습니다.'), ('한화', '수출 대금을 한화로 바꿨습니다.'), ('우리은행', '우리 은행 계좌를 정리했습니다.')):
        assert not [e for e in checked('라온', text, others=[name])[0] if '다른 지원' in e[2]], name
    assert [w for w in checked('라온', '라인에서 일하고 싶습니다.', others=['라인'])[1] if '다른 지원' in w[2]]


def test_removing_a_box_keeps_the_others(tmp_path):
    items = lambda t: [(x['prompt'][:6], x['text']) for x in json.loads(t.split('\n현재값: ')[1])['items']]

    async def run():
        async with Client(server(tmp_path)) as c:
            await call(c, 'profile', action='save', cards=[{'title': '결산', 'org': '마바물산', 'period': '2023.01~현재', 'actions': '함'}, {'title': '전표', 'org': '가나상사', 'period': '2020.01~2022.12', 'actions': '함'}])
            await call(c, 'profile', action='confirm', ids=['E1', 'E2'], user_reply='맞아요')
            await call(c, 'add_job', company='라온유통', title='회계', questions=[{'prompt': '수행 업무 (회사별 500자)'}, {'prompt': '성장과정 (500자)'}])
            for n, text in enumerate(('마바 글', '가나 글', '성장 글'), 1):
                await call(c, 'answers', job_id='J1', question=n, text=text)
            await call(c, 'answers', job_id='J1', question=2, text='', seen='가나 글')
            await call(c, 'delete', card_ids=['E2'])
            assert items(await call(c, 'answers', job_id='J1')) == [('[마바물산]', '마바 글'), ('성장과정 (', '성장 글')]
            # 연습으로 쓴 글을 지우면 문항을 다시 저장할 수 있다
            for n, text in enumerate(('마바 글', '성장 글'), 1):
                await call(c, 'answers', job_id='J1', question=n, text=' ', seen=text)
            await call(c, 'add_job', job_id='J1', questions=[{'prompt': '새 문항을 500자 이상 1000자 이내로'}])
            # 옛 자료의 틀린 제한은 같은 문항을 다시 보내면 바로잡힌다
            data = json.loads((tmp_path / 'data.json').read_text(encoding='utf-8'))
            data['jobs']['J1']['questions'][0]['limit'] = 500
            (tmp_path / 'data.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            await call(c, 'answers', job_id='J1', question=1, text='쓴 글')
            assert '문항 1: 1000자' in await call(c, 'add_job', job_id='J1', questions=[{'prompt': '새 문항을 500자 이상 1000자 이내로'}])
            # AI가 모르는 칸을 빈칸으로 채워 보내도 지워지지 않는다. 지울 때는 "-"
            await call(c, 'profile', action='save', cards=[{'id': 'E1', 'title': '결산', 'org': '', 'actions': '', 'share': '같이'}])
            got = await call(c, 'profile', action='get', ids=['E1'])
            assert '마바물산' in got and '함' in got and '몫: 같이' in got
            await call(c, 'profile', action='save', cards=[{'id': 'E1', 'title': '결산', 'actions': '-'}])
            assert '함' not in (await call(c, 'profile', action='get', ids=['E1'])).split('[현재 위치]')[0]
    asyncio.run(run())


# ---------- 3차 재점검 ----------
def test_common_words_do_not_block():
    for text in ('생산 라인의 불량을 줄였습니다.', '수출 대금을 한화로 바꿨습니다.', '현대 사회를 공부했습니다.', '메타 인지를 길렀습니다.'):
        errors, warnings = checked('라온', text)
        assert not [e for e in errors if '이름' in e[2]], text
    assert [e for e in checked('라온', '삼성에서 배웠습니다.')[0] if '이름' in e[2]]


def test_paragraphs_and_added_questions(tmp_path):
    texts = lambda t: [x['text'] for x in json.loads(t.split('\n현재값: ')[1])['items']]

    async def run():
        async with Client(server(tmp_path)) as c:
            await ready(c, '결산 담당')
            p = lambda n, text, q=1: {'question': q, 'n': n, 'text': text, 'cards': ['E1']}
            await call(c, 'company', job_id='J1', values_reply='없음')
            await call(c, 'check_draft', job_id='J1', paragraphs=[p(1, '대사표를 만들었습니다.'), p(2, '양식을 맞췄습니다.'), p(3, '9일에서 6일로')])
            await call(c, 'check_draft', job_id='J1', paragraphs=[p(2, '대사표를 만들었습니다. 9일에서 6일로 줄였습니다. 양식도 맞췄습니다.')])  # 다른 문단과 겹쳐도 말없이 지우지 않는다
            assert texts(await call(c, 'answers', job_id='J1'))[0].count('\n') == 2
            old = {'prompt': '1. 개선한 경험 (300자)'}
            await call(c, 'add_job', ok=False, job_id='J1', questions=[{'prompt': '포부 (500자)'}])
            assert '문항 2: 500자' in await call(c, 'add_job', job_id='J1', questions=[old, {'prompt': '포부 (500자)'}])   # 빠뜨린 문항을 뒤에 더한다
            now = texts(await call(c, 'answers', job_id='J1'))
            assert len(now) == 2 and now[0] and not now[1]
            assert '문항 3' not in await call(c, 'add_job', job_id='J1', questions=[old, {'prompt': '포부 (500자)'}])   # 다시 보내도 늘지 않는다
            await call(c, 'profile', action='save', cards=[{'title': '앱', 'org': '개인 프로젝트', 'actions': '만듦'}, {'title': '입상', 'org': '전국 회계 공모전', 'actions': '발표'}])
            text = await call(c, 'add_job', company='마루', title='회계', questions=[{'prompt': '수행 업무 (회사별 500자)'}])
            assert '문항 1: 500자' in text and '문항 2' not in text
    asyncio.run(run())


# ---------- 2026-12-29 두 번째 이용자의 QA 보고서 ----------
@pytest.mark.parametrize('prompt', ['성과 (1000자 이내)', '성과 0 / 1000', '성과 (최대 1,000)', '성과 1000byte'])
def test_length_limit_is_not_evidence(prompt):
    card = {'title': '응대', 'share': '혼자', 'actions': '손님 응대', 'result': '문의 30 → 20', 'confirmed': True}

    def errors(text):
        job = {'company': '라온', 'title': '', 'posting': '', 'facts': {}, 'questions': [{'prompt': prompt, 'limit': None, 'unit': 'chars'}], 'drafts': {'1': [{'text': text, 'cards': ['E1'], 'facts': []}]}}
        return core.check({'conditions': None, 'cards': {'E1': card}, 'jobs': {'J1': job}}, job)[0]
    for fake in ('고객 1,000명을 모았습니다.', '매출이 1,000배 늘었습니다.', '오류 0%를 이뤘습니다.'):
        assert errors(fake), fake
    assert errors('문의를 30건에서 20건으로 줄였습니다.') == []   # 카드에 단위 없이 적은 진짜 숫자


@pytest.mark.parametrize('text,evidence,ok', [
    ('3년 연속 뽑혔습니다', '경우의 수 2~3가지', False), ('4개 부서를 맡았습니다', '구조해석 L4', False), ('3년 걸렸습니다', '3단계 심사', False), ('2년 했습니다', 'B2B 영업', False),
    ('42개 품목', '42품목', True), ('3단계로 나눴습니다', '3단계', True), ('3 단계', '3단계', True), ('3년 했습니다', '2~3년', True), ('2년 했습니다', '2~3년', True), ('3곳', '3군데', True), ('5%', '5프로', True),
    ('10명', '10여 명', True), ('30건에서', '30에서 20으로', True), ('3개월', '3달', True), ('토익 900점', 'TOEIC900', True), ('9일에서 6일로', '9→6일', True), ('45%', '45정도', False), ('30%', '30 → 20', False), ('30배', '30', False), ('30만원', '30', False), ('30건', '30 → 20', True), ('30%에서 20%로', '30 → 20%', True), ('2024년', '2024 매출', True),
    ('자료를 한곳에 모았습니다', '', True), ('한 건도 놓치지 않았습니다', '', True), ('한 팀이 되어', '', True), ('두 배로 늘렸습니다', '', False), ('두 명을 가르쳤습니다', '', False)])
def test_unknown_units(text, evidence, ok):
    assert (core.missing_numbers(text, evidence) == []) is ok


@pytest.mark.parametrize('text,ok', [('선배 변호사와 함께 검토했습니다', True), ('담당 세무사에게 물었습니다', True), ('변호사님께 여쭸습니다', True), ('변호사로 일했습니다', False), ('세무사 자격을 땄습니다', False), ('세무사와 공인회계사 시험에 합격했습니다', False), ('변호사가 되었습니다', False)])
def test_other_peoples_licence(text, ok):
    assert (core.missing_names(text, '') == []) is ok


@pytest.mark.parametrize('text,want', [('0 / 1000', (1000, 'chars')), ('0/1,500', (1500, 'chars')), ('답변\n35 / 800\n', (800, 'chars')), ('(최대 800)', (800, 'chars')), ('500 이내, 공백 제외', (500, 'nospace')), ('0 / 2000 (Byte)', (2000, 'bytes')),
                                       ('2024/2025 시즌 성과', (None, 'chars')), ('최대 300명을 이끈 경험', (None, 'chars')), ('마감 12/31', (None, 'chars')), ('2026/12/310', (None, 'chars'))])
def test_limit_without_unit(text, want):
    assert core.parse_limit(text) == want


def test_machine_is_not_a_contract():
    assert not jobs.role_hit('기계', '매장 운영(무기계약직)') and not jobs.role_hit('기계', '무기 계약직')
    assert jobs.role_hit('기계', '기계설계 (무기계약직)') and jobs.role_hit('기계', '농기계 정비')


def test_numbers_are_asked_and_one_job_is_deleted(tmp_path):
    async def run():
        async with Client(server(tmp_path)) as c:
            await ready(c, '결산 담당')
            base = {'kind': '경력', 'role': '회계'}
            assert '4년 7개월' in await call(c, 'set_conditions', conditions=base, periods=[{'start': '2021.11.15', 'end': '2026.05.31', 'same_role': True}])
            assert '총 경력' in await call(c, 'set_conditions', conditions=base, periods=[{'start': '2021.11', 'end': '재직 중', 'same_role': True}])
            await call(c, 'set_conditions', ok=False, conditions=base, periods=[{'start': '2021.11', 'end': '퇴사예정 현재 구직중'}])
            text = await call(c, 'profile', action='save', cards=[{'title': '응대 개선', 'actions': '안내문을 만들었다', 'result': '2024년에 문의가 줄었다'}, {'title': '마감 단축', 'actions': '표를 만들었다', 'result': '하루 줄었다'}])
            assert '숫자가 없는 경험: 응대 개선.' in text
            assert '얼마나 달라졌나요' in await call(c, 'profile', action='jot', cards=[{'title': '응대', 'result': '문의가 줄었다'}])
            assert '얼마나 달라졌나요' not in await call(c, 'profile', action='jot', cards=[{'title': '결산', 'result': '하루 줄었다'}])
            await call(c, 'add_job', company='나래물산', title='회계', posting='결산', questions=[{'prompt': '동기 (500자)'}])
            assert '나래물산' in await call(c, 'delete', job_ids=['J2'])
            await call(c, 'delete', ok=False, job_ids=['J2'])
            await call(c, 'company', job_id='J1', values_reply='없음')
            await call(c, 'check_draft', job_id='J1', paragraphs=[{'question': 1, 'n': 1, 'text': '결산을 9일에서 6일로 줄였습니다.', 'cards': ['E1']}])
            saved = lambda: json.loads((tmp_path / 'data.json').read_text(encoding='utf-8'))
            assert '아직 지우지 않았다' in await call(c, 'delete', job_ids=['J1'], card_ids=['E2']) and 'J1' in saved()['jobs'] and 'E2' in saved()['cards']
            await call(c, 'delete', job_ids=['J1'], user_reply='네')
            assert not saved()['jobs'] and 'E1' in saved()['cards']
    asyncio.run(run())


def test_bare_number_asks_for_the_unit():
    card = {'title': '응대', 'share': '혼자', 'actions': '안내문', 'result': '불만 30 → 20', 'confirmed': True}
    job = {'company': '라온', 'title': '', 'posting': '', 'facts': {}, 'questions': [{'prompt': '성과', 'limit': None, 'unit': 'chars'}], 'drafts': {'1': [{'text': '불만을 30%에서 줄였고 40배 빨라졌습니다.', 'cards': ['E1'], 'facts': []}]}}
    bad = [e[2] for e in core.check({'conditions': None, 'cards': {'E1': card}, 'jobs': {'J1': job}}, job)[0]]
    assert any('30%' in x and '단위를 묻고' in x for x in bad) and any('40배' in x and '단위' not in x for x in bad)


def test_one_month_career_still_counts():
    at = lambda *p: core.worked_months([{'period': x} for x in p])
    assert at('2026.11') == 1 and at('2021.11~2026.05', '2026.11') == 56
    assert at('2023.03~') is None and at('2023.03부터') is None


@pytest.mark.parametrize('text,broken', [('2021 11 - 2026 5 / , / 1. L4 2025.10.23 / 010 - 2 3', True), ('\ufffd\ufffd\ufffd 결산 \ufffd\ufffd', True), ('ÀÌ·Â¼­ È¸°è ´ã´ç °á»ê 2024', True),
                                         ('결산 9일 → 6일 (2024.01~2024.12) 1,200건', False), ('Accounting 2021.04 - 2024.05, closed books in 5 days', False), ('Résumé of a café manager', False)])
def test_garbled_pdf(text, broken):
    assert files.garbled(text) is broken


@pytest.mark.parametrize('text,secret', [('홍길동 1998.05.12 남', '1998'), ('김가상 (1998-05-12, 여)', '05-12'), ('이가상 98.05.12생', '98.05'), ('1998년 5월 12일 (만 28세)', '5월'), ('박가상 | 03년생', '03년생'), ('국민 12345678901234', '8901234')])
def test_more_private_values(text, secret):
    assert secret not in files.mask(text)[0]


@pytest.mark.parametrize('text', ['2021.11.15 입사, 2024.05.31 퇴사', '2024.03.02 남부지점 발령', '2024.05.12 여름 행사', '90년생 고객을 위한 행사', '국민 1200명에게', '우리 1234567890원', '2024년 생산량', '2024.05.12 생산 시작'])
def test_work_dates_are_kept(text):
    assert files.mask(text) == (text, {})


def test_typed_birth_year_is_kept():
    assert files.mask('손님은 90년생, 80년생', typed=True) == ('손님은 90년생, 80년생', {})


def test_company_from_title(monkeypatch, tmp_path):
    monkeypatch.setenv('JIWONJJAK_HOME', str(tmp_path))
    monkeypatch.setattr(jobs, 'listed_companies', lambda web=None: {jobs.company_key('가온엘리베이터'): {}})
    assert jobs.title_company('[가온엘리베이터] 2026년 4분기 상시 채용') == '가온엘리베이터' and jobs.title_company('[현대모비스] 회계') == '현대모비스'
    assert not any(jobs.title_company(x) for x in ('[경영지원] 회계', '[신입] 마케팅', '(서울) 영업', '회계 [현대모비스]', ''))


def test_card_warns_before_picking(monkeypatch):
    from jiwonjjak import sources
    row = lambda i, end='': {**sources.row('가온', '회계', 'https://a.example/' + i, end=end), 'id': i, 'group': '', 'seen': '2026-01-01'}
    data = {'sources': {}, 'rows': {i: row(i) for i in 'ABCD'}}

    def posting(web, r):
        if r['id'] == 'D':
            raise sources.SourceError('막힘')
        return {'A': ('본문 ' * 100, []), 'B': ('', ['https://a.example/x.png']), 'C': ('짧음', [])}[r['id']]
    monkeypatch.setattr(sources, 'posting_of', posting)
    monkeypatch.setattr(sources.Web, 'list_only', lambda self, url: False)
    monkeypatch.setattr(core, 'write_json', lambda *a: None)
    jobs.enrich(data, list(data['rows'].values()))
    assert [jobs.brief(r)['paste'] for r in data['rows'].values()] == [False, False, True, True]
    from datetime import date, timedelta
    far, near = [jobs.brief(row('E', (date.today() + timedelta(days=n)).isoformat())) for n in (1464, 20)]
    assert far['days'] is None and far['end'][:2] == '20' and near['days'] == 20 and near['end'][2] == '/'
