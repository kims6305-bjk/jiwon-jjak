"""회사 공식 자료와 출처 확인. OpenDART 키가 없으면 상장 여부와 그룹까지만 알려준다."""
import io
import json
import re
import time
import zipfile
from datetime import date, timedelta
from urllib.parse import urlsplit
import urllib.request
import xml.etree.ElementTree as ET

from . import core, jobs
from .sources import SourceError, UA, Web, text_of

DART = 'https://opendart.fss.or.kr/api/'
VIEW = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='
OPINION = ('teamblind.com', 'jobplanet.co.kr', 'linkedin.com', 'cafe.naver.com', 'gongjunmo')
CLASS = {'Y': '유가증권시장 상장', 'K': '코스닥 상장', 'N': '코넥스 상장', 'E': '비상장(공시 대상)'}
ACCOUNTS = {'매출액': '매출', '수익(매출액)': '매출', '영업수익': '매출', '영업이익': '영업이익', '영업이익(손실)': '영업이익', '당기순이익': '순이익', '당기순이익(손실)': '순이익',
            '자산총계': '자산', '부채총계': '부채', '자본총계': '자본'}


def _dart(web, path, **params):
    query = '&'.join('{}={}'.format(k, v) for k, v in params.items())
    d = web.json('{}{}.json?crtfc_key={}&{}'.format(DART, path, jobs.key('OPENDART_API_KEY'), query), robots=False)
    if d.get('status') not in ('000', '013'):  # 013: 자료 없음
        raise SourceError('OpenDART 오류 {}'.format(d.get('status')))
    return d


def corp_codes():
    """회사명 → [[고유번호, 정식 이름, 종목코드]]. 30일마다 새로 받는다."""
    path = core.home() / 'DART회사.json'
    if path.exists() and time.time() - path.stat().st_mtime < 30 * 86400:
        return json.loads(path.read_text(encoding='utf-8'))
    request = urllib.request.Request(DART + 'corpCode.xml?crtfc_key=' + jobs.key('OPENDART_API_KEY'), headers={'User-Agent': UA})
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            raw = response.read(40 * 1024 * 1024)
        root = ET.fromstring(zipfile.ZipFile(io.BytesIO(raw)).read('CORPCODE.xml'))
    except (OSError, zipfile.BadZipFile, KeyError, ET.ParseError):
        raise SourceError('OpenDART 회사 목록을 받지 못함(키를 확인)') from None
    out = {}
    for x in root.iter('list'):
        get = lambda k: (x.findtext(k) or '').strip()
        out.setdefault(jobs.company_key(get('corp_name')), []).append([get('corp_code'), get('corp_name'), get('stock_code')])
    core.write_json(path, out)
    return out


