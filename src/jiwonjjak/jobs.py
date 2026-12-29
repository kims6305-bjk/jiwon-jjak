"""공고 모으기, 거르기, 중복 합치기. 이용자 컴퓨터에만 저장하고 AI를 부르지 않는다."""
import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime
from difflib import SequenceMatcher
from importlib import resources
from urllib.parse import quote, urlsplit

from . import core, sources
from .sources import SourceError, Web, region

FRESH_HOURS = 12
BUDGET = 45  # 한 번에 기다리는 시간(초). 앱마다 도구 제한 시간이 있어 넘으면 다음에 이어 받는다
SHOW = 20
KEYS = ('SARAMIN_ACCESS_KEY', 'DATA_GO_KR_API_KEY', 'OPENDART_API_KEY')


def key(name):
    """환경변수나 지원서짝꿍 폴더의 '키.env'에서 읽는다. 값은 어디에도 출력하지 않는다."""
    value = os.environ.get(name, '').strip()
    if value and not value.startswith('${'):  # 설정 화면을 비워 두면 '${user_config…}'가 그대로 올 수 있다
        return value
    path = core.home() / '키.env'
    if path.exists():
        m = re.search(r'(?m)^\s*' + name + r'\s*=\s*["\']?([^"\'\s#]+)', path.read_text(encoding='utf-8-sig'))
        return m[1] if m else ''
    return ''


# ---------- 저장 ----------
def store_path():
    return core.home() / '공고.json'


def load():
    path = store_path()
    data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    for name in ('rows', 'sources'):  # rows: 번호 → 공고, sources: 출처 → 마지막 결과
        data.setdefault(name, {})
    return data


def job_key(url):
    return 'A' + hashlib.sha1(url.encode()).hexdigest()[:8]


def merge_into(data, name, group, via, rows, now):
    """성공한 출처의 공고를 통째로 바꾼다. 처음 본 날짜는 이어 간다."""
    old = {k: r for k, r in data['rows'].items() if r['source'] == name}
    for k in old:
        del data['rows'][k]
    for r in rows:
        if not r['company'] or not r['title']:
            continue
        k = job_key(r['url'])
        same = data['rows'].get(k)
        if same and same['source'] == name:  # 한 공고에 모집 분야가 여러 줄
            for field in ('exp', 'loc', 'duties', 'type'):
                if r[field] and r[field] not in same[field]:
                    same[field] = (same[field] + ' / ' + r[field]).strip(' /')[:600]
            continue
        if same:
            continue
        data['rows'][k] = {**r, 'id': k, 'source': name, 'group': group, 'via': via, 'seen': (old.get(k) or {}).get('seen') or now[:10]}


def due(data, name, hours=FRESH_HOURS):
    last = data['sources'].get(name)
    if not last or last.get('error'):
        # 실패한 곳은 한 시간 뒤에 다시 본다
        hours = 1 if last else 0
    return not last or datetime.now() - datetime.fromisoformat(last['at']) > _hours(hours)


def _hours(n):
    from datetime import timedelta
    return timedelta(hours=n)


def plan(watch=(), keywords=()):
    """(이름, 그룹, 종류, 함수). 종류는 합칠 때의 우선순위: site > api > saramin"""
    out = [(name, group, 'site', fn) for name, group, fn in sources.site_sources()]
    for item in watch:
        fn = sources.system_for(item['host']) or (sources.greeting if item['kind'] == 'greeting' else None)
        if not fn:  # 더는 읽지 않는 채용 시스템
            continue
        out.append(('관심: ' + item['company'], '', 'site', fn(item['host'], item['company'])))
    path = core.home() / '브라우저공고.json'  # 이용자가 자기 브라우저로 읽어 둔 목록(있을 때만)
    if path.exists():
        for name, rows in json.loads(path.read_text(encoding='utf-8')).items():
            out.append((name, name.split()[0], 'browser', lambda web, rows=rows: [browser_row(r) for r in rows]))
    if key('DATA_GO_KR_API_KEY'):
        out += [('공공기관 채용정보', '공공', 'api', sources.alio(key('DATA_GO_KR_API_KEY'))),
                ('나라일터', '공공', 'api', sources.narailter(key('DATA_GO_KR_API_KEY')))]
    if key('SARAMIN_ACCESS_KEY') and keywords:
        words = list(dict.fromkeys(keywords))[:5]
        out.append(('사람인: ' + ', '.join(words), '', 'saramin', sources.saramin(key('SARAMIN_ACCESS_KEY'), words)))
    return out


