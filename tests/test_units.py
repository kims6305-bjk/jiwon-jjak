"""core·files 단위 시험. 모든 인물과 회사는 가상이다."""
import zipfile

import pytest

from jiwonjjak import core, files


def cond(kind, years=0, extra=0):
    return {'kind': kind, 'role_months': years * 12 + extra}


@pytest.mark.parametrize('text,kind,years,extra,want', [
    # PRD 3장 비교표
    ('신입', '경력', 3, 0, '제외'), ('신입', '신입', 0, 0, '맞음'),
    ('경력무관', '경력', 3, 0, '맞음'), ('신입/경력', '신입', 0, 0, '맞음'),
    ('경력 2~5년', '경력', 3, 0, '맞음'), ('경력 2~5년', '신입', 0, 0, '제외'),
    ('경력 3년 이상', '경력', 3, 0, '맞음'), ('경력 5년 이상', '경력', 3, 0, '제외'), ('경력5년↑', '신입', 0, 0, '제외'),
    ('경력 1~2년', '경력', 3, 0, '상한 초과'), ('경력 1~2년', '신입', 0, 0, '제외'),
    ('', '경력', 3, 0, '확인 필요'), ('', '신입', 0, 0, '확인 필요'),
    # 경계
    ('경력 3년 이상', '경력', 2, 11, '제외'), ('경력 2~5년', '경력', 5, 11, '맞음'), ('경력 2~5년', '경력', 6, 0, '상한 초과'),
    ('경력 3년 미만', '경력', 3, 0, '상한 초과'), ('경력 3년 미만', '경력', 2, 11, '맞음'),
    ('회계 업무 경력이 7년 이상 12년 이하이신 분', '경력', 9, 5, '맞음'), ('경력 7년 이상 12년 이하', '경력', 6, 11, '제외'),
    ('5년 이상 ~ 12년 이하', '경력', 13, 0, '상한 초과'), ('신입 또는 경력 3년 이하', '신입', 0, 0, '맞음'),
    ('영업 경력 3년 이상, 회계 경력 5년 이상', '경력', 4, 0, '확인 필요'), ('경력 5년 이상', '둘 다', 6, 0, '맞음'),
])
def test_experience(text, kind, years, extra, want):
    assert core.judge(core.parse_experience(text), cond(kind, years, extra))[0] == want


def test_limits():
    assert core.parse_limit('지원동기 (1,000자 이내)') == (1000, 'chars')
    assert core.parse_limit('성장과정 500자, 공백 제외') == (500, 'nospace')
    assert core.parse_limit('포부 1000 byte') == (1000, 'bytes')
    assert core.parse_limit('지원동기를 쓰시오')[0] is None
    assert [core.length('가 a', u) for u in ('chars', 'nospace', 'bytes')] == [3, 2, 4]


def test_self_written():
    assert core.self_written_only('ㆍ입사지원서는 반드시 본인이 작성하여 주시기 바랍니다')
    assert core.self_written_only('지원서는 \u200b본인이 직접 작성해야 하며')
    assert core.self_written_only('생성형 AI를 활용한 작성은 불이익이 있을 수 있습니다')
    assert not core.self_written_only('AI 마케팅 회사입니다. 재무제표를 직접 작성한 경험')


@pytest.mark.parametrize('text,evidence,missing', [
    ('팔로워를 1,200명으로 늘렸습니다', '팔로워 300명 → 1200명', []),
    ('팔로워를 1.2천 명으로', '1,200명', []),
    ('매출 3억 원', '매출 300,000,000원', []),
    ('2025년 3월부터', '2025.03~2025.12', []),
    ('마감을 5일에서 3일로 줄였습니다', '마감 5일 → 3일', []),
    ('마감을 5일에서 2일로 줄였습니다', '마감 5일 → 3일', ['2일']),
    ('30% 줄였습니다', '30명', ['30%']),
    ('4배 늘었습니다', '300명 → 1,200명', ['4배']),
    ('세 명과 함께', '팀원 3명', []),
    ('세 명과 함께', '팀원 4명', ['세 명']),
    ('2023년에', '2025.03', ['2023년']),
])
def test_numbers(text, evidence, missing):
    assert core.missing_numbers(text, evidence) == missing


def test_names():
    assert core.missing_names('가람전자에서 전산세무 2급을 땄습니다', '가람전자, 전산세무 2급') == []
    assert core.missing_names('나래전자에서 전산세무 1급을 땄습니다', '가람전자, 전산세무 2급') == ['나래전자', '전산세무 1급']
    assert core.missing_names('시중은행과 연구소를 다녔습니다', '') == []


