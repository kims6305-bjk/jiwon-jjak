"""채용공고 출처. 공개 목록만 읽고, robots.txt가 막거나 접속을 거절하면 멈춘다. AI를 부르지 않는다."""
import base64
import html
import http.cookiejar
import io
import ipaddress
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

AGENT = 'Jiwonjjak'
UA = 'Mozilla/5.0 (compatible; Jiwonjjak; personal job search; +https://github.com/kims6305-bjk/jiwon-jjak)'
LIMIT = 12 * 1024 * 1024
# 약관이 사이트에서 얻은 정보의 복제를 막는 곳. 목록과 링크만 보여주고 공고 전문은 AI에 넣지 않는다(2026-12-24 확인)
LIST_ONLY = {'careers.mobis.com', 'www.hanwhain.com'}
# 이용자가 링크를 줘도 읽지 않는 곳. 취업 포털과 커뮤니티는 약관이나 로그인 때문에 붙여넣기로 받는다
CLOSED = re.compile(r'(?:^|\.)(?:saramin\.co\.kr|jobkorea\.co\.kr|albamon\.com|alba\.co\.kr|incruit\.com|catch\.co\.kr|wanted\.co\.kr|jumpit\.co\.kr|rallit\.com|'
                    r'rememberapp\.co\.kr|rocketpunch\.com|jobplanet\.co\.kr|teamblind\.com|linkedin\.com|indeed\.com|naver\.com|daum\.net|jasoseol\.com|linkareer\.com|ninehire\.site)$')
OPEN = {'recruit.navercorp.com'}
GAP = 0.4  # 같은 사이트에 다시 요청하기까지 쉬는 시간(초)
GAPS = {'api-recruiter.recruiter.co.kr': 0.2}  # 회사 80여 곳이 한 주소를 같이 쓴다. 0.4초면 처음 수집이 제한 시간을 넘는다


class SourceError(Exception):
    """이용자에게 보여도 되는 짧은 이유. 주소의 키가 섞이지 않게 주소는 넣지 않는다."""


# ---------- 접속 ----------
def robots_rules(body):
    groups, agents, rules = [], [], []
    for line in body.splitlines():
        key, sep, value = line.split('#', 1)[0].partition(':')
        key, value = key.strip().lower(), value.strip()
        if key == 'user-agent':
            if rules:
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(value.lower())
        elif sep and key in ('allow', 'disallow') and agents:
            rules.append((key == 'allow', value))
    groups.append((agents, rules))
    mine = [r for a, r in groups if AGENT.lower() in a] or [r for a, r in groups if '*' in a]
    return [rule for rules in mine for rule in rules if rule[1]]


def reference_only(body):
    """robots.txt의 Content-Signal이 인용·링크까지만 허락하거나 AI에 넣는 것을 막는가."""
    signals = ' '.join(re.findall(r'(?im)^\s*content-signal\s*:(.*)$', body)).replace(' ', '').lower()
    return bool(re.search(r'\buse=(?:reference|immediate)\b|\bai-input=no\b', signals))


def robots_allow(rules, url):
    parts = urlsplit(url)
    path = (parts.path or '/') + ('?' + parts.query if parts.query else '')
    hits = []
    for allow, rule in rules:
        pattern = re.escape(rule.rstrip('$')).replace(r'\*', '.*') + ('$' if rule.endswith('$') else '')
        if re.match(pattern, path):
            hits.append((len(rule), allow))
    return max(hits)[1] if hits else True


