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
def self_written_only(text):
    t = re.sub(r'\s+', ' ', re.sub('[\u200b\ufeff]', '', text or ''))
    m = re.search(r'[^.·ㆍ\n]{0,30}(?:본인이? ?(?:직접 ?)?작성|직접 작성해야|'
                  r'(?:생성형 ?)?(?:(?<![A-Za-z])AI(?![A-Za-z])|인공지능|챗GPT|ChatGPT)[^.]{0,20}(?:금지|제한|불가|불이익|탈락|감점))[^.·ㆍ\n]{0,30}', t, re.I)
    return m[0].strip() if m else ''


def parse_limit(text):
    t = re.sub(r'(?<=\d),(?=\d{3})', '', unicodedata.normalize('NFKC', text or ''))
    m = re.search(r'(\d{2,5})\s*(바이트|bytes?|자)', t, re.I)
    if not m:
        return None, 'chars'
    if m[2] != '자':
        return int(m[1]), 'bytes'
    return int(m[1]), 'nospace' if re.search(r'공백\s*(?:제외|미포함|불포함)', t) else 'chars'


def length(text, unit):
    if unit == 'nospace':
        return len(re.sub(r'\s', '', text))
    if unit == 'bytes':  # 국내 채용 사이트에서 흔한 한글 2바이트 기준
        return sum(1 if ord(c) < 128 else 2 for c in text)
    return len(text)


# ---------- 사실 대조 ----------
UNIT = (r'영업일|퍼센트|%p|%|년차|년간|년|개월|주간|주|일|시간|분|명|인|건|회|번|차례|배|억원|만원|천원|원|개사|개국|개|곳|점|위|등|팀|'
        r'종|권|편|장|대|평|kg|km|급|기|학기|학점|자리')
SCALE = {'천': 10 ** 3, '만': 10 ** 4, '억': 10 ** 8, '조': 10 ** 12}
SAME = {'영업일': '일', '퍼센트': '%', '년간': '년', '년차': '년', '주간': '주', '인': '명', '번': '회', '차례': '회', '억원': '원',
        '만원': '원', '천원': '원', '개사': '곳'}
NUM = re.compile(r'(?<![\d.,])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(조|억|만|천)?\s*(' + UNIT + r')?')
WORD = {'한': 1, '두': 2, '세': 3, '네': 4, '다섯': 5, '여섯': 6, '일곱': 7, '여덟': 8, '아홉': 9, '열': 10, '백': 100, '천': 1000, '만': 10000,
        '수십': '수십', '수백': '수백', '수천': '수천', '수만': '수만', '수억': '수억'}
WORDNUM = re.compile(r'(?<![가-힣\d])(?<!\d )(' + '|'.join(sorted(WORD, key=len, reverse=True)) + r')\s*(명|원|배|개월|곳|건|개|권|편|팀)(?![가-힣]*째)')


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
        value *= {'억원': 10 ** 8, '만원': 10 ** 4, '천원': 10 ** 3}.get(unit, 1)
        out[(value.normalize(), SAME.get(unit, unit))] = m[0].strip()
    for m in WORDNUM.finditer(t):
        value = WORD[m[1]]
        out[(Decimal(value).normalize() if isinstance(value, int) else value, SAME.get(m[2], m[2]))] = m[0].strip()
    return out


def missing_numbers(text, evidence):
    have = numbers(evidence)
    values = {v for v, u in have if not u}
    return [shown for (value, unit), shown in numbers(text).items()
            if (value, unit) not in have and value not in values
            and not (not unit and any(value == v for v, _ in have))]


TAIL = r'(?:으로부터|에게서|이라는|으로|에서|에게|부터|까지|의|을|를|와|과|이|가|은|는|에|로|도|만|께|라는|라고)?'
ORG = re.compile(r'(?:㈜|\(주\)|주식회사)\s*([가-힣A-Za-z0-9]+)|(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9]{2,}?'
                 r'(?:전자|물산|그룹|은행|증권|생명|화재|회계법인|재단|대학교|협회|테크|시스템즈|솔루션즈|홀딩스|네트웍스|연구원|연구소|공사|공단))'
                 + TAIL + r'(?![가-힣])')
