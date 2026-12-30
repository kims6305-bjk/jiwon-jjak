"""저장, 경력 비교, 자소서 검사. AI를 부르지 않는다."""
import json
import os
import re
import tempfile
import unicodedata
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path

REGIONS = ['서울', '경기', '인천', '부산', '대구', '광주', '대전', '울산', '세종', '강원', '충북', '충남',
           '전북', '전남', '경북', '경남', '제주', '재택']
SIZES = ['대기업', '중견기업', '중소기업', '공기업·공공기관']
RUBRIC = {'문항 답변': 25, '경험 근거': 25, '직무 적합': 20, '회사 연결': 15, '읽기 쉬움': 15}
PASS_SCORE = 80  # 시작값. 사람 평가와 비교해 조정한다
MAX_ROUNDS = 2


# ---------- 저장 ----------
def home():
    # 문서 폴더는 클라우드로 자동 복사되는 경우가 많아 홈 바로 아래에 둔다
    return Path(os.environ.get('JIWONJJAK_HOME') or Path.home() / '지원서짝꿍')


def inbox():
    path = home() / '내 파일'
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(home(), 0o700)
    return path


def load():
    path = home() / 'data.json'
    data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    for key, empty in (('conditions', None), ('cards', {}), ('jobs', {}), ('files', {}), ('watch', []), ('companies', {}), ('career', {}), ('next', {'E': 1, 'J': 1})):
        data.setdefault(key, empty)
    return data


def save(data):
    write_json(home() / 'data.json', data)


def write_json(path, data):
    inbox()
    fd, tmp = tempfile.mkstemp(dir=home(), suffix='.tmp')  # mkstemp는 본인만 읽는 권한으로 만든다
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def new_id(data, kind):
    number = data['next'][kind]
    data['next'][kind] = number + 1
    return kind + str(number)


# ---------- 경력 비교 ----------
def parse_experience(text):
    """공고의 경력 조건 → {'new','any','min','max'}(개월, max는 이 값 미만) 또는 None(확인 필요)."""
    t = re.sub(r'\s+', '', unicodedata.normalize('NFKC', text or '')).replace('∼', '~').replace('–', '-')
    if not t:
        return None
    if re.search(r'경력무관|연차무관|신입[/·,및]*경력|경력[/·,및]*신입', t) and not re.search(r'\d+년', t):
        return {'new': True, 'any': True, 'min': 0, 'max': None}
    new = '신입' in t
    found = set()
    for m in re.finditer(r'(\d+)년?[~\-](\d+)년|(\d+)년이상(?:~|,|부터)?(\d+)년(이하|미만)|(\d+)년(?:차)?(이상|↑|이하|↓|미만|초과)', t):
        a, b, c, d, dk, e, ek = m.groups()
        if a:
            found.add((int(a) * 12, (int(b) + 1) * 12))
        elif c:
            found.add((int(c) * 12, int(d) * 12 if dk == '미만' else (int(d) + 1) * 12))
        elif ek in ('이상', '↑', '초과'):
            found.add((int(e) * 12, None))
        else:
            found.add((0, int(e) * 12 if ek == '미만' else (int(e) + 1) * 12))
    if len(found) > 1:
        return None  # 모집분야가 여럿이거나 우대 조건이 섞임
    if found:
        low, high = found.pop()
        return {'new': new, 'any': False, 'min': low, 'max': high}
    if new and '경력' not in t:
        return {'new': True, 'any': False, 'min': None, 'max': None}
    if re.fullmatch(r'(정규직|계약직|/|,)*경력(직|사원)?(경력|정규직|계약직|/|,)*', t):  # 경력직인데 연차는 안 적힘
        return {'new': False, 'any': False, 'min': None, 'max': None}
    return None


