"""이력서 파일 읽기, 개인정보 가리기, 워드 저장."""
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from .core import SUBTITLE

SUPPORTED = ('.docx', '.xlsx', '.pdf', '.hwp', '.hwpx')
MAX_BYTES = 20 * 2 ** 20
MAX_UNPACKED = 200 * 2 ** 20


class ReadError(Exception):
    pass


def _tag(node):
    return node.tag.rsplit('}', 1)[-1] if isinstance(node.tag, str) else ''


def _lines(node, out):
    """워드·한글(HWPX) 본문을 순서대로. 표는 한 행을 한 줄로, 글상자도 읽는다."""
    for child in node:
        tag = _tag(child)
        if tag == 'Fallback':  # 글상자가 두 번 적힌 호환용 사본
            continue
        if tag == 'tr':
            cells = []
            for cell in child:
                if _tag(cell) == 'tc':
                    inner = []
                    _lines(cell, inner)
                    cells.append(' / '.join(x for x in inner if x.strip()))
            out.append(' | '.join(cells))
        elif tag == 'p':
            nested, text = [], []
            _para(child, text, nested)
            out.append(''.join(text))
            for item in nested:
                _lines([item], out) if _tag(item) == 'tr' else _lines(item, out)
        else:
            _lines(child, out)


def _para(node, text, nested):
    for child in node:
        tag = _tag(child)
        if tag == 'Fallback' or tag in ('delText', 'instrText'):
            continue
        if tag in ('tbl', 'txbxContent', 'subList'):
            nested.append(child)
        elif tag == 't':
            text.append(''.join(child.itertext()))
        elif tag in ('tab', 'br', 'cr', 'lineBreak'):
            text.append('\t' if tag == 'tab' else '\n')
        else:
            _para(child, text, nested)


def _xml(archive, name):
    raw = archive.read(name)
    if b'<!DOCTYPE' in raw[:2000] or b'<!ENTITY' in raw:
        raise ReadError('안전하지 않은 문서 구조')
    return ElementTree.fromstring(raw)


def _zip_text(path, names):
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED:
                raise ReadError('압축을 풀면 너무 큰 파일')
            parts = names(archive.namelist())
            if not parts:
                raise ReadError('본문을 찾지 못함')
            out = []
            for name in parts:
                _lines(_xml(archive, name), out)
            return '\n'.join(out)
    except (zipfile.BadZipFile, ElementTree.ParseError, RuntimeError):
        raise ReadError('파일이 손상됐거나 암호가 걸려 있음. 암호를 푼 사본을 넣어 주세요')


def _xlsx(path):
    from openpyxl import load_workbook
    _zip_text_guard(path)
    book = load_workbook(path, read_only=True, data_only=True)
    out = []
    for sheet in book:
        out.append('[시트] ' + sheet.title)
        for row in sheet.iter_rows(values_only=True):
            cells = [('{:%Y-%m-%d}'.format(c) if hasattr(c, 'strftime') else str(c)).strip() for c in row if c is not None]
            if any(cells):
                out.append(' | '.join(cells))
    return '\n'.join(out)


def _zip_text_guard(path):
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED:
                raise ReadError('압축을 풀면 너무 큰 파일')
    except zipfile.BadZipFile:
        raise ReadError('파일이 손상됐거나 암호가 걸려 있음. 암호를 푼 사본을 넣어 주세요')


def _pdf(path):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(''):
            raise ReadError('암호가 걸린 PDF. 암호를 푼 사본을 넣어 주세요')
        pages = [page.extract_text() or '' for page in reader.pages]
    except PyPdfError:
        raise ReadError('PDF를 열 수 없음')
    if len(''.join(pages).strip()) >= 20 * max(len(pages), 1) and garbled(''.join(pages)):
        raise ReadError('글자가 깨진 PDF. 화면에는 보여도 글자 정보가 없어요. 워드나 한글 원본을 넣거나, 원본에서 PDF로 다시 저장해 주세요')
    if len(''.join(pages).strip()) < 20 * max(len(pages), 1):
        raise ReadError('글자가 거의 없는 PDF(스캔본으로 보임). 글자를 선택할 수 있는 파일이 필요해요')
    return '\n'.join(pages)