def browser_row(r):
    if not re.search(r'[?&]\w+=', r['url']):  # 공고마다 주소가 없는 사이트는 목록 주소에 꼬리표를 붙여 구분한다
        r = {**r, 'url': r['url'] + '#' + job_key(r['company'] + r['title'] + r['end'])}
    return sources.row(**{k: r.get(k, '') for k in ('company', 'title', 'url', 'exp', 'loc', 'end', 'duties', 'type')})


def collect(watch=(), keywords=(), force=False, budget=BUDGET):
    """오래된 출처만 다시 읽는다. 한 곳이 실패해도 나머지는 계속하고, 실패한 곳은 전에 받은 공고를 남긴다."""
    data, web, now = load(), Web(), datetime.now().isoformat(timespec='seconds')
    jobs = sorted((p for p in plan(watch, keywords) if force or due(data, p[0])), key=lambda p: p[2] != 'api')  # 쪽수가 많은 공공 자료부터
    if not jobs:
        return data
    pool = ThreadPoolExecutor(12)
    futures = {pool.submit(p[3], web): p for p in jobs}
    done, late = wait(futures, timeout=budget)
    pool.shutdown(wait=False, cancel_futures=True)
    for future, (name, group, via, _) in futures.items():
        before = data['sources'].get(name, {}).get('count', 0)
        entry = {'at': now, 'count': before, 'error': ''}
        if future in late:
            entry['error'] = '시간 초과'
        else:
            try:
                rows = future.result()
                merge_into(data, name, group, via, rows, now)
                entry['count'] = len(rows)
                if before >= 5 and not rows:
                    entry['error'] = '전에는 {}건, 이번에는 0건'.format(before)
            except SourceError as exc:
                entry['error'] = str(exc)
            except Exception as exc:  # 사이트가 항목을 바꾸면 그 출처만 실패로 남긴다
                entry['error'] = '목록 형식이 바뀜({})'.format(type(exc).__name__)
        data['sources'][name] = entry
    today = date.today().isoformat()
    data['rows'] = {k: r for k, r in data['rows'].items() if not r['end'][:2] == '20' or r['end'] >= today}
    core.write_json(store_path(), data)
    return data


# ---------- 회사 ----------
_groups = None
SAY = {'이앤에이': 'ea', '이엔에이': 'ena', '에스엠': 'sm', '아이앤씨': 'inc', '에스케이': 'sk', '엘지': 'lg', '케이티': 'kt', '지에스': 'gs', '씨제이': 'cj', '엘에스': 'ls', '에이치디': 'hd', '엔에이치': 'nh', '케이비': 'kb',
       '에이치엠엠': 'hmm', '디엘': 'dl', '오씨아이': 'oci', '비씨': 'bc', '에스디아이': 'sdi', '에스디에스': 'sds', '씨엔에스': 'cns', '이앤씨': 'e&c'}


def company_key(name):
    t = core.flat(re.sub(r'\([^)]*\)|㈜|주식회사|유한회사', '', name))
    for a, b in SAY.items():
        t = t.replace(a, b)
    return t.replace('&', '')


def group_of(name):
    """공정위 2026년 공시대상기업집단 소속회사 명단에서 찾은 그룹 이름."""
    global _groups
    if _groups is None:
        raw = json.loads(resources.files('jiwonjjak').joinpath('groups.json').read_text(encoding='utf-8'))
        _groups = {company_key(c): g for g, names in raw['groups'].items() for c in names}
    return _groups.get(company_key(name), '')