def public_host(host):
    """이용자나 AI가 준 주소로 내부망을 열지 않게 한다."""
    try:
        return all(ipaddress.ip_address(i[4][0]).is_global for i in socket.getaddrinfo(host, 443))
    except (OSError, ValueError):
        return False


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme not in ('http', 'https') or not public_host(urlsplit(newurl).hostname or ''):
            raise SourceError('허용되지 않는 주소로 넘어감')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Web:
    def __init__(self):
        self.rules, self.last, self.reference = {}, {}, set()
        self.locks = defaultdict(threading.Lock)
        self.guard = threading.Lock()
        self.opener = urllib.request.build_opener(_Redirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def _open(self, url, data=None, headers=None):
        host = urlsplit(url).netloc
        with self.guard:
            lock = self.locks[host]
        with lock:
            time.sleep(max(0, self.last.get(host, 0) + GAPS.get(host, GAP) - time.monotonic()))
            try:
                request = urllib.request.Request(url, data, {'User-Agent': UA, 'Accept': 'application/json, text/html, */*',
                                                             'Accept-Language': 'ko-KR,ko;q=0.9', **(headers or {})})
                with self.opener.open(request, timeout=20) as response:
                    raw = response.read(LIMIT + 1)
                    if len(raw) > LIMIT:
                        raise SourceError('응답이 너무 큼')
                    charset = response.headers.get_content_charset()
            except urllib.error.HTTPError as exc:
                raise SourceError('HTTP {}'.format(exc.code)) from None
            except (OSError, ValueError) as exc:
                raise SourceError('접속 실패({})'.format(type(getattr(exc, 'reason', exc)).__name__)) from None
            finally:
                self.last[host] = time.monotonic()
        for name in (charset, 'utf-8', 'cp949'):
            try:
                return raw.decode(name)
            except (LookupError, UnicodeDecodeError, TypeError):
                continue
        return raw.decode('utf-8', 'replace')

    def get(self, url, body=None, form=None, headers=None, robots=True):
        parts = urlsplit(url)
        if parts.scheme != 'https' and parts.scheme != 'http' or not parts.hostname or parts.username:
            raise SourceError('주소 형식이 맞지 않음')
        if robots:
            root = '{}://{}'.format(parts.scheme, parts.netloc)
            if root not in self.rules:
                try:
                    text = self._open(root + '/robots.txt')
                    if reference_only(text):
                        self.reference.add(root)
                    self.rules[root] = [] if re.search(r'<(html|!doctype)', text[:500], re.I) else robots_rules(text)
                except SourceError as exc:  # 4xx는 규칙 없음, 그 밖의 실패는 확인 못 함으로 보고 멈춘다
                    if not str(exc).startswith('HTTP 4'):
                        raise SourceError('robots.txt 확인 실패') from None
                    self.rules[root] = []
            if not robots_allow(self.rules[root], url):
                raise SourceError('robots.txt가 막음')
        head = dict(headers or {})
        data = None
        if body is not None:
            data, head['Content-Type'] = json.dumps(body).encode(), 'application/json'
        elif form is not None:
            data, head['Content-Type'] = urlencode(form).encode(), 'application/x-www-form-urlencoded; charset=UTF-8'
        return self._open(url, data, head)

    def list_only(self, url):
        """공고 전문을 AI에 넣지 않는 곳인가. 확인하지 못하면 넣지 않는다."""
        parts = urlsplit(url)
        host = (parts.hostname or '').lower()
        if host in LIST_ONLY or host not in OPEN and CLOSED.search(host):
            return True
        root = '{}://{}'.format(parts.scheme, parts.netloc)
        if root in self.reference:
            return True
        if root not in self.rules:
            try:
                self.get(url)
            except SourceError:
                return root not in self.rules
        return root in self.reference

    def json(self, *args, **kwargs):
        try:
            return json.loads(self.get(*args, **kwargs))
        except ValueError:
            raise SourceError('목록 형식이 바뀜') from None


# ---------- 값 정리 ----------
def text_of(markup, lines=False):
    t = re.sub(r'(?is)<(script|style|noscript|template|head)\b.*?</\1>|<!--.*?-->', ' ', str(markup or ''))
    t = re.sub(r'(?i)<br\s*/?>|</(p|div|li|tr|h\d|dd|dt|section|ul|table)>', '\n', t)
    t = html.unescape(html.unescape(re.sub(r'<[^>]+>', ' ', t))).replace('\xa0', ' ').replace('\u200b', '')
    if lines:
        return '\n'.join(x for x in (' '.join(line.split()) for line in t.splitlines()) if x)
    return ' '.join(t.split())


def day(value):
    """마감일을 'YYYY-MM-DD', '상시', '' 가운데 하나로. 여러 날짜가 있으면 마지막 것."""
    value = str(value or '')
    found = re.findall(r'(?<!\d)(20\d\d)\s*[.\-/년]?\s*(\d{1,2})\s*[.\-/월]?\s*(\d{1,2})(?!\d{3})', value)
    if found:
        year, month, date = map(int, found[-1])
        if year >= 2090:
            return '상시'
        if 1 <= month <= 12 and 1 <= date <= 31:
            return '{:04d}-{:02d}-{:02d}'.format(year, month, date)
    return '상시' if re.search(r'상시|채용\s*시|충원', value) else ''


def row(company, title, url, exp='', loc='', end='', duties='', body='', type=''):
    clean = lambda v: ' '.join(html.unescape(str(v or '')).split())
    return {'company': clean(company), 'title': clean(title), 'url': url, 'exp': clean(exp), 'loc': clean(loc),
            'end': day(end), 'duties': clean(duties)[:300], 'body': body, 'type': clean(type)}


def pages(fetch, limit=30):
    """fetch(n) → (행, 다음 있음). 끝까지 넘긴다."""
    out = []
    for number in range(limit):
        rows, more = fetch(number)
        out += rows
        if not rows or not more:
            return out
    return out


# ---------- 여러 회사가 같이 쓰는 채용 시스템 ----------
CAREER = {'NEW': '신입', 'NEWCOMER': '신입', 'CAREER': '경력', 'ANY': '경력무관', 'NONE': '', 'NEW_CAREER': '신입/경력',
          'NOT_MATTER': '경력무관', 'EXPERIENCED': '경력', 'IRRELEVANT': '경력무관', 'INTERN': '인턴'}


def years(kind, low, high):
    kind = CAREER.get(str(kind or '').upper(), '')
    if kind == '경력' and low:
        return '경력 {}~{}년'.format(low, high) if high else '경력 {}년 이상'.format(low)
    return '경력 {}년 이하'.format(high) if kind == '경력' and high else kind


def label_of(text, kind=''):
    """(경력, 고용형태). 회사가 마음대로 쓰는 분류 칸이라 계열사나 부서 이름도 온다. 뜻이 분명할 때만 쓴다."""
    text = text or ''
    return (text if re.search(r'신입|경력|무관|인턴', text) else CAREER.get(kind, '')), (text if re.search(r'정규|계약|일용|파견|기간제|촉탁|임시', text) else '')


def recruiter(host, company):
    api = 'https://api-recruiter.recruiter.co.kr/position/'

    def fetch(web):
        def page(n):
            d = web.json(api + 'v1/jobflex', {
                'pageableRq': {'page': n + 1, 'size': 100, 'sort': ['CREATED_DATE_TIME']},
                'filter': dict({k: [] for k in ('tagSnList', 'jobGroupSnList', 'careerTypeList', 'regionSnList', 'submissionStatusList',
                                                'openStatusList', 'resumeLanguageTypeList')}, keyword='')},
                headers={'prefix': host})
            rows = []
            for x in d['list']:
                if x.get('submissionStatus') == 'IN_SUBMISSION':
                    tags = [t['tagName'] for t in x.get('tagList') or []]
                    exp, kind = label_of(x.get('classificationCode'), x.get('careerType'))
                    rows.append(row(company, x['title'], 'https://{}/career/jobs/{}'.format(host, x['positionSn']),
                                    exp,
                                    ' '.join(t for t in tags if region(t)), x.get('endDateTime') or '상시', ' '.join(tags), type=kind))
            return rows, d['pagination']['totalPages'] > n + 1
        # 진행 중 공고가 없는 쪽이 있어도 끝까지 넘긴다
        out, n = [], 0
        while True:
            try:
                rows, more = page(n)
            except SourceError as exc:
                if n == 0 and str(exc) == 'HTTP 400':  # 예전 화면을 쓰는 회사
                    return recruiter_old(web, host, company)
                raise
            out += rows
            n += 1
            if not more or n >= 30:
                return out
    return fetch


def recruiter_old(web, host, company):
    d = web.json('https://{}/app/jobnotice/list.json'.format(host), form={
        'recruitClassSn': '', 'recruitClassName': '', 'jobnoticeStateCode': '10', 'pageSize': '50', 'currentPage': '1'},
        headers={'X-Requested-With': 'XMLHttpRequest'})
    out = []
    for x in d['list']:
        if x.get('receiptState') == '접수중':
            end = (x.get('applyEndDate') or {}).get('time')
            exp, kind = label_of(x.get('recruitClassName'))
            out.append(row(company, x['jobnoticeName'], 'https://{}/app/jobnotice/view?systemKindCode={}&jobnoticeSn={}'.format(host, x['systemKindCode'], x['jobnoticeSn']),
                           exp, '', datetime.fromtimestamp(end / 1000).strftime('%Y-%m-%d') if end else '상시', x.get('recruitClassName'), type=kind))
    return out


def next_data(page):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        raise SourceError('목록 형식이 바뀜')
    return json.loads(m[1])['props']['pageProps']


def _greeting_queries(page):
    return {str(q['queryKey'][0]) + ('.' + str(q['queryKey'][1]) if len(q['queryKey']) > 1 else ''): q['state'].get('data')
            for q in (next_data(page).get('dehydratedState') or {}).get('queries', [])}


HIRE = {'FULL_TIME': '정규직', 'CONTRACT': '계약직', 'INTERN': '인턴', 'DISPATCH': '파견'}


def greeting(host, company):
    def fetch(web):
        root = 'https://' + host
        page = web.get(root + '/')
        found = _greeting_queries(page).get('openings')
        # 첫 화면이 회사 소개인 곳은 메뉴에 있는 쪽을 차례로 본다
        paths = dict.fromkeys(re.findall(r'"path":"([\w-]{1,40})"', page) + re.findall(r'href="/ko/([\w-]{1,40})"', page) + ['guide', 'apply', 'recruit', 'job'])
        for path in list(paths)[:12]:
            if found is not None:
                break
            try:
                found = _greeting_queries(web.get('{}/ko/{}'.format(root, path))).get('openings')
            except SourceError:
                continue
        if found is None:
            raise SourceError('공고 목록을 찾지 못함')
        out = []
        for x in found:
            spots = (x.get('openingJobPosition') or {}).get('openingJobPositions') or [{}]
            career = [s.get('jobPositionCareer') or {} for s in spots]
            place = ' '.join(dict.fromkeys((s.get('workspacePlace') or {}).get('place') or (s.get('workspacePlace') or {}).get('location') or '' for s in spots))
            duty = ' '.join(dict.fromkeys((s.get(k) or {}).get(n) or '' for s in spots for k, n in (('workspaceOccupation', 'occupation'), ('workspaceJob', 'job'))))
            exp = dict.fromkeys(years(c.get('careerType'), c.get('careerFrom'), c.get('careerTo')) for c in career)
            # 그룹사가 한 사이트를 같이 쓰면 회사명이 공고마다 다르다
            name = (x.get('group') or {}).get('name') or company
            if re.search(r'career|채용|talent|recruit', name, re.I) or name.lower() == host.split('.')[0]:  # 회사명이 아니라 사이트 이름
                name = company
            out.append(row(name if len(name) > 1 else company, x['title'], '{}/ko/o/{}'.format(root, x['openingId']), ' / '.join(filter(None, exp)),
                           place, x.get('dueDate') or '상시', duty,
                           type=' / '.join(dict.fromkeys(next((v for k, v in HIRE.items() if k in ((s.get('jobPositionEmployment') or {}).get('employmentType') or '')), '') for s in spots)).strip(' /')))
        return out
    return fetch


def _careerlink_rows(web, host):
    co = next_data(web.get('https://' + host + '/jobs'))['middlewareData']['companyDataFromSubdomain']['coInf']['coNo']
    return web.json('https://api.inhr.co.kr/v1/recruit/jd/list', {'coNo': co})['data']['rcrtList']


def careerlink(host, company):
    def fetch(web):
        out = []
        for x in _careerlink_rows(web, host):
            if x.get('rcrtStatGbcd') != '02':  # 02가 접수 중, 03은 마감
                continue
            kind = x.get('carrTypeGbcdNm') or ''
            out.append(row(company, x['rcrtNm'], 'https://{}/jobs/{}'.format(host, x['rcrtNo']),
                           years('CAREER', x.get('minAnct'), x.get('maxAnct')) if kind == '경력' else kind.replace(' ', ''), x.get('etcInf1') if region(x.get('etcInf1')) else '',
                           x.get('rcrtAcptEndDtm') or '상시', ' '.join(j.get('jobNmPath') or '' for j in x.get('rcrtJobInfList') or [])))
        return out
    return fetch


BOARD_HOSTS = {'toss.im': 'tosscareers', 'careers.daangn.com': 'daangn', 'www.coupang.jobs': 'coupang'}


def greenhouse(board, company, link=''):
    """그린하우스의 공개 채용 API. 회사가 화면에서 숨긴 공고와 해외 근무 공고는 뺀다."""
    def fetch(web):
        out = []
        for x in web.json('https://boards-api.greenhouse.io/v1/boards/{}/jobs'.format(board))['jobs']:
            meta = {m['name']: m['value'] for m in x.get('metadata') or []}
            pick = lambda word: next((v for k, v in meta.items() if word in k and isinstance(v, str)), '')
            place = (x.get('location') or {}).get('name') or ''
            if not (region(place) or re.search(r'korea|pangyo', place, re.I)) or any('미노출' in k and v is True for k, v in meta.items()):
                continue
            kind = pick('Prior Experience') or ('인턴' if re.search(r'인턴|\bintern', pick('Employment') + ' ' + x['title'], re.I) else '')
            out.append(row(pick('소속 자회사') or company, x['title'], link.format(x['id']) if link else x['absolute_url'], kind, place,
                           x.get('application_deadline') or pick('Valid Through') or pick('클로징 일자') or '상시', pick('중분류'), type=pick('Employment')))
        return out
    return fetch


SYSTEMS = {'.recruiter.co.kr': recruiter, '.greetinghr.com': greeting, '.careerlink.kr': careerlink}


# 같은 시스템을 자기 주소로 쓰는 회사
OWN = {'recruit-hanwhaocean.com': greeting, 'recruit.smentertainment.com': greeting, 'careers.smcultureandcontents.com': greeting,
       'recruit.kakaogames.com': greeting, 'careers.kakaoenterprise.com': greeting,
       'career.hyundaicapital.com': careerlink, 'careers.hybecorp.com': greeting, 'career.com2us.com': greeting, 'careers.sangmidang.co.kr': greeting}


def system_for(host):
    return OWN.get(host) or next((fn for tail, fn in SYSTEMS.items() if host.endswith(tail)), None)


def detect(web, host):
    """주소만으로 모르는 회사 사이트가 아는 채용 시스템을 쓰는지 첫 화면에서 확인한다."""
    page = web.get('https://' + host + '/')
    return greeting if '"publicCareer"' in page else None


# ---------- 그룹 사이트 ----------
def sk(web):
    d = web.json('https://www.skcareers.com/Recruit/GetRecruitList', form={
        'sort': '2', 'searchText': '', 'corpCode': '', 'jobRole': '', 'recruitType': '', 'workingType': '', 'workingRegion': ''},
        headers={'X-Requested-With': 'XMLHttpRequest', 'Referer': 'https://www.skcareers.com/Recruit', 'Cookie': 'language=ko'})
    return [row(x['corpName'], x['title'], 'https://www.skcareers.com/Recruit/Detail/' + x['noticeID'], x.get('recruitType'),
                x.get('workingArea'), x.get('end') or '상시', x.get('jobRole'), type={'정규': '정규직', '계약': '계약직'}.get(x.get('workingType'), x.get('workingType'))) for x in d['list']]


def samsung(web):
    def page(n):
        t = web.get('https://www.samsungcareers.com/hr/list.data', form={
            'currentPageNo': n + 1, 'intNo': 0, 'strVal': '', 'strTxt': '', 'strKey': '', 'strOrderBy': '', 'strEntity': ''},
            headers={'X-Requested-With': 'XMLHttpRequest'})
        rows = []
        for item in re.split(r'<li>', t)[1:]:
            get = lambda p: text_of(m[1]) if (m := re.search(p, item, re.S)) else ''
            no = re.search(r'<a [^>]*data-value="([\d,]+)"', item)
            if no and get(r'<h3 class="title">(.*?)</h3>'):
                rows.append(row(get(r'<p class="company">(.*?)</p>'), get(r'<h3 class="title">(.*?)</h3>'),
                                'https://www.samsungcareers.com/hr/?no=' + no[1].replace(',', ''), get(r'<p class="info">\s*<span>(.*?)</span>'),
                                '', get(r'<span class="period">(.*?)</span>'), ' '.join(map(text_of, re.findall(r'<span class="flag grey">(.*?)</span>', item)))))
        return rows, True
    seen, out = set(), []
    for n in range(10):  # 마지막 쪽을 넘기면 같은 목록이나 빈 목록이 온다
        rows = [r for r in page(n)[0] if r['url'] not in seen]
        if not rows:
            return out
        seen |= {r['url'] for r in rows}
        out += rows
    return out


def hyundai(web):
    def page(n):
        d = web.json('https://talent.hyundai.com/api/rec/AP-HM-FO-02700?hgrCd=1&lang=ko&page={}&pageblock=50&searchFieldList=&searchOccupList='
                     '&searchPlaceList=&searchSectorList=&searchText=&jdSec=&srcOrd='.format(n + 1))['data']
        return [row('현대자동차', x['recuNoticeNm'], 'https://talent.hyundai.com/apply/applyView.hc?recuYy={recuYy}&recuType={recuType}&recuCls={recuCls}'.format(**x),
                    x.get('channelCodeNm'), x.get('workPlaceCodeNm'), x.get('applyEndDt') or '상시', ' '.join(str(x.get(k) or '') for k in ('secCodeNm', 'fldCodeNm')))
                for x in d['list']], (n + 1) * 50 < d['listCnt']
    return pages(page)


def mobis(web):
    out = []
    for no, card in re.findall(r'<a href="/jobs-view\?seq=(\d+)" class="job-item">(.*?)</a>', web.get('https://careers.mobis.com/jobs'), re.S):
        get = lambda c: text_of(m[1]) if (m := re.search(r'<p class="' + c + r'">(.*?)</p>', card, re.S)) else ''
        info = re.search(r'<div class="info-wrap02">(.*?)</div>', card, re.S)
        out.append(row('현대모비스', '{} {}'.format(get('integrated'), get('tit')), 'https://careers.mobis.com/jobs-view?seq=' + no,
                       get('career'), text_of(re.findall(r'<p>(.*?)</p>', info[1], re.S)[-1]) if info and '<p>' in info[1] else '', get('date') or '상시', text_of(info[1]) if info else ''))
    return out


def hanwha(web):
    def page(n):
        d = web.json('https://hwadm.hanwhain.com/new-backend/portal/api/rcRecruit/search-rcrt', {
            'langCd': 'ko', 'searchText': '', 'sdSeqList': None, 'rtNrcrtYn': '', 'rtCarrYn': '', 'rtIntnYn': '', 'rtPermanentWorkYn': '',
            'rtTempWorkYn': '', 'djSeqList': None, 'rjSeqList': None, 'page': n, 'size': 50})['data']
        rows = []
        for x in d['list']:
            tags = ' '.join(t['rttgNm'] for t in x.get('tagList') or [])
            rows.append(row(x['sdNm'], x['rtNm'], 'https://www.hanwhain.com/portal/apply/recruit/detail?rtSeq={}'.format(x['rtSeq']),
                            ' / '.join(k for k in ('신입', '경력', '인턴') if k in tags), tags, x.get('rtAcptEndDttm') or '상시', tags))
        return rows, d['hasNext']
    return pages(page)


def lotte(web):
    out = []
    for card in re.split(r'<div class="job-card-group">', web.get('https://recruit.lotte.co.kr/apply/announcement'))[1:]:
        get = lambda p: text_of(m[1]) if (m := re.search(p, card, re.S)) else ''
        link = re.search(r'href="(/apply/announcement/detail/\d+)"[^>]*>(.*?)</a>', card, re.S)
        if link and not re.search(r'마감$|종료', get(r'<p class="dday[^"]*">(.*?)</p>').replace('오늘마감', '')):
            out.append(row(get(r'<div class="cmp-name">(.*?)</div>'), text_of(link[2]), 'https://recruit.lotte.co.kr' + link[1],
                           ' / '.join(map(text_of, re.findall(r'ico-bage-anncmtype">(.*?)</span>', card))), '',
                           get(r'<p class="date">(.*?)</p>') or '상시'))
    return out


def hd(web):
    out = []
    today = datetime.now().strftime('%Y-%m-%d')
    for x in web.json('https://recruit.hd.com/api/v1/jobda/getRecruitNoticeList?isPost=true&LANG=KR')['data']:
        if (x.get('receiveEndDatetime') or '9999')[:10] >= today:
            for s in x.get('recruitSectorList') or [{}]:
                out.append(row(s.get('companyName') or 'HD현대', x['recruitNoticeName'], x['recruitNoticeUrl'], x.get('recruitClassName'),
                               s.get('area'), x.get('receiveEndDatetime'), ' '.join(filter(None, (s.get('job'), s.get('jobDetail'), s.get('recruitSectorName')))),
                               text_of(x.get('contents'), True)[:12000]))
    return out


def nonghyup(web):
    """지역 농·축협(1,300건 이상)을 뺀 중앙회·계열사."""
    out = []
    names = {'5': '농협중앙회', 'B': '농협경제지주', 'E': '농협하나로유통', 'A': 'NH농협금융지주', '1': 'NH농협은행', 'C': 'NH농협생명', 'D': 'NH농협손해보험', 'Z': ''}
    for code, name in names.items():
        # ponytail: 회사마다 최근 20건. 한 쪽이 10건에 2초라 전부 넘기면 1분 넘게 걸린다
        for number in (1, 2):
            lines = re.findall(r'<tr>(.*?)</tr>', web.get('https://with.nonghyup.com/jbnf/jbnfLst.do', form={'pageIndex': number, 'srcAuthDsc': code}), re.S)
            found = 0
            for line in lines:
                no, cells = re.search(r"fn_jbnfDtl\('(\d+)'\)[^>]*>(.*?)</a>", line, re.S), re.findall(r'<td[^>]*>(.*?)</td>', line, re.S)
                if no and len(cells) >= 6:
                    found += 1
                    kind, _, _, loc, unit, end = map(text_of, cells[:6])
                    out.append(row(name or unit, text_of(no[2]), 'https://with.nonghyup.com/jbnf/jbnfLst.do#' + no[1], '', loc, end, kind + ' ' + unit))
            if found < 10:
                break
    return out


def shinsegae(web):
    return [row(x['coNm'], x['pbancNm'], 'https://job.shinsegae.com/rcrut/detail/{}'.format(x['pbancBscNo']), x.get('rcrutSeNm'), '',
                x.get('rcptEndDt') or '상시', ' '.join(d.get('dutyNm') or '' for d in x.get('dutySeCd') or []))
            for x in web.json('https://job.shinsegae.com/api/rcrut')['body']]


def kt(web):
    return [row(x['company'], x['title'], x['recruitNoticeUrl'], x.get('recruitClassName'), '', x.get('receiveEndDatetime') or '상시',
                ' '.join(s.get('recruitSectorName') or '' for s in x.get('recruitSectorList') or []))
            for x in web.json('https://recruit.kt.com/api/recruit?currentPage=1&pageSize=100&isInProgress=true&isContainsContents=false')['data']]


def cj(web):
    out = []
    for x in web.json('https://recruit.cj.net/recruit/ko/recruit/recruit/searchNewGonggoList.fo')['ds_newRecruitList']:
        if x.get('zz_close_yn') != 'Y':
            path = 'detail.fo?' if str(x.get('gubun')) == '1' else 'bestDetail.fo?direct=N&'
            out.append(row(x['compnm'], x.get('many_lng_zz_title') or x.get('zz_title'),
                           'https://recruit.cj.net/recruit/ko/recruit/recruit/{}zz_jo_num={}'.format(path, x['zz_jo_num']),
                           {'A': '신입', 'B': '경력', 'C': '인턴', 'E': '신입/경력'}.get(x.get('zz_target_1'), ''), x.get('location_cd_nm'),
                           '상시' if x.get('zz_till_hire') == 'Y' else x.get('zz_end_dt_str'), x.get('job_cd_nm')))
    return out


def kakao(web):
    out = []
    for part in ('TECHNOLOGY', 'BUSINESS_SERVICES', 'DESIGN', 'STAFF'):
        def page(n):
            d = web.json('https://careers.kakao.com/public/api/job-list?skillSet=&part={}&company=ALL&keyword=&employeeType=&page={}'.format(part, n + 1))
            rows = []
            for x in d.get('jobList') or []:
                body = '\n'.join(text_of(x.get(k), True) for k in ('introduction', 'workContentDesc', 'qualification', 'jobOfferProcessDesc'))
                rows.append(row(x.get('companyName') or '카카오', x['jobOfferTitle'].replace('[공동체]', '').strip(), 'https://careers.kakao.com/jobs/' + x['realId'],
                                '인턴' if '인턴' in (x.get('employeeTypeName') or '') else '', x.get('locationName'), x.get('endDate') or '상시', x.get('jobTypeName'), body, x.get('employeeTypeName')))
            return rows, n + 1 < d.get('totalPage', 1)
        out += pages(page)
    return out


def kakaobank(web):
    def page(n):
        d = web.json('https://recruit.kakaobank.com/api/notices/search', {'pageNumber': n + 1, 'pageSize': 100})
        rows = []
        for x in d['list']:
            rows.append(row('카카오뱅크', x['recruitNoticeName'], 'https://' + x['recruitNoticeUrl'].split('//')[-1], '', '', x.get('receiveEndDatetime') or '상시',
                            x.get('recruitClassName')))
        return rows, d['paging']['totalPages'] > n + 1
    return pages(page)


def doosan(web):
    out = []
    page = web.get('https://career.doosan.com/dsp/sa/RecList.jsp')
    for no, card in re.findall(r"<a [^>]*goDetail\('(\d+)'[^>]*class=\"list-tit\">(.*?)</a>", page, re.S):
        kind = re.search(r'<span class="badge-type">(.*?)</span>', card, re.S)
        name = re.search(r'<div class="company">(.*?)<span', card, re.S)
        end = re.search(r'<div class="deadline">(.*?)</div>', card, re.S)
        out.append(row(text_of(name[1]) if name else '두산', text_of(re.search(r'<strong>(.*?)</strong>', card, re.S)[1]),
                       'https://career.doosan.com/dsp/sa/RecList.jsp#' + no, text_of(kind[1]) if kind else '', '', text_of(end[1]) if end else ''))
    return out


def naver(web, host='recruit.navercorp.com', company=''):
    out, total = [], 1
    while len(out) < total:
        d = web.json('https://{}/rcrt/loadJobList.do?firstIndex={}'.format(host, len(out)))
        total = d['totalSize']
        rows = [row(company or x['sysCompanyCdNm'], x['annoSubject'], x['jobDetailLink'], x.get('entTypeCdNm'), '', x.get('endYmd') or '상시',
                    ' '.join(filter(None, (x.get('classCdNm'), x.get('subJobCdNm'))))) for x in d['list']]
        if not rows:
            break
        out += rows
    return out


def navercloud(web):
    return naver(web, 'recruit.navercloudcorp.com', '네이버클라우드')


def ehyundai(web):
    root = 'https://recruit.ehyundai.com/recruit-info/announcement/'
    page = web.get(root + 'list.nhd')
    form = {m[1]: (re.search(r'value="([^"]*)"', m[0]) or ['', ''])[1] for m in re.finditer(r'<input[^>]*type="hidden"[^>]*name="([^"]+)"[^>]*>', page)}

    def fetch(n):
        part = web.get(root + 'selectHireAnnouncementList.nhd', form={**form, 'pageIndex': n + 1, 'applYn': 'Y', 'sortType': '01', 'searchStr': ''},
                       headers={'X-Requested-With': 'XMLHttpRequest', 'X-CSRF-TOKEN': form.get('_csrf', '')})
        rows = []
        for no, code, body in re.findall(r'class="left listView" data-hire-id="(\w+)" data-reg-co-cd="(\w+)">(.*?)</a>', part, re.S):
            get = lambda c: text_of(m[1]) if (m := re.search(r'<p class="' + c + r'\s*">(.*?)</p>', body, re.S)) else ''
            rows.append(row(get('f16b'), get('f32b'), root + 'view.nhd?hireId={}&regCoCd={}'.format(no, code), get('cate f14b'), ' '.join(region(get('f32b'))), get('date'),
                            ' '.join(re.findall(r'<span>#([^<]*)', body))))
        total = re.search(r'data-total-count="(\d+)"', part)
        return rows, bool(total) and (n + 1) * 10 < int(total[1])
    return pages(fetch)


def kolon(web):
    root = 'https://dream.kolon.com/RECRUIT_KOLON/hr/rec/recruit/'
    d = web.json(root + 'jobopen/controller/candidate/JobOpen310WebController/searchJobOpenByCandidate2018Renew.hr',
                 form={'recruit_type': '', 'unit_id': '', 'field_nm': '', 'order_by': 'CLOSE_DT', 'group_yn': 'Y'})
    return [row(re.sub(r'\(주\)', '', x['unit_nm']), x['jobopen_nm'], 
                root + 'jobopen/controller/candidate/JobOpen320WebController/view.hr?jobopen_id={}&group_yn={}'.format(x['jobopen_id'], x['group_yn']),
                '인턴' if x.get('has_intern') == '1' else {'01': '신입', '02': '경력', '03': '신입/경력'}.get(x.get('experience'), ''), ' '.join(region(x.get('field_nm'))),
                x['receive_end_dt'], x.get('field_nm')) for x in d['resultData']['list'] if x.get('receive_div_cd') != '99' and x.get('has_abroad') != '1']


def hdec(web):
    """robots.txt가 목록(/v1/apply_list)만 허락한다. 본문은 읽지 않는다."""
    return [row('현대건설', x['TITLE'], 'https://recruit.hdec.co.kr/#/Recruit/' + x['RE_NO'], x['RE_CLASS_NM'], ' '.join(region(x.get('LOC_SRC_KEYWORD'))), x['RCP_END_YMD'],
                ' '.join(html.unescape(x.get(k) or '') for k in ('RE_DTL_CLASS_NM', 'JOB_SRC_KEYWORD', 'GDS_SRC_KEYWORD')))
            for x in web.json('https://recruit.hdec.co.kr/v1/apply_list/search01?reClass=&reDtlClass=')['response'] if x['STATUS'] == '접수중']


def ourhome(web):
    out = []
    for line in re.findall(r'<tr>(.*?)</tr>', web.get('https://recruit.ourhome.co.kr/recruitlist.do'), re.S):
        no = re.search(r"goRecruitView\('(\d+)'\)", line)
        if no and '마감' not in text_of(re.search(r'<span class="lbl">(.*?)</span>', line, re.S)[1]):
            get = lambda c: text_of(m[1]) if (m := re.search(r'<span class="' + c + r'[^"]*">(.*?)</span>', line, re.S)) else ''
            out.append(row('아워홈', get('text'), 'https://recruit.ourhome.co.kr/recruitlist.do#' + no[1], get('recruit-type'), '', get('datetime') or '상시'))
    return out


# 이름, 그룹, 함수. 그룹은 공정위 공시대상기업집단 이름이고 여기 있는 회사는 대기업으로 본다
PORTALS = [('삼성 채용', '삼성', samsung), ('SK 채용', 'SK', sk), ('현대자동차', '현대자동차', hyundai),
           ('현대모비스', '현대자동차', mobis), ('한화', '한화', hanwha), ('롯데', '롯데', lotte), ('HD현대', 'HD현대', hd),
           ('농협', '농협', nonghyup), ('신세계', '신세계', shinsegae), ('KT', 'KT', kt), ('CJ', 'CJ', cj),
           ('카카오', '카카오', kakao), ('카카오뱅크', '카카오', kakaobank), ('두산', '두산', doosan), ('네이버', '네이버', naver),
           ('아워홈', '한화', ourhome), ('네이버클라우드', '네이버', navercloud), ('현대백화점그룹', '현대백화점', ehyundai), ('코오롱', '코오롱', kolon), ('현대건설', '현대자동차', hdec),
           ('토스', '토스', greenhouse('tosscareers', '토스')), ('크래프톤', '크래프톤', greenhouse('krafton', '크래프톤')),
           ('쿠팡', '쿠팡', greenhouse('coupang', '쿠팡')), ('당근', '', greenhouse('daangn', '당근', 'https://careers.daangn.com/jobs/role/{}/'))]

# 접속을 거절하거나 robots.txt가 막아서 프로그램으로 읽지 않는 곳. 주소만 알려준다
SHORTCUTS = {'LG 그룹': 'https://careers.lg.com/apply', '포스코 그룹': 'https://recruit.posco.com/', '기아': 'https://career.kia.com/apply/applyList.kc',
             'HMM': 'https://careers.hmm21.com/hmm21/page/user/recruit', '한진': 'https://hanjin.com/kor/CMS/RecruitMgr/list.do?mCode=MN052',
             'GS칼텍스': 'https://recruit.gscaltex.com/', '농심': 'https://recruit.nongshim.com/',
             # 나인하이어를 쓰는 회사. 약관이 크롤링을 금지한다
             '휴먼티에스에스': 'https://humantss.ninehire.site/', '디엑스이': 'https://mezzodxe.ninehire.site/', '콘텐츠웨이브': 'https://wavve.ninehire.site/',
             '한화비전': 'https://hanwhavision.ninehire.site/', '자이씨앤에이': 'https://xicna.ninehire.site/', '자이에스앤디': 'https://xisnd.ninehire.site/',
             '아시아나에어포트': 'https://asianaairport.ninehire.site/', '라이온하트스튜디오': 'https://lionheart.ninehire.site/', '메타보라': 'https://metaboracareer.ninehire.site/',
             '두산로보틱스': 'https://doosanrobotics.ninehire.site/', '그린카': 'https://recruit.greencar.co.kr/', '카카오페이증권': 'https://career.kakaopaysec.com/',
             '에이피알 APR': 'https://apr-careers.com/', '삼양식품': 'https://samyangroundsquare.ninehire.site/'}

# 계열사 전용 사이트. 2026-12-24 점검에서 실제로 열린 곳. "사이트=회사" 형식
AFFILIATES = {
    '삼성': 'multicampus.career.greetinghr.com=멀티캠퍼스 miracom-inc.recruiter.co.kr=미라콤아이앤씨 samoo.recruiter.co.kr=삼우종합건축사사무소 '
          'secui-recruit.recruiter.co.kr=시큐아이 score.recruiter.co.kr=에스코어',
    'SK': 'skhyeng.recruiter.co.kr=SK하이이엔지',
    '현대자동차': 'careerhyundai.recruiter.co.kr=현대카드 career.hyundaicapital.com=현대캐피탈 innocean.recruiter.co.kr=이노션 hyundai-kefico.recruiter.co.kr=현대케피코 '
              'movient.recruiter.co.kr=모비언트 motras.recruiter.co.kr=모트라스 unitushr.career.greetinghr.com=유니투스 teczen.recruiter.co.kr=테크젠 '
              'haevichi.career.greetinghr.com=해비치호텔앤드리조트 glovis.recruiter.co.kr=현대글로비스 hyundai-rotem.recruiter.co.kr=현대로템 '
              'hyundai-steelpipe.recruiter.co.kr=현대스틸파이프 hec.recruiter.co.kr=현대엔지니어링 ngv.recruiter.co.kr=현대엔지비 '
              'hyundai-mseat.recruiter.co.kr=현대엠시트 hyundai-autoever.career.greetinghr.com=현대오토에버 hyundai-wia.recruiter.co.kr=현대위아 '
              'hyundai-steel.recruiter.co.kr=현대제철 hyundai-transys.recruiter.co.kr=현대트랜시스 tranix.recruiter.co.kr=트라닉스',
    'LG': 'vivawave.career.greetinghr.com=비바웨이브',
    '한화': 'hanwhapower.career.greetinghr.com=한화파워시스템 hanwhaengine-recruit.career.greetinghr.com=한화엔진 '
          'hemcrecruit.career.greetinghr.com=한화이센셜 hwam-recruit.career.greetinghr.com=한화첨단소재 recruit-hanwhaocean.com=한화오션',
    '롯데': 'lottepnd.career.greetinghr.com=롯데물산 lotte-nestle.recruiter.co.kr=롯데네슬레코리아',
    '포스코': 'poscomobility.career.greetinghr.com=포스코모빌리티솔루션',
    '농협': 'nhqv.recruiter.co.kr=NH투자증권',
    'GS': 'gsretail.recruiter.co.kr=GS리테일 boryeonglng.career.greetinghr.com=보령LNG터미널 sangjiship.career.greetinghr.com=상지해운 '
          'e-inteco.recruiter.co.kr=인천종합에너지 gsenc.recruiter.co.kr=GS건설 '
          'gsenergy.recruiter.co.kr=GS에너지 hugel.career.greetinghr.com=휴젤 gspower.recruiter.co.kr=GS파워',
    '신세계': 'shinsegaeinc.recruiter.co.kr=신세계아이앤씨 shinsegaeproperty.recruiter.co.kr=신세계프라퍼티',
    '한진': 'koreanair.recruiter.co.kr=대한항공 airkorea.recruiter.co.kr=에어코리아 kas.recruiter.co.kr=한국공항 '
          'jinair.recruiter.co.kr=진에어 airbusan.recruiter.co.kr=에어부산 hist.recruiter.co.kr=한진정보통신',
    'KT': 'kbank.recruiter.co.kr=케이뱅크 ktishr.recruiter.co.kr=KTis',
    'LS': 'lscns.careerlink.kr=LS전선 lsmnm.recruiter.co.kr=LSMnM lsnetworks.recruiter.co.kr=LS네트웍스 e1.recruiter.co.kr=E1 lsmaterials-recruit.career.greetinghr.com=LS머트리얼즈 '
          'lsmtron.recruiter.co.kr=LS엠트론 lselectric.recruiter.co.kr=LS일렉트릭 gaoncable.recruiter.co.kr=가온전선 lse-r.career.greetinghr.com=엘에스이',
    'CJ': 'cjlrecruit.career.greetinghr.com=CJ대한통운 oliveyoung.career.greetinghr.com=CJ올리브영',
    '카카오': 'dktechin.career.greetinghr.com=디케이테크인 '
           'voithru.career.greetinghr.com=보이스루 starship-ent.career.greetinghr.com=스타쉽엔터테인먼트 '
           'recruit-smbm.career.greetinghr.com=SM브랜드마케팅 kakaomobility.career.greetinghr.com=카카오모빌리티 kidsnote.career.greetinghr.com=키즈노트 '
           'recruit.kakaogames.com=카카오게임즈 careers.kakaoenterprise.com=카카오엔터프라이즈 '
           'recruit.smentertainment.com=SM엔터테인먼트 careers.smcultureandcontents.com=SM컬처앤콘텐츠',
    '셀트리온': 'celltrionph.recruiter.co.kr=셀트리온',
    # 아래는 2026-12-25에 열어 보고 회사 이름을 확인한 곳. 신입이 많이 찾는 회사를 넓혔다
    '에쓰오일': 's-oil.recruiter.co.kr=에쓰오일',
    'LX': 'lx.recruiter.co.kr=LX',
    'DL': 'dlenc.recruiter.co.kr=DL이앤씨',
    'DB': 'dbgroup.recruiter.co.kr=DB',
    '효성': 'hyosung.recruiter.co.kr=효성',
    '한국앤컴퍼니그룹': 'hankooktire.recruiter.co.kr=한국타이어앤테크놀로지',
    'KCC': 'kcc.recruiter.co.kr=KCC',
    'KT&G': 'ktng.recruiter.co.kr=KT&G kgc.recruiter.co.kr=정관장',
    '세아': 'seah.recruiter.co.kr=세아베스틸',
    '태광': 'taekwang.recruiter.co.kr=태광',
    '영풍': 'koreazinc.recruiter.co.kr=고려아연',
    '애경': 'jejuair.recruiter.co.kr=제주항공',
    '하이브': 'careers.hybecorp.com=하이브',
    '한국콜마': 'kolmar.recruiter.co.kr=한국콜마',
    '오리온': 'orion.recruiter.co.kr=오리온',
    # 공시대상기업집단이 아닌 회사는 규모를 적지 않는다
    '': 'kbstar.careerlink.kr=KB국민은행 shinhan.recruiter.co.kr=신한은행 hanabank.recruiter.co.kr=하나은행 busanbank.recruiter.co.kr=부산은행 jbbank.recruiter.co.kr=전북은행 '
        'kbsec.recruiter.co.kr=KB증권 kbinsure.recruiter.co.kr=KB손해보험 meritz.recruiter.co.kr=메리츠 '
        'careers.sangmidang.co.kr=상미당홀딩스 maeil.recruiter.co.kr=매일유업 pulmuone.career.greetinghr.com=풀무원 cosmax.recruiter.co.kr=코스맥스 '
        'yuhan.recruiter.co.kr=유한양행 hanmi.recruiter.co.kr=한미약품 daewoong.recruiter.co.kr=대웅제약 ckd.recruiter.co.kr=종근당 seegene.recruiter.co.kr=씨젠 '
        'nexentire.recruiter.co.kr=넥센타이어 kumhotire.recruiter.co.kr=금호타이어 sebang.recruiter.co.kr=세방 hmglobal.recruiter.co.kr=한미글로벌 '
        'tel.recruiter.co.kr=도쿄일렉트론코리아 ahnlab.recruiter.co.kr=안랩 career.com2us.com=컴투스 musinsa.career.greetinghr.com=무신사 '
        'kurly.career.greetinghr.com=컬리 zigbang.career.greetinghr.com=직방',
}


def site_sources():
    out = list(PORTALS)
    for group, sites in AFFILIATES.items():
        for item in re.findall(r'(\S+?)=(.+?)(?=\s+\S+=|$)', sites):
            out.append((item[1], group, system_for(item[0])(item[0], item[1])))
    return out


# ---------- 공식 API (이용자 키) ----------
def _encoded(key):
    return key if '%' in key else quote(key, safe='')


def public_api(web, url):
    try:
        return web.get(url, robots=False)
    except SourceError as exc:
        raise SourceError('공공데이터포털에서 활용신청이 필요함' if str(exc) in ('HTTP 401', 'HTTP 403') else str(exc)) from None


def alio(key):
    """공공기관 채용정보(data.go.kr 15125273)."""
    def fetch(web):
        def page(n):
            d = public_api(web, 'https://apis.data.go.kr/1051000/recruitment/list?serviceKey={}&resultType=json&numOfRows=100&pageNo={}&ongoingYn=Y'.format(
                _encoded(key), n + 1))
            d = json.loads(d)
            if d.get('resultCode') != 200:
                raise SourceError('API 오류 {}'.format(d.get('resultCode')))
            rows = []
            for x in d.get('result') or []:
                body = '\n'.join('[{}]\n{}'.format(label, text_of(x.get(k), True)) for label, k in (
                    ('지원 자격', 'aplyQlfcCn'), ('우대', 'prefCn'), ('전형', 'scrnprcdrMthdExpln')) if x.get(k))
                rows.append(row(x['instNm'], x['recrutPbancTtl'], 'https://job.alio.go.kr/recruitview.do?idx={}'.format(x['recrutPblntSn']),  # srcUrl은 기관 첫 화면이라 여러 공고가 겹친다
                                (x.get('recrutSeNm') or '').replace('+', '/'), x.get('workRgnNmLst'), x.get('pbancEndYmd'), x.get('ncsCdNmLst'), body, x.get('hireTypeNmLst')))
            return rows, (n + 1) * 100 < d.get('totalCount', 0)
        return pages(page)
    return fetch


AREA = {'11': '서울', '26': '부산', '27': '대구', '28': '인천', '29': '광주광역시', '30': '대전', '31': '울산', '36': '세종', '41': '경기', '42': '강원', '51': '강원',
        '43': '충북', '44': '충남', '45': '전북', '52': '전북', '46': '전남', '47': '경북', '48': '경남', '50': '제주'}
PUBLIC_KIND = {'e01': '공개경쟁채용', 'e02': '경력경쟁채용', 'e03': '계약직', 'e04': '행정지원인력', 'e06': '공모직위', 'e07': '전입공모'}


def narailter(key):
    """나라일터(data.go.kr 15156780)."""
    def fetch(web):
        # 오래된 것부터 준다. ponytail: 60일보다 먼저 올라온 공고는 빠진다, 필요하면 since를 늘린다
        since = (datetime.now() - timedelta(days=60)).strftime('%Y-%m-%d')

        def page(n):
            t = public_api(web, 'https://apis.data.go.kr/1760000/PblJobService/getList?serviceKey={}&numOfRows=1000&pageNo={}&Begin_de={}'.format(_encoded(key), n + 1, since))
            try:
                root = ET.fromstring(t)
            except ET.ParseError:
                raise SourceError('API 응답 형식 오류') from None
            if root.findtext('.//resultCode') not in ('00', '0', '200'):
                raise SourceError('API 오류 {}'.format(root.findtext('.//resultCode') or root.findtext('.//returnReasonCode')))
            get = lambda x, k: x.findtext(k) or ''
            items = root.findall('.//items/item')
            rows = []
            for x in items:
                kind = next((get(x, k) for k in ('type01', 'type02') if get(x, k) in PUBLIC_KIND), '')  # 설명서와 실제 응답의 칸이 서로 바뀌어 있다
                area = ' '.join(dict.fromkeys(AREA[c[:2]] for c in get(x, 'areacode').split(',') if c[:2] in AREA))
                rows.append(row(get(x, 'insttname'), get(x, 'title'), 'https://www.gojobs.go.kr/apmView.do?empmnsn=' + get(x, 'idx'),
                                '경력' if kind == 'e02' else '', area, get(x, 'enddate'), PUBLIC_KIND.get(kind, ''), type='계약직' if kind == 'e03' else ''))
            return rows, (n + 1) * 1000 < int(root.findtext('.//totalCount') or 0)
        today = datetime.now().strftime('%Y-%m-%d')
        return [r for r in pages(page) if r['end'] >= today]  # 장마다 거르면 마감된 것만 있는 장에서 멈춘다
    return fetch


def saramin(key, keywords, stock=''):
    """사람인 채용공고 API. 하루 500회라서 이용자가 찾는 직무만 묻는다."""
    def fetch(web):
        out = []
        for word in keywords:
            url = 'https://oapi.saramin.co.kr/job-search?' + urlencode({
                'access-key': key, 'keywords': word, 'count': 110, 'fields': 'expiration-date', 'sr': 'directhire', **({'stock': stock} if stock else {})})
            d = web.json(url, robots=False)
            if 'jobs' not in d:
                raise SourceError('API 오류 {}'.format(d.get('code')))
            for x in d['jobs'].get('job') or []:
                if str(x.get('active')) != '1':
                    continue
                p = x['position']
                level = p.get('experience-level') or {}
                closing = str((x.get('close-type') or {}).get('code'))
                end = datetime.fromtimestamp(int(x['expiration-timestamp'])).strftime('%Y-%m-%d') if closing == '1' else '상시'
                # 표준 주소의 추적용 꼬리표를 떼면 같은 공고끼리 맞춰진다
                number = parse_qs(urlsplit(x['url']).query).get('rec_idx', [x['id']])[0]
                name = lambda k: (p.get(k) or {}).get('name') or ''
                out.append(row(x['company']['detail']['name'], p['title'], 'https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx=' + str(number),
                               level.get('name'), name('location').replace('&gt;', '>'), end, ' '.join((name('job-code'), x.get('keyword') or '')), type=name('job-type')))
        return out
    return fetch


# ---------- 공고 본문 ----------
def posting_of(web, item):
    """고른 공고 하나의 (본문, 그림 주소들). 그림으로만 된 공고가 많아 그림도 같이 돌려준다."""
    if len(item.get('body') or '') >= 200:
        return item['body'], []
    url, host = item['url'], urlsplit(item['url']).netloc
    if '#' in url or host.endswith('saramin.co.kr') or host == 'talent.hyundai.com':  # 목록만 열어 주는 곳
        return item.get('body') or '', []
    m = re.match(r'https://([\w-]+\.recruiter\.co\.kr)/career/jobs/(\d+)', url)
    if m:
        raw = web.json('https://api-recruiter.recruiter.co.kr/position/v2/jobflex/' + m[2], headers={'prefix': m[1]}).get('jobDescription')
        return text_of(raw, True), _pictures(raw)
    no = re.search(r'gh_jid=(\d+)|/jobs/(?:role/)?(\d+)', url)
    board = BOARD_HOSTS.get(host) or (m[1] if (m := re.match(r'https://job-boards\.greenhouse\.io/(\w+)/', url)) else '')
    if board and no:
        d = web.json('https://boards-api.greenhouse.io/v1/boards/{}/jobs/{}'.format(board, no[1] or no[2]))
        raw = html.unescape(d.get('content') or '')
        own = next((m['value'] for m in d.get('metadata') or [] if 'Job Description' in m['name'] and isinstance(m['value'], str)), '')  # 토스는 본문을 여기에 적는다
        return max(text_of(raw, True), own, key=len), _pictures(raw)
    if system_for(host) is careerlink:
        raw = next((x.get('rcrtCntn') for x in _careerlink_rows(web, host) if x['rcrtNo'] == url.rsplit('/', 1)[1]), '')
        return text_of(raw, True), _pictures(raw)
    if host == 'job.shinsegae.com':
        d = web.json('https://job.shinsegae.com/api/rcrut/' + url.rsplit('/', 1)[1])['body']
        raw = '<br>'.join(d.get(k) or '' for k in ('dutyInfoCn', 'sprtGdCn', 'rcrutStepCn'))
        return text_of(raw, True), _pictures(raw)
    if host == 'www.hanwhain.com':
        d = web.json('https://hwadm.hanwhain.com/new-backend/portal/api/rcRecruit/get-rcrt', {
            'rtSeq': int(url.rsplit('=', 1)[1]), 'hidnKey': None, 'langCd': 'ko'})
        return prose(d), _pictures((d['data']['item'] or {}).get('rtMdeCont'))
    if host == 'www.samsungcareers.com':
        return prose(web.json('https://www.samsungcareers.com/recruit/detail.data?seqno={}&strCode='.format(url.rsplit('=', 1)[1]))), []
    page = web.get(url)
    if '/ko/o/' in url:
        found = _greeting_queries(page).get('career.getOpeningById') or {}
        raw = ((found.get('data') or {}).get('openingsInfo') or {}).get('detail')
        return text_of(raw, True), _pictures(raw)
    if '/job_posting/' in url:
        raw = (next_data(page).get('jobPosting') or {}).get('content')
        return text_of(raw, True), _pictures(raw)
    return trim(text_of(page, True), item['title']), _pictures(page) if '/app/jobnotice/view' in url else []


def link_row(web, url):
    """이용자가 준 공고 주소를 목록의 공고와 같은 모양으로 바꾼다. 못 읽으면 빈칸으로 둔다."""
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not public_host(parts.hostname or ''):
        raise SourceError('열 수 있는 인터넷 주소가 아니다')
    if any(parts.hostname == urlsplit(u).hostname for u in SHORTCUTS.values()):
        web.reference.add('{}://{}'.format(parts.scheme, parts.netloc))
    if web.list_only(url):
        return row('', '', url)
    try:
        page = web.get(url)
    except SourceError:
        return row('', '', url)
    if 'ninehire' in page:  # 자기 도메인으로 쓰는 나인하이어. 약관이 크롤링을 금지한다
        web.reference.add('{}://{}'.format(parts.scheme, parts.netloc))
        return row('', '', url)
    found = {}
    for raw in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page):
        try:
            data = json.loads(raw, strict=False)
        except ValueError:
            continue
        data = data.get('@graph', data) if isinstance(data, dict) else data
        found = next((x for x in (data if isinstance(data, list) else [data]) if isinstance(x, dict) and x.get('@type') == 'JobPosting'), found)
    title = re.search(r'(?is)<title[^>]*>(.*?)</title>', page)
    owner = found.get('hiringOrganization')
    out = row(owner.get('name') if isinstance(owner, dict) else owner, found.get('title') or text_of(title[1] if title else '')[:80], url,
              end=found.get('validThrough'), body=text_of(html.unescape(str(found.get('description') or '')), True))
    text = text_of(page, True)
    out['top'] = top_of(text)
    out['page'] = text[:12000] if '#' not in url and len(text) >= 300 and len(re.findall(r'채용|모집|지원|경력|신입|자격|업무|우대', text)) >= 5 else ''
    return out