def judge(exp, cond):
    """맞음 / 상한 초과 / 확인 필요 / 제외 와 이유."""
    if not cond or not exp:
        return '확인 필요', '조건이 입력되지 않음' if not cond else '공고의 경력 조건이 없거나 여러 개임'
    kind, months = cond['kind'], cond.get('role_months', 0)
    if exp['any']:
        return '맞음', '경력무관'
    if exp['new'] and kind != '경력':
        return '맞음', '신입 지원 가능'
    if kind == '신입':
        return '제외', '경력직 공고'
    if exp['min'] is None:
        return ('제외', '신입 공고') if exp['new'] else ('확인 필요', '경력직인데 연차가 안 적힘')
    have = '직무 경력 {}년 {}개월'.format(months // 12, months % 12)
    if months < exp['min']:
        return '제외', '{}, 공고는 {}년 이상'.format(have, exp['min'] // 12)
    if exp['max'] is not None and months >= exp['max']:
        return '상한 초과', have + ', 공고의 상한을 넘음'
    return '맞음', have


# ---------- 공고 읽기 ----------
_AI = r'(?:생성형 ?)?(?:(?<![A-Za-z])AI(?![A-Za-z])|인공지능|챗 ?GPT|ChatGPT|(?<![A-Za-z])GPT)'
# AI를 "쓰는 일"과 "안 된다"가 한 문장에 있어야 금지다. AI 역량검사·AI 사업부·AI 활용 능력 우대는 아니다
_GAP = r'(?:(?!{})(?:[^.,\n]|(?<=[시때면는우]),))'  # 쉼표는 "~한 경우, 불합격"처럼 조건을 이을 때만 넘는다
RULES = (('금지', _AI + _GAP.format('역량|면접|경험|능력|우대|개발|시스템|심사|평가|가이드|정책') + r'{0,20}(?:작성|활용|사용|이용|대필|의존|쓴|도움)' + _GAP.format('경험|경력|능력|역량|우대|가능|무방|자유|가이드|시스템') + r'{0,30}'
          r'(?:(?:금지|제한|불가|불이익|탈락|감점|불합격|무효|취소|제외)(?![^.\n]{0,6}(?:없|않|환경|정책|운영))|금합|금함|금하|안 ?[됩된]|받지 ?않|(?:허용|인정)(?:하지|되지) ?않|않도록|마십시오|마세요|말아|지양|삼가)'),
         ('본인', r'(?:본인이? ?(?:직접 ?)?작성|직접 작성해야|대필|대리 ?작성|(?:타인|제3자|다른 사람)이? ?(?:대신 ?)?작성|' + _AI + r' ?(?:(?:작성|활용|사용|이용) ?(?:여부|탐지|판별)|에 의존하지))'))


# 막는 말이 있어도 회사의 업무나 심사 이야기일 수 있는 것
UNSURE = re.compile(r'검토|검증|검사|표절|유사도|학습|데이터|기반|업종|고객|담당 ?업무|주요 ?업무|컨설팅')
DOC = r'(?:자기 ?소개서|자소서|지원서)'
MENTION = re.compile(r'[^.\n]{0,40}(?:' + _AI + r'[^.\n]{0,30}' + DOC + '|' + DOC + r'[^.\n]{0,30}' + _AI + r')[^.\n]{0,60}', re.I)
ALLOWED = re.compile(r'가능|무방|자유|셔도|해도 (?:됩|괜찮|좋)|않으나|않지만|없습니다|우대|역량 ?검사|평가 ?방법|소개서(?:를)? ?평가')


def unsure(line):
    if re.search(r'적발|여부|확인되', line):
        return False
    clear = re.search(r'금지|금합|금함|금하|허용|인정|않도록|마십시오|마세요|말아|지양|삼가|안 ?[됩된]', line)
    return bool(UNSURE.search(line)) or not clear and not re.search(DOC + r'|작성|서류|전형|합격|답변|응시', line)


def writing_rule(text):
    """작성 조건 (종류, 공고 문장). '금지': AI를 쓰지 말라고 적음. '본인': 본인이 쓰라고만 적어 뜻이 애매함."""
    t = re.sub('[\u200b\ufeff]', '', text or '')
    for kind, pattern in RULES:
        for x in (re.sub(r'[^\S\n]+', ' ', t), re.sub(r'\s+', ' ', t)):  # 문장 하나만 보여주려고 줄을 먼저 지키고, 줄이 끊긴 글은 이어서 다시 본다
            m = re.search(r'[^.·ㆍ\n]{0,30}' + pattern + r'[^.·ㆍ\n]{0,80}', x, re.I)
            if m:
                return '본인' if unsure(m[0]) else kind, m[0].strip()  # 분명할 때만 막고, 아니면 문장을 보여주고 고르게 한다
    m = next((m for m in MENTION.finditer(t) if not ALLOWED.search(m[0])), None)
    return ('본인', m[0].strip()) if m else ('', '')


def mode(job):
    """'초안'(써 줘도 된다) | '뼈대'(이용자가 쓴 글만) | '고르기'(이용자가 아직 안 골랐다)와 공고 문장. 저장하지 않고 볼 때마다 공고에서 다시 본다."""
    kind, line = writing_rule(job['posting'] + '\n' + ' '.join(q['prompt'] for q in job['questions']))
    return {'': '초안', '금지': '뼈대'}.get(kind) or job.get('choice') or '고르기', line


CAREER_BOX = re.compile(r'경력 ?기술서|경력 ?사항|직장 ?경력|(?:회사|직장|경력|프로젝트) ?별(?!로 다른)|주요 ?수행 ?업무|담당(?:했던|한|하신)? ?업무[^.\n]{0,10}(?:기술|기재|작성|나열)')
ESSAY = re.compile(r'배운|느낀|깨달|극복')
PER_ORG = re.compile(r'(?:회사|직장|경력) ?(?:별(?!로 다른)|마다)')
WHY = r'(?:이유|계기|배경|사유)'
MOTIVE = re.compile(r'(?:지원|선택)[^.\n]{0,10}동기(?! ?부여|들)|입사[^.\n]{0,6}동기(?! ?부여|들|와|과|간|에게|가 | ?중|끼리)|(?:^|[\n.)] ?)동기(?=를? ?(?:$|쓰|써|기술|작성|서술|및))|'
                    r'(?:지원|입사|이직)(?:한|하게 된|하는|하신|하려는|하고 싶은|를? ?희망하는)? ?' + WHY + r'|'
                    r'(?:회사|당사|기업|직무|귀사|자사|저희)[^.\n]{0,12}(?:선택|관심|이직|여야|이어야)[^.\n]{0,8}' + WHY + r'|(?<![가-힣])왜 (?!그|이 |해당|방법)[^.\n]{0,20}(?:이어야|여야|지원|입사)')
VALUES = ('핵심가치', '비전', '인재상')
SUBTITLE = re.compile(r'^[ \t]*\[(?!확인 필요)[^\[\]\n]{2,60}\][ \t]*(?:\n|\Z)', re.M)  # 한 줄을 다 쓰는 [소제목]
NO_SUBTITLE = re.compile(r'소제목[^.\n]{0,12}(?:없이|금지|쓰지|달지|넣지|제외|불필요|삼가)')
VALUE_TALK = re.compile(r'인재상|핵심 ?가치|경영 ?이념')
SECRET = re.compile(r'영업 ?비밀|기밀|비밀 ?유지')
INSIDE = re.compile(r'세무 ?조사|통제 ?(?:항목|활동)|거래처|고객사|납품 ?단가|(?:매출|영업이익|수주)[^.\n]{0,8}\d[\d,.]* ?(?:조|억)')


# "0 / 1000", "(최대 800)"처럼 '자'를 뺀 글자수 표기
COUNTER = re.compile(r'(?<![\d/.,])(?!(?:19|20)\d\d\s*/\s*(?:19|20)\d\d)[\d,]{1,6}\s*/\s*(\d{3,5}|\d{1,2},\d{3})(?![\d/.,%가-힣A-Za-z])|최대\s*(\d{3,5}|\d{1,2},\d{3})(?![\d/.,%가-힣A-Za-z])|'
                     r'(?<![\d.,])(\d{3,5}|\d{1,2},\d{3})\s*(?:이내|이하)(?![가-힣])')


def parse_limit(text):
    """글자수의 위쪽 제한. "500자 이상 1000자 이내"는 1000이고, 아래쪽만 적혀 있으면 모른다고 한다."""
    t = re.sub(r'(?<=\d),(?=\d{3})', '', unicodedata.normalize('NFKC', text or ''))
    found = [(int(m[2]), 'bytes' if m[3] != '자' else 'chars') for m in re.finditer(r'(최소\s*)?(\d{2,5})\s*(바이트|bytes?|자)(?!리)(\s*이상|\s*미만\s*(?:은|일|이면|인|시|작성 ?시))?', t, re.I)
             if not m[1] and not m[4] and not re.search(r'(?:영문|영어|최소 ?글자 ?수)[^\d]{0,6}$', t[:m.start()])]
    found = found or [(int(next(g for g in m.groups() if g)), 'bytes' if re.search(r'바이트|byte', t, re.I) else 'chars') for m in COUNTER.finditer(t)]
    if not found:
        return None, 'bytes' if re.search(r'\d\s*(?:바이트|byte)', t, re.I) else 'chars'
    size, unit = next((x for x in found if x[1] == 'bytes'), None) or max(found)
    return size, 'nospace' if unit == 'chars' and re.search(r'공백\s*(?:제외|미포함|불포함)', t) else unit


def length(text, unit):
    if unit == 'nospace':
        return len(re.sub(r'\s', '', text))
    if unit == 'bytes':  # 국내 채용 사이트에서 흔한 한글 2바이트 기준
        return sum(1 if ord(c) < 128 else 2 for c in text)
    return len(text)


# ---------- 사실 대조 ----------
UNIT = (r'영업일|바이트|[Bb]ytes?|BYTE|분기|퍼센트|%p|%|년차|년간|년|개월|주간|주|일|시간|분|명|인|건|회|번|차례|배|억원|만원|천원|원|개사|개국|개|곳|점|위|등|팀|'
        r'종|권|편|장|대|평|kg|km|급|기|학기|학점|자리|가지|군데|달(?!러|성)|프로(?!젝|그|모|세|토|듀)|자(?!녀|회|격)')
SCALE = {'천': 10 ** 3, '만': 10 ** 4, '억': 10 ** 8, '조': 10 ** 12}
SAME = {'영업일': '일', '퍼센트': '%', '년간': '년', '년차': '년', '주간': '주', '인': '명', '번': '회', '차례': '회', '억원': '원',
        '만원': '원', '천원': '원', '개사': '곳', '개': '곳', '가지': '곳', '군데': '곳', '달': '개월', '프로': '%'}
COUNT = {'곳', '명', '건', '회', '종', '권', '편', '장', '대', '팀'}  # 물건이나 사람을 세는 말
NUM = re.compile(r'(?<![\d.,])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(조|억|만|천)?\s*(?:여\s*(?=' + UNIT + r'))?(' + UNIT + r')?')
RANGE = re.compile(r'(?:\s*(?:->|=>|[~\-–→]|에서)\s*\d[\d,.]*)+\s*(' + UNIT + r')')  # "2~3년", "9 → 6일"
WORD = {'한': 1, '두': 2, '세': 3, '네': 4, '다섯': 5, '여섯': 6, '일곱': 7, '여덟': 8, '아홉': 9, '열': 10, '백': 100, '천': 1000, '만': 10000,
        '수십': '수십', '수백': '수백', '수천': '수천', '수만': '수만', '수억': '수억'}
WORDNUM = re.compile(r'(?<![가-힣\d])(?<!\d )(' + '|'.join(sorted(WORD, key=len, reverse=True)) + r')\s*(명|원|배|개월|곳|건|개|권|편|팀)(?![가-힣]*째)')


def loose_unit(before, digits, after):
    """단위를 모르는 숫자. '#': L4 같은 이름, '?': "3단계"처럼 모르는 말이 붙음, '': 숫자만 적음."""
    m = RANGE.match(after)
    if m:  # "2~3년"의 2는 2년이다
        return SAME.get(m[1], m[1])
    if re.search(r'[A-Za-z]$', before) and len(digits) <= 2:
        return '#'
    return '?' if re.match(r'[가-힣A-Za-z]', after) and not re.match(r'(?:이상|이하|미만|정도|이었|이고|였|씩|' + TAIL + r'(?![가-힣A-Za-z]))', after) else ''


def numbers(text):
    """{(값, 단위)}: 1,200명 = 1200명 = 1.2천 명, 2025.03 = 2025년 3월."""
    t = unicodedata.normalize('NFKC', text or '')
    t = re.sub(r'(?m)^\s*\d{1,2}[.)]\s', ' ', t)  # 목록 번호
    out = {}

    def dates(m):
        out[(Decimal(m[1]), '년')] = m[0].strip()
        if m[2]:
            out[(Decimal(m[2]), '월')] = m[0].strip()
        return ' '
    t = re.sub(r'(?<!\d)((?:19|20)\d\d)\s*[.\-/]\s*(1[0-2]|0?[1-9])(?!\d)\s*(?:월|[.\-/]\s*\d{1,2}(?!\d)일?)?', dates, t)
    t = re.sub(r'(?<!\d)((?:19|20)\d\d)\s*년\s*(1[0-2]|0?[1-9])\s*월', dates, t)  # "2024년 2건"의 2는 달이 아니다
    t = re.sub(r'(?<!\d)((?:19|20)\d\d)()(?=\s*(?:년|~|-|부터|상반기|하반기|\)|$))\s*년?', dates, t)
    t = re.sub(r'(?<!\d)()(1[0-2]|0?[1-9])\s*월', lambda m: out.__setitem__((Decimal(m[2]), '월'), m[0].strip()) or ' ', t)
    for m in NUM.finditer(t):
        value, unit = Decimal(m[1].replace(',', '')), m[3] or ''
        value *= SCALE.get(m[2], 1)
        unit = unit or loose_unit(t[:m.start()], m[1], t[m.end(2 if m[2] else 1):])
        value *= {'억원': 10 ** 8, '만원': 10 ** 4, '천원': 10 ** 3}.get(unit, 1)
        out[(value.normalize(), SAME.get(unit, unit))] = m[0].strip()
    for m in WORDNUM.finditer(t):
        value = WORD[m[1]]
        out[(Decimal(value).normalize() if isinstance(value, int) else value, SAME.get(m[2], m[2]))] = m[0].strip()
    return out


ONE = re.compile(r'한\s*(?:명|곳|건|개|권|편|팀)')  # "한곳에", "한 건도", "한 팀이 되어"


def missing_numbers(text, evidence):
    have = numbers(evidence)
    return [shown for (value, unit), shown in numbers(text).items()
            if (value, unit) not in have and not ONE.fullmatch(shown)
            and not ((value, '') in have and (unit in COUNT or unit == '점' or unit == '년' and 1900 <= value < 2100))  # "30" → "30건"은 되고 "30%", "30배"는 안 된다
            and not ((value, '?') in have and unit in COUNT)  # "42품목" → "42개"는 되고 "3단계" → "3년"은 안 된다
            and not (unit in ('', '?', '#') and any(value == v for v, _ in have))]



def unit_hint(shown, evidence):
    """근거에 숫자만 있고 단위가 없을 때. 지우지 말고 단위를 묻게 한다."""
    have = numbers(evidence)
    bare = [v for v, _ in numbers(shown) if (v, '') in have]
    return '(근거에는 단위 없이 {}만 있다. 이용자에게 단위를 묻고 카드에 적는다)'.format(format(bare[0], 'f')) if bare else ''


TAIL = r'(?:으로부터|에게서|이라는|으로|에서|에게|부터|까지|의|을|를|와|과|이|가|은|는|에|로|도|만|께|라는|라고)?'
ORG = re.compile(r'(?:㈜|\(주\)|주식회사)\s*([가-힣A-Za-z0-9]+)|(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9]{2,}?'
                 r'(?:전자|물산|그룹|은행|증권|생명|화재|회계법인|재단|대학교|협회|테크|시스템즈|솔루션즈|홀딩스|네트웍스|연구원|연구소|공사|공단))'
                 + TAIL + r'(?![가-힣])')
CERT = re.compile(r'(?<![가-힣A-Za-z])((?:전산회계|전산세무|재경관리사|공인회계사|세무사|노무사|변호사|회계관리|정보처리기사|정보처리산업기사|'
                  r'컴퓨터활용능력|한국사능력검정|ADsP|ADP|SQLD|SQLP|FAT|TAT|KICPA|AICPA|CPA|CFA|TOEIC|토익|TOEFL|토플|OPIc|오픽|JLPT|HSK)'
                 r'(?:\s*\d급)?)', re.I)
# "선배 변호사와"처럼 다른 사람을 부른 말
OTHER_BEFORE, OTHER_AFTER = re.compile(r'(?:선배|담당|외부|고문|자문|사내|동료|상대)\s*$'), re.compile(r'\s?(?:님|분들?|들)(?:과|이|은|의|께|에게)|(?:에게|한테|께|와|과)(?![가-힣])')
KNOWN = re.compile(r'(?<![가-힣A-Za-z])(삼성|현대차|현대|기아|LG|SK|롯데|한화|포스코|GS|CJ|KT|두산|신세계|이마트|네이버|카카오|쿠팡|배달의민족|배민|토스|당근|라인|'
                   r'넥슨|엔씨소프트|크래프톤|아모레퍼시픽|셀트리온|구글|애플|아마존|마이크로소프트|메타|테슬라|삼일|삼정|안진|한영|딜로이트|맥킨지|'
                   r'서울대|연세대|고려대|카이스트|KAIST|포스텍|성균관대|한양대|서강대|이화여대|중앙대|경희대|하버드|스탠퍼드|MIT)' + TAIL + r'(?![가-힣A-Za-z])')
WORKED = re.compile(r'(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9&]{2,20}?)(?:에서|에)\s*(?:\S+\s+){0,2}?(?:근무|재직|입사해|입사하여|입사한 뒤|인턴)(?!하면|하고 싶)')
PLACE = re.compile(r'(?:팀|부서|본부|회사|직장|매장|현장|지점|공장|카페|식당|병원|학교|동아리|이곳|그곳|여기|업계|분야|기업|기관|스타트업|제조업|서비스업|서울|경기|부산|국내|해외)$')
AWARD = re.compile(r'(?<![가-힣])((?:최우수상|우수상|금상|은상|동상|장려상|대상|표창|공로상|특별상))(?=을|를|\s*(?:수상|받))|(?<![가-힣])(수상)(?=했|하였|한|경력)')
VAGUE = {'그룹', '은행', '재단', '협회', '공사', '공단', '연구소', '연구원', '대학교', '증권', '시중은행', '계열그룹'}


# ---------- 과장과 버릇 ----------
SHARES = ('혼자', '같이', '보조')
SENTENCE = re.compile(r'(?<=[.!?])\s+|\n')
NOT_CLAIM = re.compile(r'아니|아닙|아닌|않|못했|적[은이도]? ?없|기 어렵|기는 어렵|싶|겠습니다|겠다|목표')  # 과장한 말 뒤에서 부정하거나 앞으로의 일이면 과장이 아니다
SOLO = re.compile(r'혼자|홀로|단독으로|독자적으로|도맡|제 힘으로')
LEAD = re.compile(r'총괄|주도|진두지휘|이끌[어었던며고]|이끈|전담|지휘|책임자로|리더로|전면 개편')
FIRST = re.compile(r'(?:업계|사내|회사|국내|전사|팀)?\s?(?:최초|유일|최고)(?=로|의|한|인|하)(?!의 (?:품질|서비스|제품|가치|상품))')
PUFF = re.compile(r'획기적|압도적|비약적|혁신적|완벽(?:하게|한|히)|대폭|눈에 띄게|크게 (?:늘|줄|높|향상|개선)|탁월|전문가|능숙|정통한|누구보다')
TOGETHER = re.compile(r'함께|같이|공동|팀장|팀원|동료|선배|후배|부원|조원|상사|사수|담당자와|도와|도움|보조|도왔')
HABITS = [  # (이름, 식, 한 문항에 이만큼부터 알림, 고치는 법)
    ('교훈으로 정리한 문장', re.compile(r'(?:것|점|사실|법|자세|중요성)[을를]? ?(?:배웠|깨달|느꼈|알게 되었|알게 됐|체감)|배울 수 있었|교훈'), 1, '지우거나 그때 실제로 바꾼 행동으로 바꾼다'),
    ('"A보다 B" 대비', re.compile(r'(?:기|것|노력|설명|정보|속도)보다|[가이] 아니라|에 그치지 않고'), 2, '대비를 빼고 한 일만 쓴다'),
    ('생각을 설명한 문장', re.compile(r'(?:다고|라고) (?:생각|판단|봤|보았|느꼈|믿)'), 2, '하나만 남긴다. 카드에 없는 생각이면 지운다'),
    ('"경험이 있습니다"', re.compile(r'경험이 있습니다|경험을 (?:말씀|소개|바탕으로|살려)|경험(?:으로|을 통해)'), 1, '경험이라는 말 없이 한 일로 바로 쓴다'),
    ('흔한 표현', re.compile('|'.join(['귀사', '시너지', '끊임없이', '열정을 가지고', '최선을 다하', '소통과 협업', '뿐만 아니라', '성장할 수 있는 계기', '값진 경험', '밑거름', '보탬이 되', '기여하겠', '역량을'])), 1, '구체적인 말로 바꾸거나 지운다'),
]
PLAN = re.compile(r'입사 ?후|포부|목표|계획|하고 싶은|이루고|기여')

EPISODE = re.compile(r'경험|사례|성과|개선|해결|극복')
DATE = re.compile(r'\d{4}년(?:\s?\d+월)?(?:\s?\d+일)?|\d+월')
BACKDROP = re.compile(r'(?:가장 )?(?:막혔|막힌|어려웠|힘들었|문제는|당시|처음)')


def sentences(text):
    return [s.strip() for s in SENTENCE.split(text) if s.strip()]


def puffed(body, source, shares):
    """카드보다 부풀린 말. (고쳐야 할 것, 살펴볼 것)"""
    bad, look = [], []
    for s in sentences(body):
        for pattern, why in ((SOLO, '혼자 했다'), (LEAD, '이끌었다'), (FIRST, '처음이거나 최고다')):
            m = pattern.search(s)
            if not m or NOT_CLAIM.search(s, m.end()) or pattern.search(source) and not (pattern is SOLO and '혼자' not in shares and shares):
                continue
            if pattern is SOLO and '혼자' in shares:
                continue
            bad.append('카드에 없는 과장 "{}"({}는 근거 없음)'.format(m[0].strip(), why))
        m = PUFF.search(s)
        if m and m[0] not in source and not NOT_CLAIM.search(s, m.end()):
            look.append('부풀린 말 "{}". 숫자나 사실로 바꾼다'.format(m[0]))
    return bad, look


def habits(text, prompt):
    """AI 글에서 되풀이되는 버릇. 이용자가 쓴 글에서는 참고만 한다."""
    out, lines = [], sentences(text)
    for name, pattern, limit, fix in HABITS:
        hits = [s for s in lines if pattern.search(s)]
        if len(hits) >= limit:
            out.append('{} {}개: "{}…" → {}'.format(name, len(hits), hits[0][:32], fix))
    future = sum(bool(re.search(r'겠습니다|싶습니다', s)) for s in lines)
    if len(lines) >= 4 and future > (0.6 if PLAN.search(prompt) else 0.25) * len(lines):
        out.append('앞으로 하겠다는 문장이 {}개 중 {}개 → 한두 문장만 남기고 실제로 한 일을 더 쓴다'.format(len(lines), future))
    if lines and EPISODE.search(prompt) and not PLAN.search(prompt):  # 두괄식
        number = [bool(re.search(r'\d', DATE.sub('', s))) for s in lines]
        if any(number) and not number[0]:
            out.append('첫 문장에 결과가 없음: "{}…" → 한 일과 결과(숫자)를 첫 문장으로 올린다'.format(lines[0][:32]))
        late = [p for p in text.split('\n') if BACKDROP.match(p.strip())]
        if late:
            out.append('상황부터 시작한 문단 {}개: "{}…" → 내가 한 행동을 문단 첫 문장으로 올린다'.format(len(late), late[0].strip()[:32]))
    return out


def needs_subtitle(data, job, no):
    """소제목을 달 문항인데 없는가. 짧은 칸, 경력기술서 칸, 공고가 막은 곳, 이용자가 빼 달라고 한 경우는 뺀다."""
    q, text = job['questions'][no - 1], '\n'.join(p['text'] for p in job['drafts'].get(str(no), []))
    small = q['limit'] and q['limit'] < (600 if q['unit'] == 'bytes' else 300)
    return bool(text and not small and q.get('kind') != '경력기술서' and not data.get('no_subtitle')
                and not NO_SUBTITLE.search(job['posting'] + '\n' + q['prompt']) and not SUBTITLE.match(text))


def flat(text):
    return re.sub(r'[\s()㈜·.\-]|주식회사', '', unicodedata.normalize('NFKC', text or '')).casefold()


def missing_names(text, evidence):
    base, out = flat(evidence), []
    for pattern in (ORG, CERT, KNOWN, WORKED, AWARD):
        for m in pattern.finditer(text):
            name = next(g for g in m.groups() if g)
            if name in ('공인회계사', '세무사', '노무사', '변호사') and (OTHER_BEFORE.search(text[:m.start()]) or OTHER_AFTER.match(text, m.end())) and not re.match(r'[^.\n]{0,20}(?:자격|합격|취득|시험)', text[m.end():]):
                continue
            if name not in VAGUE and flat(name) not in base and not (pattern is WORKED and PLACE.search(name)):
                out.append(name)
    return list(dict.fromkeys(out))


def career_text(cond):
    """이용자가 조건 입력에서 직접 밝힌 경력 기간. 자소서의 근거로 쓸 수 있다."""
    if not cond:
        return ''
    return ' '.join('{}년 {}개월 {}년차'.format(m // 12, m % 12, m // 12 + 1) for m in (cond.get('total_months', 0), cond.get('role_months', 0)) if m)


def no_number(card):
    """결과에 수나 크기가 없는 카드. 날짜는 결과가 아니다."""
    text = DATE.sub(' ', card.get('result') or '')
    return not (re.search(r'\d', text) or numbers(text) or re.search(r'하루|이틀|사흘|나흘|반나절|절반|반으로', text))


def card_text(card):
    return '\n'.join(str(card.get(k) or '') for k in ('title', 'org', 'period', 'role', 'actions', 'scene', 'result', 'extra'))


JOSA = r'(?:에서|에게|에|으로|로|이라|라)?(?:의|을|를|와|과|이|가|은|는|도|만|부터|까지|라는|처럼|보다|서는)?'
CONSOLIDATED = re.compile(r'연결 ?(?:결산|재무|조정|대상|손익|기준)|자회사|종속(?:회사|기업)|(?:해외|현지) ?법인|법인(?:마다|별)')
COMMON = {'대상', '라인', '한화', '당근', '현대', '토스', '신세계', '동서', '하나', '우리', '미래', '배민', '메타', '애플'}
PLAIN = re.compile(r'(?<![가-힣])대상(?=으로|이|은|을|자|에| )')  # 회사 이름이기도 한 흔한 낱말
EQUITY = re.compile(r'관계기업|지분법|공동기업')
FIRM = re.compile(r'.{2,}(?:조선소|엔지니어링|홀딩스|중공업|물산|해운|제약|캐피탈|로지스틱스|인터내셔널|머티리얼즈|모빌리티|풍력)')


def relations(job, text, facts, own=''):
    """연결결산·자회사 이야기에 나온 회사가 정말 연결 대상인지 확인되지 않은 것. 지분율만으로 단정하지 않고 확인을 부탁한다.
    ponytail: 그룹 이름으로 시작하거나 회사다운 끝말이 있는 한글 이름만 찾는다. 영문 이름과 별칭은 놓친다."""
    if not CONSOLIDATED.search(text):
        return []
    me, group, out = flat(job['company']), flat(job.get('group')), {}
    for m in re.finditer(r'[가-힣A-Za-z0-9&]{3,}', text):
        raw = m[0].casefold()
        name = re.sub(r'(?:에서는|에서|에게|에|으로|로|의|을|를|와|과|이|가|은|는|도|만|처럼)$', '', raw)
        after, inside = text[m.end():m.end() + 12], group and raw.startswith(group) and len(name) >= len(group) + 2
        if not inside and (not FIRM.fullmatch(name) or re.search(r'(?:데이터|소프트웨어|시스템|플랫폼|공정|설비|품질|생산|프로세스|프롬프트|리버스|플랜트)엔지니어링$|^(?:해상|육상|미래|스마트|바이오)', name) or re.match(r' ?(?:팀|부서|부문|직무|담당)|[과와]? ?(?:거래|계약|협력)', after)):
            continue
        if inside and re.search(r'(?:타워|빌딩|센터|호텔|몰|월드|계열사?|배|인)$', name) or re.search(r'경쟁|다투|겨루', after):
            continue
        if me and (flat(name) in me or not inside and me in flat(name)):  # 사업부를 붙이거나 줄여 쓴 지원 회사 자신
            continue
        if any(x and re.fullmatch(re.escape(x) + JOSA, raw) for x in (me, group, group + '그룹', group + '계열사')) or flat(name) in flat(own):
            continue
        if re.match(r'[과와]? ?(?:함께|공동)', text[m.end():]) or re.fullmatch(r'.+[과와]', raw) and re.match(r' ?(?:함께|공동)', text[m.end():]):
            continue  # 같이 산 상대방
        stake = next((p for n, p in job.get('stakes') or [] if name in flat(n) or flat(n) in name), None)
        if stake is not None and stake > 50:
            continue
        said = [f['text'] for f in facts if name in flat(f['text']) and f.get('checked') in ('확인', '이용자', 'OpenDART')]
        sentence = next(s for s in sentences(text) if m[0] in s)
        equity = any(EQUITY.search(f) for f in said) or stake is not None
        if equity and EQUITY.search(sentence):
            continue
        if not equity and any(re.search(r'종속|연결 ?(?:대상|자회사|실적|편입)|자회사', f) for f in said):
            continue
        out[name] = m[0][:len(name)], stake, equity, bool(inside or stake is not None)
    return [(sure, '"{}"의 회사 관계 확인 필요. {} 연결결산이나 자회사의 예로 쓰려면 종속회사라는 문장이 있는 자료를 company의 facts로 넣고, 아니면 이 회사를 빼거나 관계를 사실대로 쓴다'.format(
        shown, '지분 {:g}%로 적혀 있다.'.format(stake) if stake is not None else '관계기업(지분법)이라는 자료가 있다.' if equity else '직접 투자 목록에도, 저장한 회사 사실에도 자회사라는 근거가 없다.'))
        for shown, stake, equity, sure in out.values()]


def check(data, job):
    """필수 검사. (errors, warnings) 각각 [문항, 문단, 내용]."""
    errors, warnings, used = [], [], {}
    cards, facts = data['cards'], job['facts']
    others = {j['company'] for j in data['jobs'].values()} - {job['company']}
    answers = {}
    for no, question in enumerate(job['questions'], 1):
        paragraphs = job['drafts'].get(str(no), [])
        text = '\n'.join(p['text'] for p in paragraphs)
        answers[no] = text
        if not text.strip():
            errors.append([no, 0, '아직 쓰지 않음'])
            continue
        if question.get('kind') != '경력기술서':  # 짧게 끊어 쓰는 칸에 자소서 버릇을 묻지 않는다
            warnings += [[no, 0, x] for x in habits(SUBTITLE.sub('', text), question['prompt'])]  # 소제목의 숫자로 첫 문장 검사를 넘기지 않는다
        cited = {f for p in paragraphs for f in p['facts']}
        if question.get('kind') != '경력기술서':
            values = {k for k, f in facts.items() if f.get('kind') in VALUES}
            if values and not values & cited:
                warnings.append([no, 0, '회사의 핵심가치·비전·인재상과 이어지지 않음 → 이 경험이 보여 주는 것 하나({})를 골라 내 판단이나 행동으로 잇고 그 번호를 facts에 붙인다. 맞는 것이 없으면 억지로 넣지 않고 이용자에게 알린다'.format(', '.join(sorted(values)))])
            talk = VALUE_TALK.search(text)
            if talk and not VALUE_TALK.search(question['prompt']):
                warnings.append([no, 0, '"{}"이라는 말을 그대로 씀 → 회사 소개를 옮기지 말고 그 가치가 드러나는 내 행동을 쓴다'.format(talk[0])])
        for sure, x in relations(job, text, [f for k, f in facts.items() if k in cited], '\n'.join(card_text(c) for c in cards.values() if c['confirmed'])):
            (errors if sure else warnings).append([no, 0, x])  # 그룹 회사나 출자한 회사만 막고, 이름 모양만 비슷한 것은 알려만 준다
        size, limit = length(text, question['unit']), question['limit']
        if limit and size > limit:
            errors.append([no, 0, '글자수 초과 {}/{}'.format(size, limit)])
        elif limit and size < limit * 0.7:
            warnings.append([no, 0, '분량이 적음 {}/{}'.format(size, limit)])
        elif not limit:
            warnings.append([no, 0, '글자수 제한을 모름'])
        for index, p in enumerate(paragraphs, 1):
            shares = {cards[c].get('share') for c in p['cards'] if c in cards} - {'', None}
            body, evidence = p['text'], [job['company'], job['title'], COUNTER.sub(' ', question['prompt']), career_text(data.get('conditions'))]
            for ref in p['cards']:
                if ref not in cards:
                    errors.append([no, index, '없는 경험 카드 ' + ref])
                elif not cards[ref]['confirmed']:
                    errors.append([no, index, '이용자가 확인하지 않은 카드 ' + ref])
                else:
                    evidence.append(card_text(cards[ref]))
                    used.setdefault(ref, set()).add(no)
            for ref in p['facts']:
                if ref == 'P':
                    evidence.append(job['posting'])
                elif ref in facts:
                    evidence.append(facts[ref]['text'])
                else:
                    errors.append([no, index, '없는 회사 사실 ' + ref])
            if not p['cards'] and not p['facts']:
                errors.append([no, index, '근거가 없는 문단'])
            source = '\n'.join(evidence)
            for value in missing_numbers(body, source):
                errors.append([no, index, '근거에 없는 숫자 "{}"{}'.format(value, unit_hint(value, source))])
            for name in missing_names(body, source):
                (warnings if name in COMMON else errors).append([no, index, '근거에 없는 이름 "{}"'.format(name)])
            known = flat(source + job['posting'])
            for word in dict.fromkeys(re.findall(r'(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9.+#]{1,}', body)):
                if flat(word) not in known:
                    warnings.append([no, index, '근거에 없는 영문 표현 "{}"'.format(word)])
            for name in others:
                if len(name) > 1 and flat(name) not in flat(source) and re.search(r'(?<![가-힣A-Za-z0-9])' + re.escape(flat(name)) + JOSA + r'(?![가-힣A-Za-z0-9])', PLAIN.sub(' ', body), re.I):
                    (warnings if name in COMMON else errors).append([no, index, '다른 지원 회사 이름 "{}"'.format(name)])
            if '[확인 필요' in body or '[소재' in body:
                errors.append([no, index, '채우지 않은 빈칸이 있음'])
            inside = INSIDE.search(body)
            if inside and SECRET.search(job['posting'] + ' '.join(q['prompt'] for q in job['questions'])):
                warnings.append([no, index, '공고가 영업비밀을 조심하라고 했다. "{}"는 다닌 회사의 비공개 내용일 수 있으니 써도 되는지 이용자에게 묻는다'.format(inside[0])])
            bad, look = puffed(body, '\n'.join(card_text(cards[c]) for c in p['cards'] if c in cards), shares)
            errors += [[no, index, x] for x in bad]
            warnings += [[no, index, x] for x in look]
            if '같이' in shares and '혼자' not in shares and not TOGETHER.search(text):
                errors.append([no, index, '같이 한 일인데 함께 했다는 말이 없다. 누구와 했고 내가 맡은 부분이 무엇인지 적는다'])
    for ref, where in used.items():
        if len(where) > 1:
            warnings.append([min(where), 0, '카드 {}를 문항 {}에 함께 씀'.format(ref, ', '.join(map(str, sorted(where))))])
    split = {no: [s.strip() for s in re.split(r'(?<=[.!?])\s+|\n', text) if len(s.strip()) >= 15] for no, text in answers.items()}
    for a in split:
        for b in split:
            if a < b:
                for left in split[a]:
                    for right in split[b]:
                        if SequenceMatcher(None, left, right).ratio() >= 0.85:
                            errors.append([b, 0, '문항 {}과 거의 같은 문장 "{}…"'.format(a, right[:20])])
    return errors, warnings


def check_career(data, doc):
    """경력기술서 검사. 자소서와 같은 식으로 항목마다 근거 카드와 대조한다. (errors, warnings) 각각 [어디, 내용]."""
    errors, warnings, cards = [], [], data['cards']
    below = {c for s in doc['sections'] for i in s['items'] for c in i['cards']}
    for h in doc.get('highlights', []):
        text, source = h['value'] + ' ' + h['label'], '\n'.join(card_text(cards[c]) for c in h['cards'] if c in cards and cards[c]['confirmed'])
        errors += [['큰 숫자', '카드에 없는 내용 "{}"'.format(x)] for x in missing_numbers(text, source) + missing_names(text, source)]
        errors += [['큰 숫자', x] for x in puffed(text, source, {cards[c].get('share') for c in h['cards'] if c in cards} - {'', None})[0]]
        if not set(h['cards']) <= below:  # 누구와 했는지는 아래 경력에서 밝힌다
            errors.append(['큰 숫자', '"{}"의 자세한 내용이 아래 경력에 없다'.format(h['value'])])
    parts = [('핵심 요약', doc.get('summary')), ('자격·도구', doc.get('skills'))]
    for s in doc['sections']:
        refs = [c for i in s['items'] for c in i['cards'] if c in cards]
        source = '\n'.join([career_text(data.get('conditions'))] + [card_text(cards[c]) for c in refs])
        head = s['period'] + '\n' + s['role']
        if flat(s['org']) not in flat(source):
            errors.append([s['org'], '카드에 없는 회사·단체 이름'])
        errors += [[s['org'], '카드에 없는 기간이나 숫자 "{}"'.format(x)] for x in missing_numbers(head, source)]
        errors += [[s['org'], x] for x in puffed(s['role'], source, {cards[c].get('share') for c in refs} - {'', None})[0]]
        parts += [('{} · {}'.format(s['org'], i['title']), i) for i in s['items']]
    for where, item in parts:
        if not item:
            continue
        text = '\n'.join([item['title']] + item['lines']).strip()
        job = {'company': '', 'title': '', 'posting': '', 'facts': {}, 'questions': [{'prompt': '', 'limit': None, 'unit': 'chars'}],
               'drafts': {'1': [{'text': text, 'cards': item['cards'], 'facts': []}]}}
        bad, look = check(data, job)
        errors += [[where, x[2]] for x in bad]
        warnings += [[where, x[2]] for x in look if x[2] != '글자수 제한을 모름']
    return errors, warnings


def latest(period):
    """최근 경력이 위로 오게 하는 정렬 값."""
    if re.search(r'현재|재직', period):
        return 9999, 0
    found = re.findall(r'((?:19|20)\d\d)(?:\s*[.\-/년]\s*(\d{1,2}))?', period)
    return (int(found[-1][0]), int(found[-1][1] or 0)) if found else (0, 0)


def worked_months(sections):
    """회사별 기간을 겹치지 않게 더한 개월 수. 하나라도 못 읽으면 None."""
    seen, now = set(), date.today()
    for s in sections:
        found = [int(y) * 12 + int(m) - 1 for y, m in re.findall(r'((?:19|20)\d\d)\s*[.\-/년]\s*(1[0-2]|0?[1-9])(?!\d)', s['period'])]
        if re.search(r'현재|재직', s['period']):
            found.append(now.year * 12 + now.month - 1)
        if len(found) == 1 and not re.search(r'[~\-–]\s*$|부터|이후', s['period']):  # "2026.11"은 그 한 달
            found *= 2
        if len(found) != 2 or found[0] > found[1]:
            return None
        seen |= set(range(found[0], found[1] + 1))
    return len(seen)


def match_rows(data, job):
    """공고 요건별 지금 상태. 카드가 지워지거나 공고가 바뀌면 저장된 판단을 그대로 믿지 않는다."""
    out, posting = [], flat(job['posting'])
    for row in job.get('match', []):
        if flat(row['text']) not in posting:
            continue
        have, state = [c for c in row['cards'] if c in data['cards'] and not data['cards'][c].get('unused')], row['state']
        if state in ('있음', '비슷함'):
            state = '모름' if not have else state if any(data['cards'][c]['confirmed'] for c in have) else '카드 확인 전'
        out.append({**row, 'cards': have, 'state': state})
    return sorted(out, key=lambda r: r['kind'] != '필수')


def answer_gaps(data, job, item):
    """면접 답변이 자소서나 경험 카드와 다른 곳. 이용자가 한 말이라 틀렸다고 하지 않고 확인만 부탁한다."""
    cards = {k: c for k, c in data['cards'].items() if c['confirmed']}
    source = '\n'.join([job['company'], job['title'], job['posting'], item['text'], career_text(data.get('conditions'))] + [f['text'] for f in job['facts'].values()] +
                       [card_text(c) for c in cards.values()] + [p['text'] for rows in job['drafts'].values() for p in rows])
    text, have, out = item['answer'], numbers(source), []
    units = {shown: unit for (_, unit), shown in numbers(text).items()}
    for shown in missing_numbers(text, source):
        same = [s for (_, u), s in have.items() if u not in ('', '?', '#') and u == units[shown]][:4]
        out.append('"{}"라고 적은 숫자가 자소서와 경험 카드에 없어요.{}'.format(shown, ' 적힌 것: {}'.format(', '.join(same)) if same else ''))
    out += ['"{}"라는 이름이 자소서와 경험 카드에 없어요.'.format(x) for x in missing_names(text, source)]
    mine = [cards[c] for c in item['cards'] if c in cards]
    bad, look = puffed(text, '\n'.join(map(card_text, mine)), {c.get('share') for c in mine} - {'', None}) if mine else ([], [])
    said = [re.search(r'"(.+?)"', x)[1] for x in bad + look]
    return out + ['"{}"라는 말은 경험 카드와 달라요. 맡은 만큼만 말하면 안전해요.'.format(x) for x in said]


def total(job, no):
    review = job['reviews'].get(str(no))
    return sum(review['scores'].values()) if review else None


def finished(data, job):
    errors, _ = check(data, job)
    return not errors and all((total(job, n) or 0) >= PASS_SCORE for n in range(1, len(job['questions']) + 1))


def today():
    return date.today().isoformat()