def listed_companies(web=None):
    """상장회사 목록(한국거래소 KIND, 키 불필요). 30일마다 새로 받는다."""
    path = core.home() / '상장사.json'
    if path.exists() and time.time() - path.stat().st_mtime < 30 * 86400:
        return json.loads(path.read_text(encoding='utf-8'))
    try:
        page = (web or Web()).get('https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13')
    except SourceError:
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    out = {}
    for line in re.findall(r'<tr>(.*?)</tr>', page, re.S):
        cells = [sources.text_of(c) for c in re.findall(r'<td[^>]*>(.*?)</td>', line, re.S)]
        if len(cells) >= 10:
            out[company_key(cells[0])] = {'market': cells[1], 'code': cells[2], 'site': cells[8]}
    if len(out) > 1000:
        core.write_json(path, out)
    return out


def size_of(r):
    if r['group'] == '공공':
        return '공기업·공공기관'
    if r['group'] or group_of(r['company']):
        return '대기업'
    return ''


# ---------- 조건 비교 ----------
NOISE = re.compile(r'20\d\d년?|\'?\d{2}년|\d{1,2}월|상반기|하반기|상시|수시|신입|경력|인턴|정규직|계약직|사원|직원|채용|모집|공고|영입|공개|공채|담당자|담당|전문가|및|각|부문별?|분야별?|긴급|추가|연장')
# "인사"를 "인사이트"에서 찾는 것 같은 오류를 막는다
FALSE = {'인사': r'인사이트|인사말', '회계': r'회계사회', '영업': r'영업점|영업시간|영업일', '기획': r'기획전', '총무': r'', '개발': r'개발원',
         '자금': r'[투전]자금융|자금세탁', '세무': r'세무사회', '구매': r'구매대행', '기계': r'무기\s*계약'}


ABROAD = re.compile(r'일본|미국|중국|베트남|싱가포르|인도|태국|독일|헝가리|폴란드|멕시코|사우디|해외')


def role_hit(word, text):
    word = word.strip()
    if FALSE.get(word):
        text = re.sub(FALSE[word], ' ', text)
    if re.fullmatch(r'[A-Za-z.+#/ ]+', word):
        return bool(re.search(r'(?<![A-Za-z])' + re.escape(word) + r'(?![A-Za-z])', text, re.I))
    return core.flat(word) in core.flat(text)


def bare_title(r):
    """회사명과 흔한 말을 뺀 제목. 남는 게 없으면 여러 직무를 한꺼번에 뽑는 공고다."""
    t = re.sub(r'\[[^\]]*\]|\([^)]*\)|【[^】]*】', lambda m: m[0] if not company_like(m[0], r) else ' ', r['title'])
    t = re.sub(re.escape(r['company']), ' ', t, flags=re.I)
    return re.sub(r'[^가-힣A-Za-z0-9]+', ' ', NOISE.sub(' ', t)).strip()


def title_company(title):
    """제목 맨 앞 [회사명]. "[경영지원]" 같은 부서와 섞이지 않게 아는 회사일 때만 쓴다."""
    m = re.match(r'\s*[\[【(]\s*([^\]】)]{2,30}?)\s*[\]】)]', title or '')
    if not m or not NOISE.sub('', m[1]).strip():
        return ''
    k = company_key(m[1])
    return m[1] if group_of(m[1]) or any(k == company_key(r['company']) for r in load()['rows'].values()) or k in listed_companies() else ''


def company_like(text, r):
    a, b = company_key(text.strip('[]()【】')), company_key(r['company'])
    return bool(a) and (a in b or b in a)