def _hwp(path):
    from . import hwp5
    try:
        return hwp5.doc_text(hwp5.Hwp(str(path)))
    except hwp5.Unsupported:
        raise ReadError('암호가 걸렸거나 배포용으로 잠긴 한글 파일. 일반 문서로 다시 저장해 주세요')
    except Exception as exc:  # 손상 파일은 형식 오류가 여러 갈래로 난다
        raise ReadError('한글 파일을 열 수 없음({}). HWPX나 PDF로 저장해 주세요'.format(type(exc).__name__))


def garbled(text):
    """글꼴 정보가 깨져 숫자와 기호만 남았거나 엉뚱한 글자로 바뀐 PDF."""
    body = re.sub(r'\s', '', text)
    odd = len(re.findall(r'[\ufffd\ue000-\uf8ff\u0080-\u00b6\u00b8-\u024f]', body)) + 6 * len(re.findall(r'\(cid:\d+\)', body))
    return len(re.findall(r'[가-힣A-Za-z]', body)) < .15 * len(body) or odd > .2 * len(body)


def read(path):
    path = Path(path)
    kind = path.suffix.lower()
    if kind in ('.doc', '.xls'):
        raise ReadError('옛 형식이라 읽을 수 없음. {}로 다시 저장해 주세요'.format(kind + 'x'))
    if kind not in SUPPORTED:
        raise ReadError('지원하지 않는 형식. 워드·엑셀·PDF·한글 파일을 넣어 주세요')
    if not path.is_file():
        raise ReadError('파일을 찾을 수 없음')
    if path.stat().st_size > MAX_BYTES:
        raise ReadError('20MB보다 큰 파일')
    if kind == '.docx':
        text = _zip_text(path, lambda n: [x for x in n if x == 'word/document.xml'])
    elif kind == '.hwpx':
        text = _zip_text(path, lambda n: sorted((x for x in n if re.fullmatch(r'Contents/section\d+\.xml', x)),
                                                key=lambda x: int(re.search(r'\d+', x)[0])))
    else:
        text = {'.xlsx': _xlsx, '.pdf': _pdf, '.hwp': _hwp}[kind](path)
    text = re.sub(r'[ \u00a0]{2,}', ' ', text)
    text = re.sub(r'\n\s*\n+', '\n', text).strip()
    if not text:
        raise ReadError('읽을 글자가 없음')
    return text


# ---------- 개인정보 ----------
_SEP = r'[\s.\-–—]?'
PRIVATE = [
    ('주민번호', re.compile(r'(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\s?[-–—]?\s?[1-8*]\s?[\d*]{6}(?!\d)')),
    ('이메일', re.compile(r'[A-Za-z0-9._%+\-]+\s?@\s?[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+')),
    ('전화번호', re.compile(r'(?<![\d\-])(?:\+?82' + _SEP + r'\(?0?\)?|\(?0)(?:1[016789]|2|[3-6]\d|70)\)?' + _SEP + r'\d{3,4}' + _SEP + r'\d{4}(?!\d)')),
    ('계좌번호', re.compile(r'(?:(?<=계좌)|(?<=계좌번호)|(?<=은행)|(?<=뱅크))[\s:：|()가-힣]{0,12}\d[\d\- ]{8,18}\d')),
    ('계좌번호', re.compile(r'(?<![\d\-])(?!(?:19|20)\d\d-\d{1,2}-\d{1,2}(?!\d))\d{3,6}-\d{2,6}-\d{4,8}(?:-\d{1,3})?(?![\d\-])')),
    ('생년월일', re.compile(r'(?:(?<=생년월일)|(?<=출생))[\s:：|]{0,5}(?:19|20)?\d\d\s?[.\-/년]\s?\d{1,2}\s?[.\-/월]\s?\d{1,2}(?:\s?일)?')),
    ('계좌번호', re.compile(r'(?<![가-힣A-Za-z])(?:국민|신한|우리|하나|농협|기업|카카오|토스|케이|새마을|신협|수협|우체국|부산|대구|광주|전북|경남|제주|제일|씨티|KB|NH|IBK)[\s:：]{1,3}\d{10,14}(?![\d,]|\s*(?:원|건|명|개))')),
    ('생년월일', re.compile(r'(?<![\d.\-/])(?:19|20)?\d\d\s?[.\-/년]\s?\d{1,2}\s?[.\-/월]\s?\d{1,2}\s?[일.]?\s?(?=생(?![가-힣])|[(/,|]?\s?(?:남|여)(?:자|성)?(?![가-힣])|\(?만\s?\d\d\s?세)')),
    ('출생연도', re.compile(r'(?<!\d)(?:19|20)?\d\d년\s?생(?=\s*(?:$|[\n,/|()·]))')),
    ('주소', re.compile(r'(?<![가-힣])(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충청?[남북]|충[남북]|전라?[남북]|전[남북]|경상?[남북]|경[남북]|제주)'
                      r'[가-힣]*\s+(?:[가-힣]+[시군구]\s+){0,2}[가-힣0-9]+(?:읍|면|동|로|길|가)\s*\d[\d\-]*'
                      # "서울 본사로 2021년에", "공장으로 3개월"은 주소가 아니다. 지우면 이용자가 쓴 글이 사라진다
                      r'(?![\d\-]|\s*(?:년|월|일|개|주|시간|분기|명|건|곳|배|회|차|번(?!지|길)|%|퍼|만|억|조|천|원|팀|대|위|[.,~]\s?\d|교대|톤|단계|박|여|급|호선))[^\n|]{0,40}')),
]