def job(drafts, limit=500, posting=''):
    return {'company': '다온식품', 'title': '마케팅', 'posting': posting, 'facts': {'F1': {'text': '비전은 매일의 식탁', 'url': 'u'}},
            'questions': [{'prompt': '지원동기', 'limit': limit, 'unit': 'chars'}, {'prompt': '협업 경험', 'limit': limit, 'unit': 'chars'}],
            'drafts': drafts, 'reviews': {}, 'rounds': {}}


def test_check():
    data = {'cards': {'E1': {'title': 'SNS 운영', 'result': '팔로워 300명에서 1,200명', 'confirmed': True},
                      'E2': {'title': '확인 전', 'confirmed': False}}, 'jobs': {}}
    p = lambda text, cards=(), facts=(): {'text': text, 'cards': list(cards), 'facts': list(facts)}
    j = job({'1': [p('팔로워를 1,200명으로 늘렸습니다.', ['E1'])], '2': [p('조원 의견을 표로 모아 정했습니다.', ['E1'])]})
    data['jobs'] = {'J1': j, 'J2': {**job({}), 'company': '라온유통'}}
    assert core.check(data, j)[0] == []
    bad = {'없는 숫자': p('1,500명으로 늘렸습니다.', ['E1']), '이용자가 확인하지': p('했습니다.', ['E2']), '근거가 없는': p('열심히 했습니다.'),
           '다른 지원 회사': p('라온유통에 가고 싶습니다.', ['E1']), '빈칸': p('[확인 필요: 기간]', ['E1']), '없는 경험': p('했습니다.', ['E9'])}
    for want, para in bad.items():
        j['drafts']['1'] = [para]
        text = ' '.join(e[2] for e in core.check(data, j)[0])
        assert want.replace('없는 숫자', '근거에 없는 숫자') in text, (want, text)
    j['drafts']['1'] = [p('가' * 500, ['E1'])]
    assert core.check(data, j)[0] == []
    j['drafts']['1'] = [p('가' * 501, ['E1'])]
    assert '초과 501/500' in core.check(data, j)[0][0][2]
    same = '조원 의견을 표로 모아 우선순위를 정하고 일정을 다시 나눴습니다.'
    j['drafts'] = {'1': [p(same, ['E1'])], '2': [p(same, ['E1'])]}
    assert any('거의 같은 문장' in e[2] for e in core.check(data, j)[0])


PRIVATE = '''주민번호 900101-1234567 / 9001011234567 / 900101-1******
휴대폰 010-1234-5678, 01012345678, 010 1234 5678, +82 10-1234-5678, 집 02-123-4567
메일 hong.gildong+a@example.co.kr
주소: 서울특별시 마포구 양화로 188 가상타워 3층
계좌 110-123-456789, 국민은행 12345678901234
생년월일: 1990.01.01'''


def test_mask():
    text, counts = files.mask(PRIVATE)
    for leak in ('1234567', '1******', '5678', '4567', 'example', '양화로', '456789', '8901234', '1990'):
        assert leak not in text, (leak, text)
    keep = '2025.03~2025.12 매출 1,200,000원, 팔로워 300명 → 1,200명, 2025-03-01 입사, 서울 근무, 2024-03-01 ~ 2025-02-28'
    assert files.mask(keep) == (keep, {})


LINES = ['홍가상 경력기술서', '가람전자 2024.03~2025.02', '마감 5일에서 3일로 단축', '전산세무 2급']


def make(path):
    kind = path.suffix
    if kind == '.docx':
        from docx import Document
        d = Document()
        d.add_paragraph(LINES[0])
        t = d.add_table(1, 2)
        t.cell(0, 0).text, t.cell(0, 1).text = LINES[1], LINES[2]
        d.add_paragraph(LINES[3])
        d.save(path)
    elif kind == '.xlsx':
        from openpyxl import Workbook
        w = Workbook()
        for line in LINES:
            w.active.append([line])
        w.save(path)
    elif kind == '.pdf':
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen import canvas
        pdfmetrics.registerFont(UnicodeCIDFont('HYSMyeongJo-Medium'))
        c = canvas.Canvas(str(path))
        c.setFont('HYSMyeongJo-Medium', 12)
        for i, line in enumerate(LINES):
            c.drawString(50, 780 - i * 20, line)
        c.save()
    else:
        ns = 'xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'
        para = '<hp:p><hp:run><hp:t>{}</hp:t></hp:run></hp:p>'
        cell = '<hp:tc><hp:subList>' + para + '</hp:subList></hp:tc>'
        body = para.format(LINES[0]) + '<hp:p><hp:run><hp:tbl><hp:tr>' + cell.format(LINES[1]) + cell.format(LINES[2]) + '</hp:tr></hp:tbl></hp:run></hp:p>' + para.format(LINES[3])
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('Contents/section0.xml', '<hs:sec {}>{}</hs:sec>'.format(ns, body))