def experience(r):
    """공고에 적힌 경력 문구. 사이트 표시와 제목을 함께 본다."""
    title = re.sub(r"20\d\d\s*년|'?\d\d년(?!\s*(?:이상|이하|미만|차))|\d+\s*월", ' ', r['title'])
    found = ' '.join(re.findall(r'신입|경력\s*무관|경력|\d+\s*[~\-]\s*\d+\s*년|\d+\s*년\s*(?:차)?\s*(?:이상|이하|미만|↑)', title))
    site = r['exp'] if re.search(r'신입|경력|무관|인턴|\d', r['exp']) else ''
    if site == '무관':
        return '경력무관'
    if re.search(r'\d', site) or '무관' in site:
        return site
    if '신입' in found and '경력' in site + found and not re.search(r'\d', found):
        return '신입/경력'
    body = years_in(r['body']) if r.get('body') else r.get('body_exp', '')
    if site == '경력' and body:
        return body
    return ' '.join(dict.fromkeys((site + ' ' + found).split())) or body


def contract_type(r):
    """'정규직'|'계약직'|'인턴', 안 적혔거나 섞여 있으면 ''. 무기계약직과 정규직 전환형은 이용자마다 달리 보므로 ''로 둔다."""
    t = re.sub(r'\s', '', ' '.join((r['title'], r['exp'], r.get('type') or '')))
    if re.search(r'무기계약|정규직?전환|전환형', t):
        return ''
    found = {name for name, p in (('인턴', r'인턴'), ('계약직', r'계약직|비정규직|기간제|파견|촉탁|위촉직|임시직|일용직'), ('정규직', r'(?<!비)정규직')) if re.search(p, t)}
    return found.pop() if len(found) == 1 else ''


def judge(r, cond, keywords, listed):
    """('맞음'|'확인 필요'|'제외', 이유들). 모르는 것은 버리지 않고 확인 필요에 둔다."""
    out, ask = [], []
    text = r['title'] + ' ' + r['duties']
    if cond.get('avoid') and any(role_hit(w, r['title']) for w in re.split(r'[,/·]\s*', cond['avoid']) if len(w.strip()) > 1):
        out.append('피할 업무')
    if keywords and not any(role_hit(w, text) for w in keywords):
        if len(bare_title(r)) < 2 and not re.search(r'채용\s*(담당|운영)', r['title']):
            ask.append('직무는 본문 확인')
        else:
            out.append('직무 다름')
    level = experience(r)
    verdict, why = core.judge(core.parse_experience(level), cond)
    if '인턴' in r['title'] + r['exp'] and '경력' not in level:
        verdict, why = ('제외', '인턴 공고') if cond['kind'] == '경력' else ('맞음', '인턴')
    if verdict in ('제외', '상한 초과'):
        out.append('경력: ' + why)
    elif verdict == '확인 필요':
        ask.append('연차 안 적힘')
    elif '직무별' in level:
        ask.append('직무별 연차 다름')
    if cond.get('types'):
        kind = contract_type(r)
        if kind and kind not in cond['types']:
            out.append('고용형태 다름')
        elif not kind:
            ask.append('고용형태 확인')
    if cond.get('regions'):
        where = region(r['loc']) or region(r['title']) or region(r.get('body_loc'))
        if not where and ABROAD.search(r['loc']):
            out.append('지역 다름')
        elif where and not set(where) & set(cond['regions']):
            out.append('지역 다름')
        elif not where and '전국' not in r['loc']:
            ask.append('지역 안 적힘')
    if cond.get('sizes'):
        size = size_of(r)
        if size and size not in cond['sizes']:
            out.append('규모 다름')
        elif not size:
            ask.append('규모 모름')
    if cond.get('listed', '상관없음') != '상관없음' and listed:
        is_listed = company_key(r['company']) in listed
        if is_listed != (cond['listed'] == '상장'):
            out.append('상장 여부 다름')
    return ('제외', out) if out else ('확인 필요', ask) if ask else ('맞음', [])


# ---------- 중복 ----------
def core_title(r):
    return core.flat(bare_title(r))