CERT = re.compile(r'(?<![가-힣A-Za-z])((?:전산회계|전산세무|재경관리사|공인회계사|세무사|노무사|변호사|회계관리|정보처리기사|정보처리산업기사|'
                  r'컴퓨터활용능력|한국사능력검정|ADsP|ADP|SQLD|SQLP|FAT|TAT|KICPA|AICPA|CPA|CFA|TOEIC|토익|TOEFL|토플|OPIc|오픽|JLPT|HSK)'
                 r'(?:\s*\d급)?)', re.I)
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
NOT_CLAIM = re.compile(r'아니|아닙|아닌|않|못했|기 어렵|기는 어렵|싶|겠습니다|겠다|목표')  # 과장한 말 뒤에서 부정하거나 앞으로의 일이면 과장이 아니다
SOLO = re.compile(r'혼자|홀로|단독으로|독자적으로|도맡|제 힘으로')
LEAD = re.compile(r'총괄|주도|진두지휘|이끌[어었던며고]|이끈|전담|지휘|책임자로|리더로|전면 개편')
FIRST = re.compile(r'(?:업계|사내|회사|국내|전사|팀)?\s?(?:최초|유일|최고)(?=로|의|한|인|하)')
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


def flat(text):
    return re.sub(r'[\s()㈜·.\-]|주식회사', '', unicodedata.normalize('NFKC', text or '')).casefold()


def missing_names(text, evidence):
    base, out = flat(evidence), []
    for pattern in (ORG, CERT, KNOWN, WORKED, AWARD):
        for m in pattern.finditer(text):
            name = next(g for g in m.groups() if g)
            if name not in VAGUE and flat(name) not in base and not (pattern is WORKED and PLACE.search(name)):
                out.append(name)
    return list(dict.fromkeys(out))


def career_text(cond):
    """이용자가 조건 입력에서 직접 밝힌 경력 기간. 자소서의 근거로 쓸 수 있다."""
    if not cond:
        return ''
    return ' '.join('{}년 {}개월 {}년차'.format(m // 12, m % 12, m // 12 + 1) for m in (cond.get('total_months', 0), cond.get('role_months', 0)) if m)


def card_text(card):
    return '\n'.join(str(card.get(k) or '') for k in ('title', 'org', 'period', 'role', 'actions', 'scene', 'result', 'extra'))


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
        warnings += [[no, 0, x] for x in habits(text, question['prompt'])]
        size, limit = length(text, question['unit']), question['limit']
        if limit and size > limit:
            errors.append([no, 0, '글자수 초과 {}/{}'.format(size, limit)])
        elif limit and size < limit * 0.7:
            warnings.append([no, 0, '분량이 적음 {}/{}'.format(size, limit)])
        elif not limit:
            warnings.append([no, 0, '글자수 제한을 모름'])
        for index, p in enumerate(paragraphs, 1):
            shares = {cards[c].get('share') for c in p['cards'] if c in cards} - {'', None}
            body, evidence = p['text'], [job['company'], job['title'], question['prompt'], career_text(data.get('conditions'))]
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
                errors.append([no, index, '근거에 없는 숫자 "{}"'.format(value)])
            for name in missing_names(body, source):
                errors.append([no, index, '근거에 없는 이름 "{}"'.format(name)])
            known = flat(source + job['posting'])
            for word in dict.fromkeys(re.findall(r'(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9.+#]{1,}', body)):
                if flat(word) not in known:
                    warnings.append([no, index, '근거에 없는 영문 표현 "{}"'.format(word)])
            for name in others:
                if len(name) > 1 and flat(name) in flat(body) and flat(name) not in flat(source):
                    errors.append([no, index, '다른 지원 회사 이름 "{}"'.format(name)])
            if '[확인 필요' in body or '[소재' in body:
                errors.append([no, index, '채우지 않은 빈칸이 있음'])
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
        same = [s for (_, u), s in have.items() if u and u == units[shown]][:4]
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