@pytest.mark.parametrize('kind', ['.docx', '.xlsx', '.pdf', '.hwpx'])
def test_read(tmp_path, kind):
    path = tmp_path / ('가상이력서' + kind)
    make(path)
    text = files.read(path)
    positions = [text.find(line) for line in LINES]
    assert -1 not in positions and positions == sorted(positions), text


def test_read_errors(tmp_path):
    for name in ('a.doc', 'b.txt', 'none.docx'):
        (tmp_path / name).write_text('x') if name != 'none.docx' else None
        with pytest.raises(files.ReadError):
            files.read(tmp_path / name)
    for kind in ('.docx', '.xlsx', '.pdf', '.hwp', '.hwpx'):
        (tmp_path / ('broken' + kind)).write_bytes(b'not a document')
        with pytest.raises(files.ReadError):
            files.read(tmp_path / ('broken' + kind))


FAKE = ['쿠팡에서 인턴으로 일했습니다', '모아상사에서 2년간 근무했습니다', '삼성전자에서 배웠습니다', '전국 공모전에서 대상을 받았습니다', '교내 대회에서 수상했습니다',
        '정보처리기사를 취득했습니다', '토익 점수를 올렸습니다', '서울대에서 공부했습니다', '㈜나래에서 일했습니다', '매출을 25% 올렸습니다', '고객 만 명을 만났습니다',
        '3년 동안 이끌었습니다', '직원 다섯 명을 관리했습니다', '1억 원을 아꼈습니다', '수천 명이 봤습니다']
TRUE = ['회계팀에서 근무하며 배웠습니다', '가람전자에 입사해 결산을 맡았습니다', '제조업 회사에서 근무했습니다', '고객을 대상으로 설문을 했습니다', '라인업을 정리했습니다',
        '입사하면 다온식품에서 근무하고 싶습니다', '현대적인 방식으로 바꿨습니다', '한 번 더 확인했습니다', '첫째, 표를 만들었습니다', '사용자 기대를 확인했습니다', '메타 정보를 정리했습니다']


def test_fake_careers():
    evidence = '가람전자 회계팀 마감 5일 → 3일. 다온식품. 메타'
    find = lambda t: core.missing_numbers(t, evidence) + core.missing_names(t, evidence)
    assert [t for t in FAKE if not find(t)] == []
    assert [(t, find(t)) for t in TRUE if find(t)] == []


def test_career_length_is_evidence():
    data = {'conditions': {'total_months': 68, 'role_months': 68}, 'cards': {}, 'jobs': {}}
    j = job({'1': [{'text': '회계 일을 5년 8개월 했습니다.', 'cards': [], 'facts': ['P']}]}, posting='회계')
    assert [e for e in core.check(data, j)[0] if e[0] == 1] == []
    data['conditions'] = None
    assert [e for e in core.check(data, j)[0] if e[0] == 1]


# ---------- 과장과 버릇 ----------
CARD = {'title': '월 결산 단축', 'org': '가람', 'role': '재고 실사 자료', 'actions': '대사표를 만듦', 'result': '7일에서 5일', 'confirmed': True}
PUFFED = [  # (몫, 문장) 걸려야 한다
    ('같이', '팀장님과 일했지만 대사표는 혼자 완성했습니다.'), ('보조', '결산 개선을 주도했습니다.'), ('보조', '팀장님을 도와 프로젝트를 총괄했습니다.'),
    ('', '이 일을 단독으로 처리했습니다.'), ('', '팀을 이끌어 결산을 줄였습니다.'), ('혼자', '사내 최초로 대사표를 만들었습니다.'), ('혼자', '전 부서를 이끌며 양식을 바꿨습니다.'),
    ('같이', '결산을 7일에서 5일로 줄였습니다.'), ('보조', '결산 업무를 도맡아 처리했습니다.'), ('혼자', '회사에서 유일하게 대사표를 다뤘습니다.'),
    ('보조', '실수 없이 결산을 총괄했습니다.'), ('같이', '팀장님이 바쁘지 않은 날에도 혼자 처리했습니다.')]
HONEST = [  # 걸리면 안 된다
    ('혼자', '대사표를 혼자 만들어 결산을 7일에서 5일로 줄였습니다.'), ('같이', '팀장님과 함께 결산을 7일에서 5일로 줄였습니다.'), ('보조', '대사표 만드는 일을 도왔습니다.'),
    ('같이', '팀장님과 한 일이라 혼자 만든 결과는 아닙니다.'), ('혼자', '입사하면 결산 개선을 주도하고 싶습니다.'), ('혼자', '최고 매출이 나온 날도 대사표로 확인했습니다.'),
    ('', '대사표를 만들어 결산을 7일에서 5일로 줄였습니다.'), ('같이', '동료들과 나눠 맡았고 저는 재고 실사 자료를 준비했습니다.')]