def top_of(text):
    """본문 바로 위. 회사명, 제목, 접수 기간이 여기 있는 경우가 많다."""
    body = trim(text, '')
    return text[:max(0, text.find(body))][-700:].strip() if body else ''


def _pictures(raw):
    return [html.unescape(u) for u in re.findall(r'<img[^>]+src="(https://[^"]+|data:image/(?:png|jpe?g);base64,[^"]+)"', raw or '')][:6]


def tiles(web, urls, limit=4):
    """긴 공고 그림을 AI가 읽을 수 있는 크기로 자른 JPEG 묶음."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 60_000_000
    out = []
    for url in urls:
        try:
            if url.startswith('data:'):
                raw = base64.b64decode(url.split(',', 1)[1])
            elif public_host(urlsplit(url).hostname or ''):
                with urllib.request.build_opener(_Redirect()).open(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=20) as r:
                    raw = r.read(LIMIT)
            else:
                continue
            picture = Image.open(io.BytesIO(raw)).convert('RGB')
        except (OSError, ValueError, SourceError, Image.DecompressionBombError):
            continue
        if picture.width < 400 or picture.height < 300:  # 단추와 로고
            continue
        if picture.width > 1100:
            picture = picture.resize((1100, picture.height * 1100 // picture.width))
        for top in range(0, picture.height, 1400):
            part = picture.crop((0, top, picture.width, min(top + 1450, picture.height)))
            if part.height < 80:
                continue
            if len(out) == limit:
                return out, True
            data = io.BytesIO()
            part.save(data, 'JPEG', quality=80)
            out.append(data.getvalue())
    return out, False


def prose(data):
    """상세 데이터에서 사람이 읽는 한국어 글만 순서대로 모은다."""
    out = []

    def walk(value):
        if isinstance(value, dict):
            for k, v in value.items():
                if k != 'message' and not k.endswith(('En', 'Eng')):
                    walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, str) and len(value) > 12 and re.search('[가-힣]', value):
            t = text_of(value.replace('\n', '<br>') if '<' not in value else value, True)
            if t and t not in out:
                out.append(t)
    walk(data)
    return '\n'.join(out)


def trim(text, title):
    """메뉴와 바닥글을 덜어낸다. 공고에서 흔한 머리말이 처음 나오는 곳부터."""
    lines = text.splitlines()
    marks = [i for i, x in enumerate(lines) if len(x) < 40 and re.search(
        r'담당할?\s?업무|수행\s?업무|주요\s?업무|모집\s?(?:부문|분야|개요)|직무\s?(?:소개|내용)|지원\s?자격|자격\s?요건|About the job', x)]
    if not marks:
        return ''
    marks = [i for i in marks if sum(map(len, lines[i:i + 12])) > 150] or marks  # 메뉴의 짧은 글자들은 건너뛴다
    end = next((i for i, x in enumerate(lines) if i > marks[-1] and re.search(r'개인정보\s?처리방침|All rights reserved|Copyright|관련 ?공고|공고 더 보기', x, re.I)), len(lines))
    return '\n'.join(lines[max(0, marks[0] - 2):end])


# ---------- 지역 ----------
CITY = {'서울': '강남 여의도 마곡 잠실 상암 을지로 광화문 종로 용산 성수 구로 가산 양재 강서 Seoul', '인천': '송도 청라 부평 Incheon',
        '경기': '판교 분당 성남 용인 수원 화성 동탄 평택 안산 안양 고양 일산 부천 광명 시흥 김포 파주 이천 안성 오산 군포 의왕 과천 하남 구리 남양주 의정부 양주 포천 여주 죽전 마북 남양 기흥 Gyeonggi',
        '부산': '기장 Busan', '대구': 'Daegu', '광주': 'Gwangju', '대전': '유성 Daejeon', '울산': 'Ulsan', '세종': 'Sejong',
        '강원': '춘천 원주 강릉 Gangwon', '충북': '충청북도 청주 오창 충주 진천 음성 제천 Chungbuk', '충남': '충청남도 천안 아산 서산 당진 공주 Chungnam',
        '전북': '전라북도 전주 군산 익산 완주 Jeonbuk', '전남': '전라남도 여수 순천 광양 목포 영암 나주 Jeonnam',
        '경북': '경상북도 포항 구미 경주 경산 김천 Gyeongbuk', '경남': '경상남도 창원 김해 거제 사천 양산 진주 마산 Gyeongnam', '제주': '서귀포 Jeju', '재택': '원격'}


def region(text):
    text = re.sub(r'(?i)seoul', 'Seoul', str(text or ''))
    if re.search(r'경기도?\s*광주', text):
        text = re.sub(r'광주', '', text)
    found = [name for name, cities in CITY.items() if name in text or any(c in text for c in cities.split())]
    return found
