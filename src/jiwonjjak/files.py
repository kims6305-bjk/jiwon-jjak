"""이력서 파일 읽기, 개인정보 가리기, 워드 저장."""
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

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
    ('주소', re.compile(r'(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충청?[남북]|충[남북]|전라?[남북]|전[남북]|경상?[남북]|경[남북]|제주)'
                      r'[가-힣]*\s+(?:[가-힣]+[시군구]\s+){0,2}[가-힣0-9]+(?:읍|면|동|로|길|가)\s*\d[\d\-]*[^\n|]{0,40}')),
]


def mask(text):
    counts = {}
    for label, pattern in PRIVATE:
        text, n = pattern.subn('[{}]'.format(label), text)
        if n:
            counts[label] = counts.get(label, 0) + n
    return text, counts


# ---------- 워드 저장 ----------
def _document():
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Pt
    doc = Document()
    style = doc.styles['Normal']
    style.font.name, style.font.size = '맑은 고딕', Pt(11)
    style.element.rPr.rFonts.set(qn('w:eastAsia'), '맑은 고딕')
    for name in ('Title', 'Heading 1', 'Heading 2'):
        fonts = doc.styles[name].element.get_or_add_rPr().get_or_add_rFonts()
        fonts.set(qn('w:eastAsia'), '맑은 고딕')
    doc.styles['Title'].font.size, doc.styles['Heading 1'].font.size = Pt(18), Pt(12)
    return doc


def export_docx(path, job, cards, done, score_of, size_of):
    """자소서와 확인표를 따로 저장한다. 확인표가 함께 제출되는 일을 막는다."""
    doc, title = _document(), '{} · {}'.format(job['company'], job['title'])
    doc.add_heading(title, 0)
    if not done:
        doc.add_paragraph('미완성: 검사나 채점을 통과하지 못한 부분이 있습니다. 확인표를 보세요.')
    for no, question in enumerate(job['questions'], 1):
        doc.add_heading('{}. {}'.format(no, question['prompt']), 1)
        for p in job['drafts'].get(str(no), []):
            doc.add_paragraph(p['text'])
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