def mask(text, typed=False):
    """typed: 이용자가 직접 쓴 글. 잘못 지우면 되돌릴 수 없어 주소와 "90년생" 같은 말은 가리지 않는다."""
    counts = {}
    for label, pattern in PRIVATE:
        if typed and label in ('주소', '출생연도'):
            continue
        text, n = pattern.subn('[{}]'.format(label), text)
        if n:
            counts[label] = counts.get(label, 0) + n
    return text, counts


# ---------- 워드 저장 ----------
def _document():
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor
    doc = Document()
    style = doc.styles['Normal']
    style.font.name, style.font.size = '맑은 고딕', Pt(11)
    style.element.rPr.rFonts.set(qn('w:eastAsia'), '맑은 고딕')
    for lang in doc.styles.element.iter(qn('w:lang')):  # 영어로 두면 낱말 가운데에서 줄이 바뀐다
        lang.set(qn('w:val'), 'ko-KR')
        lang.set(qn('w:eastAsia'), 'ko-KR')
    for name in ('Title', 'Heading 1', 'Heading 2'):
        fonts = doc.styles[name].element.get_or_add_rPr().get_or_add_rFonts()
        fonts.set(qn('w:eastAsia'), '맑은 고딕')
        doc.styles[name].font.color.rgb = RGBColor(0x12, 0x35, 0x24)
    doc.styles['Title'].font.size, doc.styles['Heading 1'].font.size = Pt(18), Pt(12)
    return doc


def fresh(path):
    """이용자가 워드에서 고친 파일을 덮어쓰지 않게 새 이름을 준다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    out, n = path, 2
    while out.exists():
        out, n = path.with_name('{}_{}{}'.format(path.stem, n, path.suffix)), n + 1
    return out


GREEN, LIME, PALE, INK, SOFT = '123524', 'B7E36A', 'EEF5EA', '16211B', '4A574F'


def _put(p, text, size=10, color=INK, bold=False, before=0, after=0, indent=0):
    from docx.shared import Cm, Pt, RGBColor
    run, space = p.add_run(text), p.paragraph_format
    run.font.size, run.font.color.rgb, run.bold = Pt(size), RGBColor.from_string(color), bold
    if before or after:
        space.space_before, space.space_after = Pt(before), Pt(after)
    if indent:
        space.left_indent = Cm(indent)
    return p


def _table(doc, widths, rows, fill):
    """테두리 없는 색 띠. 칸 여백은 (위, 왼쪽, 아래, 오른쪽) cm."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm
    table = doc.add_table(rows, len(widths))
    table.autofit = False
    for col, width in zip(table.columns, widths):
        col.width = Cm(width)
    for row in table.rows:
        row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
        for cell, width in zip(row.cells, widths):
            cell.width = Cm(width)
            shade = OxmlElement('w:shd')
            shade.set(qn('w:val'), 'clear')
            shade.set(qn('w:fill'), fill)
            cell._tc.get_or_add_tcPr().append(shade)
    return table