def conflict(a, b):
    """지역이나 연차가 서로 어긋나면 다른 공고다."""
    x, y = set(region(a['loc'])), set(region(b['loc']))
    if x and y and not x & y:
        return True
    p, q = core.parse_experience(experience(a)), core.parse_experience(experience(b))
    known = lambda e: e and (e['new'] or e['min'] is not None)  # 연차 없이 "경력"만 적힌 것은 비교할 수 없다
    if known(p) and known(q) and (p['new'], p['min'], p['max']) != (q['new'], q['min'], q['max']) and not (p['any'] or q['any']):
        return True
    contract = lambda r: contract_type(r) == '계약직'
    return contract(a) != contract(b)


RANK = {'site': 0, 'browser': 1, 'api': 2, 'saramin': 3}


def dedupe(rows):
    """다른 사이트에 올라온 같은 공고를 합친다. 같은 사이트 안에서 번호가 다르면 서로 다른 공고로 본다."""
    out, by_company = [], {}
    for r in sorted(rows, key=lambda r: (RANK.get(r['via'], 9), r['id'])):
        same = None
        for other in by_company.get(company_key(r['company']), []):
            hosts = {urlsplit(u).netloc for u in [other['url']] + other['also']}
            if urlsplit(r['url']).netloc in hosts or conflict(r, other):
                continue
            a, b = core_title(r), core_title(other)
            if a == b and len(a) >= 2:
                same = other
                break
            if a and b and SequenceMatcher(None, a, b).ratio() >= 0.8:
                r = {**r, 'maybe': other['id']}
        if same:
            same['also'].append(r['url'])
            if r['end'] and same['end'] and r['end'] != same['end']:
                same['note'] = '다른 사이트에는 마감 ' + r['end']
            for field in ('exp', 'loc', 'end', 'body', 'type'):
                same[field] = same.get(field) or r.get(field, '')
            continue
        r = {**r, 'also': []}
        out.append(r)
        by_company.setdefault(company_key(r['company']), []).append(r)
    return out


# ---------- 본문에서 연차와 근무지 채우기 ----------
YEARS = re.compile(r'\d+\s*년\s*이상\s*[~\-∼,]?\s*\d+\s*년\s*(?:이하|미만)|\d+\s*년?\s*[~\-∼]\s*\d+\s*년|\d+\s*년\s*(?:차)?\s*(?:이상|이하|미만|↑)')