def share_errors(share, text):
    data = {'conditions': None, 'cards': {'E1': {**CARD, 'share': share}}, 'jobs': {}}
    j = job({'1': [{'text': text, 'cards': ['E1'], 'facts': []}]})
    return [e[2] for e in core.check(data, j)[0] if e[0] == 1]


def test_exaggeration():
    assert [x for x in PUFFED if not share_errors(*x)] == []
    assert [(x, share_errors(*x)) for x in HONEST if share_errors(*x)] == []


def test_lead_is_fine_when_card_says_so():
    data = {'conditions': None, 'cards': {'E1': {**CARD, 'share': '같이', 'role': '팀장. 4명 팀을 이끎', 'actions': '개선을 주도함'}}, 'jobs': {}}
    j = job({'1': [{'text': '팀원들과 함께 결산 개선을 주도했습니다.', 'cards': ['E1'], 'facts': []}]})
    assert [e for e in core.check(data, j)[0] if e[0] == 1] == []


def test_habits():
    ai = ('결산 기간을 줄인 경험이 있습니다. 저는 서두르기보다 양식부터 맞춰야 한다고 생각했습니다. 도구를 들이기보다 기준을 세웠습니다. '
          '이 일로 기준이 중요하다는 점을 배웠습니다. 입사 후에는 먼저 업무를 파악하겠습니다. 이후 개선점을 찾겠습니다.')
    human = ('구매팀과 자료 양식을 맞춰 결산을 7일에서 5일로 줄였습니다. 마감 전날마다 구매팀 자료가 양식이 달라 다시 받았습니다. 구매팀 대리님께 양식을 보여 드리고 한 달만 써 보자고 했습니다. '
             '첫 달에는 두 건이 틀려 제가 고쳤습니다. 다음 달부터 결산이 5일로 줄었습니다. 라온정밀에서도 자료 받는 단계부터 보겠습니다.')
    assert len(core.habits(ai, '개선한 경험을 쓰시오')) >= 4
    assert core.habits(human, '개선한 경험을 쓰시오') == []
    assert not any('하겠다는' in x for x in core.habits('국을 팔고 싶습니다. 글을 쓰겠습니다. 저는 국을 좋아합니다. 매일 먹습니다.', '입사 후 하고 싶은 일'))


def test_answer_first():
    late = '사장님과 의견을 맞췄습니다.\n처음에는 반대하셨습니다. 음료끼리 묶자고 했습니다.\n하루 평균 23잔 팔렸습니다.'
    first = '사장님과 의견을 맞춰 묶음 메뉴를 하루 평균 23잔 팔았습니다.\n음료끼리만 묶자고 했습니다. 처음에는 반대하셨습니다.'
    assert len(core.habits(late, '의견을 맞춰 일한 경험을 쓰시오')) == 2
    assert core.habits(first, '의견을 맞춰 일한 경험을 쓰시오') == []
    assert core.habits(late, '지원한 이유를 쓰시오') == []
    assert core.habits('2023년 3월에 양식을 바꿨습니다. 결산이 5일로 줄었습니다.', '개선한 경험') != []  # 날짜는 결과가 아니다
    assert core.habits('양식을 바꿔 부서 자료를 한 번에 받았습니다. 2023년에 한 일입니다.', '개선한 경험') == []  # 숫자 없는 경험


def test_business_days_are_days():
    assert core.missing_numbers('8일에서 5일로', '8영업일에서 5영업일로') == []
    assert core.missing_numbers('8영업일에서 4영업일로', '8일에서 5일로') == ['4영업일']


def test_latest_career_first():
    order = ['2018.01~2020.12', '2024.02 ~ 현재', '2021년~2023년 6월', '']
    assert sorted(order, key=core.latest, reverse=True) == ['2024.02 ~ 현재', '2021년~2023년 6월', '2018.01~2020.12', '']


def test_count_after_year_is_not_a_month():
    card = '감사 지적 2024년 2건에서 2025년 0건'
    assert core.missing_numbers('2건 → 0건', card) == []
    assert core.missing_numbers('2024년 5건을 줄였습니다', card) == ['5건']  # 예전에는 5월로 읽어 놓쳤다
    assert core.missing_numbers('2024년 3월', '2024.03~2025.02') == []


def test_worked_months():
    at = lambda *p: core.worked_months([{'period': x} for x in p])
    assert at('2020.01~2020.12', '2021.01 ~ 2021.06') == 18 and at('2020.01~2020.12', '2020.07~2021.06') == 18  # 겹치면 한 번만
    assert at('2020년~2021년') is None and at('') is None