def _pad(cell, *sides):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    box = OxmlElement('w:tcMar')
    for side, cm in zip(('top', 'left', 'bottom', 'right'), sides):
        node = OxmlElement('w:' + side)
        node.set(qn('w:w'), str(int(cm * 567)))
        node.set(qn('w:type'), 'dxa')
        box.append(node)
    cell._tc.get_or_add_tcPr().append(box)
    return cell.paragraphs[0]


def export_career(path, doc, headline, sections):
    from docx.enum.text import WD_TAB_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt
    out = _document()
    for side in ('top_margin', 'bottom_margin', 'left_margin', 'right_margin'):
        setattr(out.sections[0], side, Cm(1.8 if side in ('left_margin', 'right_margin') else 1.5))
    out.sections[0].page_width, out.sections[0].page_height = Cm(21), Cm(29.7)
    out.styles['Normal'].paragraph_format.space_after = Pt(0)
    out.styles['Normal'].paragraph_format.line_spacing = 1
    big = doc.get('highlights', [])
    columns = len(big) or 1
    top = _table(out, [17.4 / columns] * columns, 2 if big else 1, GREEN)
    cell = top.cell(0, 0).merge(top.cell(0, columns - 1)) if columns > 1 else top.cell(0, 0)
    _put(_pad(cell, .7, .5, .4 if big else .7, .5), '이름', 26, 'FFFFFF', True)
    _put(cell.add_paragraph(), ' | '.join(x for x in ('경력기술서', headline) if x), 10.5, LIME, True, 3)
    _put(cell.add_paragraph(), '연락처 · 이메일', 9, 'C9D8CF', before=3)
    for n, h in enumerate(big):
        cell = top.cell(1, n)
        _put(_pad(cell, .3, .1 if n else .5, .6, .1), h['value'], 18, 'FFFFFF', True)
        _put(cell.add_paragraph(), h['label'], 9, 'C9D8CF', before=1)
    _put(out.add_paragraph(), ' '.join(doc['summary']['lines']) if doc.get('summary') else '', 10.5, before=14, indent=.5).paragraph_format.line_spacing = 1.3
    out.paragraphs[-1].paragraph_format.right_indent = Cm(.5)
    if doc.get('skills'):  # 끝에 두면 다음 쪽에 한 줄만 남기 쉽다
        _put(_put(out.add_paragraph(), '자격·도구    ', 10, GREEN, True, 8, indent=.5), ' · '.join(doc['skills']['lines']), 10)
    for s in sections:
        p = _put(out.add_paragraph(), s['org'], 12.5, GREEN, True, 18, 4, .5)
        _put(p, '\t' + s['period'], 9.5, GREEN, True)
        p.paragraph_format.right_indent = Cm(.5)
        p.paragraph_format.tab_stops.add_tab_stop(Cm(16.9), WD_TAB_ALIGNMENT.RIGHT)
        p.paragraph_format.keep_with_next = True  # 회사 이름만 쪽 끝에 남지 않게
        box, shade = OxmlElement('w:pBdr'), OxmlElement('w:shd')
        for side, space in (('top', 5), ('left', 13), ('bottom', 5), ('right', 13)):
            line = OxmlElement('w:' + side)
            for k, v in (('val', 'single'), ('sz', '4'), ('space', str(space)), ('color', PALE)):
                line.set(qn('w:' + k), v)
            box.append(line)
        shade.set(qn('w:val'), 'clear')
        shade.set(qn('w:fill'), PALE)
        style = p._p.get_or_add_pPr()
        style.insert_element_before(box, 'w:shd', 'w:tabs', 'w:spacing', 'w:ind', 'w:jc', 'w:rPr')
        style.insert_element_before(shade, 'w:tabs', 'w:spacing', 'w:ind', 'w:jc', 'w:rPr')
        if s['role']:
            _put(out.add_paragraph(), s['role'], 9.5, SOFT, before=8, indent=.5).paragraph_format.keep_with_next = True
        for item in s['items']:
            _put(out.add_paragraph(), item['title'], 10.5, INK, True, 9, 4, .5).paragraph_format.keep_with_next = True
            for n, line in enumerate(item['lines'], 1):
                p = _put(_put(out.add_paragraph(), '•\t', 10, '4D9A3F', True, 0, 2, .9), line, 10)
                p.paragraph_format.first_line_indent, p.paragraph_format.line_spacing = Cm(-.4), 1
                p.paragraph_format.keep_with_next = n < len(item['lines'])  # 한 업무를 두 쪽으로 가르지 않는다
                p.paragraph_format.tab_stops.add_tab_stop(Cm(.9))
    # 이 표시가 없으면 워드가 옛 문서로 보고 표를 칸 여백만큼 왼쪽으로 민다
    compat = out.settings.element.find(qn('w:compat'))
    if compat is None:
        compat = OxmlElement('w:compat')
        out.settings.element.insert_element_before(compat, 'w:docVars', 'w:rsids', 'm:mathPr', 'w:themeFontLang', 'w:clrSchemeMapping', 'w:shapeDefaults', 'w:decimalSymbol', 'w:listSeparator')
    mode = OxmlElement('w:compatSetting')
    for k, v in (('name', 'compatibilityMode'), ('uri', 'http://schemas.microsoft.com/office/word'), ('val', '15')):
        mode.set(qn('w:' + k), v)
    compat.append(mode)
    out.save(path)