def years_in(text):
    """본문의 필수 경력 연차. 우대 조건은 빼고, 직무마다 다르면 가장 낮은 것을 쓰고 표시한다."""
    found, bonus, new = [], False, False
    for x in text.splitlines():
        if len(x) < 40 and re.search(r'우대', x) and not YEARS.search(x):
            bonus = True
        elif len(x) < 40 and re.search(r'자격|필수|담당|모집|근무|지원', x):
            bonus = False
        # "졸업 후 2년", "3년제"의 년은 경력이 아니다. 같은 줄에 적힌 경력은 읽는다
        x = re.sub(r'졸업\s*(?:일로부터|후|한\s*지)\s*\d+\s*년\s*(?:이내|이하|미만|이상)?|\d\s*년제', ' ', re.sub(r'\([^)]*우대[^)]*\)', ' ', x))
        if bonus or re.search(r'우대|계약\s*기간|근속|이내|운전|보유 기간|업력|역사|전통|설립|창립', x) or not re.search(r'경력|경험|실무|유관|종사|이력|분야.*근무', x):
            continue
        spans = [core.parse_experience(m) for m in YEARS.findall(x)]
        spans = [e for e in spans if e and e['min'] is not None and max(e['min'], e['max'] or 0) <= 480]
        found += [(e['min'], e['max']) for e in spans]
        new = new or bool(spans) and bool(re.search(r'신입(?! ?(?:제외|불가|지원 ?불가))', x))
    if not found:
        return ''
    found = [f for f in found if f[0]] or found
    low, high = min(found, key=lambda f: f[0])
    head = '신입/' if new else ''
    if len({f[0] for f in found}) > 1:
        return head + '경력 {}년 이상(직무별 다름)'.format(low // 12)
    if high is None:
        return head + '경력 {}년 이상'.format(low // 12)
    return head + '경력 {}~{}년'.format(low // 12, high // 12 - 1) if low else head + '경력 {}년 이하'.format(high // 12 - 1)


def enrich(data, rows, limit=24):
    """목록에 연차나 지역이 없는 공고의 본문을 읽어 채운다. 한 번 읽은 것은 다시 읽지 않는다."""
    todo = [r for r in rows if 'paste' not in r][:limit]
    if not todo:
        return
    web = Web()

    def read(r):
        try:
            text, pictures = sources.posting_of(web, r)
            closed = web.list_only(r['url'])
            return text, closed, closed or len(text) < 200 and not pictures
        except Exception:  # 본문을 못 읽어도 목록에는 "확인 필요"로 남는다
            return '', True, True
    pool = ThreadPoolExecutor(8)
    futures = {pool.submit(read, r): r for r in todo}
    done, _ = wait(futures, timeout=20)
    pool.shutdown(wait=False, cancel_futures=True)
    for f in done:
        r, (text, list_only, r_paste) = data['rows'][futures[f]['id']], f.result()
        r['paste'] = r_paste  # 골라도 본문을 못 가져오는 공고. 카드에서 미리 알린다
        r['body'] = r['body'] or ('' if list_only else text[:12000])  # 목록만 쓰는 곳은 연차와 지역만 남긴다
        r['body_exp'] = years_in(text)
        place = re.search(r'(?:근무\s?지역?|근무\s?장소|근무\s?위치)[^가-힣]{0,6}([^\n]{2,60}(?:\n[^\n]{2,40})?)', text)
        r['body_loc'] = place[1] if place else ''
    core.write_json(store_path(), data)


# ---------- 검색 ----------
def search(data, cond, keywords):
    good, ask, why, merged = _search(data, cond, keywords)
    unknown = [r for r, reasons in ask if '연차 안 적힘' in reasons or '지역 안 적힘' in reasons]
    if unknown:
        enrich(data, [data['rows'][r['id']] for r in unknown])
        good, ask, why, merged = _search(data, cond, keywords)
    return good, ask, why, merged


def _search(data, cond, keywords):
    listed = listed_companies() if cond.get('listed', '상관없음') != '상관없음' else {}
    before = list(data['rows'].values())
    rows = dedupe(before)
    good, ask, why = [], [], {}
    for r in rows:
        verdict, reasons = judge(r, cond, keywords, listed)
        if verdict == '제외':
            name = reasons[0].split(':')[0]
            why[name] = why.get(name, 0) + 1
        else:
            (good if verdict == '맞음' else ask).append((r, reasons))
    # 모르는 것이 적은 공고, 새로 올라온 공고, 마감이 빠른 공고 순서
    order = lambda x: (len(x[1]), [-int(n) for n in x[0]['seen'].split('-')], x[0]['end'] or '9', x[0]['id'])
    return sorted(good, key=order), sorted(ask, key=order), why, len(before) - len(rows)


def brief(r):
    """목록과 공고 카드에 보일 값."""
    page, tag, _ = r['url'].partition('#')  # 꼬리표가 붙은 것은 공고마다 주소가 없는 사이트다
    dated = r['end'][:2] == '20'
    days = (date.fromisoformat(r['end'][:10]) - date.today()).days if dated else None
    far = dated and days > 300  # 몇 년 뒤 날짜는 연도까지 적고 남은 날은 세지 않는다
    return {'id': r['id'], 'company': re.sub(r'\(주\)|㈜|주식회사', '', r['company']).strip(), 'title': r['title'][:70], 'level': experience(r)[:22] or '경력 모름',
            'place': ', '.join(region(r['loc']) or region(r.get('body_loc'))) or r['loc'][:15] or '지역 모름',
            'type': contract_type(r), 'end': r['end'][0 if far else 5:10].replace('-', '/') + ' 마감' if dated else r['end'] or '마감 모름',
            'days': None if far else days, 'paste': bool(r.get('paste')), 'size': size_of(r) or '규모 모름', 'url': page, 'list': bool(tag)}


def line(r, reasons=()):
    b = brief(r)
    parts = [b[k] for k in ('id', 'company', 'title', 'level', 'place', 'end', 'size')]
    parts += ['+'.join(reasons)] if reasons else []
    parts += ['{}과 같은 공고일 수 있음'.format(r['maybe'])] if r.get('maybe') else []
    parts += [r['note']] if r.get('note') else []
    return ' | '.join(parts + [b['url'] + (' (목록 화면. 제목으로 찾기)' if b['list'] else '')])


def find(data, company, title):
    """회사명과 제목 한 줄로 원래 공고 찾기. (점수, 공고) 높은 순."""
    want, words = company_key(company), [w for w in re.split(r'[^가-힣A-Za-z0-9]+', NOISE.sub(' ', title)) if len(w) > 1]
    out = []
    for r in data['rows'].values():
        name = company_key(r['company'])
        if len(want) < 2 or not (want in name or name in want or want in core.flat(r['title'])):
            continue
        text = core.flat(r['title'] + ' ' + r['duties'])
        hit = sum(core.flat(w) in text for w in words) / len(words) if words else 0
        near = SequenceMatcher(None, core.flat(NOISE.sub('', title)), core_title(r)).ratio()
        out.append((round(max(hit, near), 2), r))
    return sorted(out, key=lambda x: (-x[0], x[1]['id']))


def remember(word, cond):
    """약관이 자동 수집을 막는 경력직 플랫폼. 여기에만 올리는 회사가 있어 이용자가 직접 보게 한다."""
    return [] if (cond or {}).get('kind') == '신입' else ['리멤버 https://career.rememberapp.co.kr/job/postings (열어서 "{}" 검색. 여기에만 올린 경력 공고가 있다)'.format(word)]


def shortcuts(word):
    q = quote(word)
    return ['사람인 https://www.saramin.co.kr/zf_user/search?searchword=' + q, '잡코리아 https://www.jobkorea.co.kr/Search/?stext=' + q,
            '링크드인 https://www.linkedin.com/jobs/search/?location=South%20Korea&keywords=' + q]


def watch_item(url, company):
    """관심 회사 채용 주소. 아는 채용 시스템이면 자동으로 읽고, 아니면 바로가기로만 둔다."""
    parts = urlsplit(url if '//' in url else 'https://' + url)
    host = (parts.hostname or '').lower()
    if parts.scheme not in ('http', 'https') or not sources.public_host(host):
        raise ValueError('열 수 있는 인터넷 주소가 아니다')
    web = Web()
    fn = sources.system_for(host) or sources.detect(web, host)
    if not fn:
        return None
    rows = fn(host, company)(web)
    return {'company': company, 'host': host, 'kind': fn.__name__, 'count': len(rows)}


def main():
    """정기 수집(크론)용. AI를 쓰지 않는다."""
    data = core.load()
    cond = data['conditions'] or {}
    result = collect(data['watch'], data.get('keywords') or ([cond['role']] if cond.get('role') else []), force=True, budget=240)
    bad = {k: v['error'] for k, v in result['sources'].items() if v['error']}
    today = date.today().isoformat()
    print('공고 {}건, 오늘 처음 본 공고 {}건, 출처 {}곳, 실패 {}곳'.format(
        len(result['rows']), sum(r['seen'] == today for r in result['rows'].values()), len(result['sources']), len(bad)))
    for name, why in bad.items():
        print('- {}: {}'.format(name, why))
    raise SystemExit(0 if result['rows'] else 1)


if __name__ == '__main__':
    main()