def won(text):
    """'1,234,567,890' → '12억원'. 1조 이상은 조와 억을 같이 적는다."""
    number = int(re.sub(r'[^\d-]', '', text or '') or 0)
    size = abs(number) // 10 ** 8
    if not size:
        return '{:,}만원'.format(number // 10 ** 4)
    body = '{:,}조 {:,}억원'.format(size // 10 ** 4, size % 10 ** 4) if size >= 10 ** 4 else '{:,}억원'.format(size)
    return ('-' if number < 0 else '') + body


def holdings(web, code):
    """가장 최근 정기보고서의 경영참여 출자 [[회사, 지분율]]과 사실. 직접 출자만 나오고 손자회사는 안 나온다."""
    year = date.today().year
    for y, report, label in ((year, '11014', '3분기'), (year, '11012', '반기'), (year, '11013', '1분기'), (year - 1, '11011', '사업'), (year - 1, '11014', '3분기'), (year - 1, '11012', '반기')):
        rows = _dart(web, 'otrCprInvstmntSttus', corp_code=code, bsns_year=y, reprt_code=report).get('list') or []
        got = []
        for r in rows:
            share = re.sub(r'[^\d.]', '', r.get('trmend_blce_qota_rt') or '')
            book = int(re.sub(r'[^\d]', '', r.get('trmend_blce_acntbk_amount') or '') or 0)
            if '경영' in (r.get('invstmnt_purps') or '') and re.fullmatch(r'\d+(\.\d+)?', share) and float(share):
                got.append((book, ' '.join(r['inv_prm'].split()), float(share)))
        if got:
            got.sort(reverse=True)
            text = '{}년 {}보고서의 경영참여 출자(직접 지분): {}'.format(y, label, ', '.join('{} {:g}%'.format(n, s) for _, n, s in got[:10]))
            return [[n, s] for _, n, s in got], [{'text': text, 'url': VIEW + rows[0]['rcept_no'], 'date': str(y), 'quote': '', 'checked': 'OpenDART'}]
    return [], []


def official(name, corp=''):
    """(요약 줄, 사실 목록, 후보, 출자한 회사). 후보가 있으면 같은 이름이 여럿이라 이용자가 골라야 한다."""
    web, group, listed = Web(), jobs.group_of(name), jobs.listed_companies().get(jobs.company_key(name))
    lines, facts = [], []
    lines.append('대기업: ' + ('공시대상기업집단 "{}" 소속(공정위 2026년 지정)'.format(group) if group else '공시대상기업집단 명단에 없음'))
    lines.append('상장: ' + ('{} {}'.format(listed['market'], listed['code']) if listed else '상장사 목록에 없음'))
    if listed and listed['site']:
        lines.append('홈페이지: ' + listed['site'])
    if not jobs.key('OPENDART_API_KEY'):
        return lines + ['재무·공시·자회사: OpenDART 키가 없어 생략. 자회사나 투자한 회사를 글에 쓰려면 지분과 연결 여부가 적힌 자료를 직접 찾는다'], facts, [], []
    found = corp_codes().get(jobs.company_key(name), [])
    if corp:
        found = [c for v in corp_codes().values() for c in v if c[0] == corp]
    elif len(found) > 1:
        found = [c for c in found if c[2]] or found
    if len(found) > 1:
        return lines, facts, found[:5], []
    if not found:
        return lines + ['공시: OpenDART에서 같은 이름을 찾지 못함'], facts, [], []
    code = found[0][0]
    d = _dart(web, 'company', corp_code=code)
    born = d.get('est_dt') or ''
    lines.append('개요: {} · 대표 {} · 설립 {} · {}'.format(d.get('corp_name'), d.get('ceo_nm'), born[:4], CLASS.get(d.get('corp_cls'), '')))
    if d.get('hm_url') and not (listed and listed['site']):
        lines.append('홈페이지: ' + d['hm_url'])
    today = date.today()
    for year in (today.year - 1, today.year - 2):
        rows = _dart(web, 'fnlttSinglAcnt', corp_code=code, bsns_year=year, reprt_code='11011').get('list') or []
        kind = 'CFS' if any(r['fs_div'] == 'CFS' for r in rows) else 'OFS'
        got = {}
        for r in rows:
            label = ACCOUNTS.get(r['account_nm'].replace(' ', ''))
            if r['fs_div'] == kind and label and label not in got and r.get('thstrm_amount'):
                got[label] = r
        if got:
            basis = '연결' if kind == 'CFS' else '별도'
            text = ', '.join('{} {}(전년 {})'.format(k, won(r['thstrm_amount']), won(r.get('frmtrm_amount'))) for k, r in got.items() if k in ('매출', '영업이익', '순이익'))
            url = VIEW + next(iter(got.values()))['rcept_no']
            facts.append({'text': '{}년 {} 기준 {}'.format(year, basis, text), 'url': url, 'date': str(year), 'quote': '', 'checked': 'OpenDART'})
            if '부채' in got and '자본' in got:
                debt, equity = (int(re.sub(r'[^\d-]', '', got[k]['thstrm_amount'])) for k in ('부채', '자본'))
                if equity > 0:
                    facts.append({'text': '{}년 말 {} 부채비율 {:.0f}%'.format(year, basis, debt / equity * 100), 'url': url, 'date': str(year), 'quote': '', 'checked': 'OpenDART'})
            break
    recent = _dart(web, 'list', corp_code=code, bgn_de=(today - timedelta(days=365)).strftime('%Y%m%d'), end_de=today.strftime('%Y%m%d'),
                   page_count=100).get('list') or []
    main = [r for r in recent if re.search(r'주요사항|합병|분할|양수|양도|유상증자|신규시설|공급계약|최대주주변경|회생|영업정지|사업보고서|분기보고서|반기보고서', r['report_nm'])
            and '기재정정' not in r['report_nm']]
    for r in main[:6]:
        lines.append('공시 {}: {} {}{}'.format(r['rcept_dt'], ' '.join(r['report_nm'].split()), VIEW, r['rcept_no']))
    stakes, held = holdings(web, code)
    return lines, facts + held, [], stakes


# ---------- 출처 확인 ----------
def check_fact(web, fact):
    """인용한 문장이 그 페이지에 정말 있는지 본다. '확인' / '못 찾음' / '못 엶'."""
    host = urlsplit(fact['url']).hostname or ''
    if any(host.endswith(x) or x in fact['url'] for x in OPINION):
        raise ValueError('후기·커뮤니티 글은 회사 사실의 근거로 쓰지 않는다: ' + host)
    if not re.match(r'https?://', fact['url']):
        return '이용자'
    if not fact.get('quote', '').strip():
        return '인용 없음'
    from .sources import public_host
    if not public_host(host):
        return '못 엶'
    try:
        page = web.get(fact['url'])
    except SourceError:
        return '못 엶'
    squeeze = lambda t: re.sub(r'[^0-9A-Za-z가-힣]', '', t).casefold()
    want = squeeze(fact['quote'])
    if len(want) < 8:
        return '인용이 너무 짧음'
    # 화면을 스크립트로 그리는 사이트는 글이 태그 밖에 있어 원문 전체에서도 찾는다
    if want in squeeze(text_of(page)) or want in squeeze(page.encode().decode('unicode_escape', 'ignore') if '\\u' in page else page):
        return '확인'
    return '못 찾음' if len(squeeze(text_of(page))) > 300 else '못 엶'