def export_interview(path, job):
    out = _document()
    out.add_heading('면접 준비 · {} · {}'.format(job['company'], job['title']), 0)
    for n, q in enumerate(job['interview'], 1):
        out.add_heading('{}. {}'.format(n, q['text']), 1)
        if q['why']:
            out.add_paragraph('묻는 이유: ' + q['why'])
        for x in q['points']:
            out.add_paragraph(x, style='List Bullet')
        out.add_paragraph('내 답변: ' + (q['answer'] or ''))
    out.save(path)


def export_docx(path, job, cards, done, score_of, size_of):
    """자소서와 확인표를 따로 저장한다. 확인표가 함께 제출되는 일을 막는다."""
    doc, title = _document(), '{} · {}'.format(job['company'], job['title'])
    doc.add_heading(title, 0)
    if not done:
        doc.add_paragraph('미완성: 검사나 채점을 통과하지 못한 부분이 있습니다. 확인표를 보세요.')
    for no, question in enumerate(job['questions'], 1):
        doc.add_heading('{}. {}'.format(no, question['prompt']), 1)
        for p in job['drafts'].get(str(no), []):
            title_line = SUBTITLE.match(p['text'])
            if title_line:
                head = doc.add_paragraph()
                head.add_run(title_line[0].strip()).bold = True
                head.paragraph_format.keep_with_next = True
            rest = p['text'][title_line.end():] if title_line else p['text']
            if rest.strip():
                doc.add_paragraph(rest)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    doc = _document()
    doc.add_heading('확인표 (제출하지 않음) · ' + title, 0)
    doc.add_paragraph('점수는 고칠 곳을 찾기 위한 것이며 합격 확률이 아닙니다.')
    for no in range(1, len(job['questions']) + 1):
        doc.add_heading('문항 {}: {} · 글자수 {} / {}'.format(no, '채점 전' if score_of(no) is None else '{}점'.format(score_of(no)), size_of(no), job['questions'][no - 1]['limit'] or '제한 모름'), 1)
        for i, p in enumerate(job['drafts'].get(str(no), []), 1):
            names = ['{} {}'.format(c, cards[c]['title']) for c in p['cards'] if c in cards]
            names += ['공고' if f == 'P' else '{} ({})'.format(job['facts'][f]['text'][:60], job['facts'][f]['url'] or '출처 없음')
                      for f in p['facts'] if f == 'P' or f in job['facts']]
            doc.add_paragraph('문단 {} 근거: {}'.format(i, ', '.join(names) or '없음'))
        review = job['reviews'].get(str(no))
        if review and review['fixes']:
            doc.add_paragraph('더 고치면 좋은 점: ' + review['fixes'])
    note = path.with_name(path.stem + '_확인표.docx')
    doc.save(note)
    return note
