#!/usr/bin/env python3
"""hwp5 — HWP 5.0 문서 읽기/텍스트 수정/HWPX 변환 (클린룸 구현).

본 제품은 한글과컴퓨터의 한/글 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다.

참고: 「한글 문서 파일 형식 5.0」(revision 1.3), OWPML(KS X 6101) 공개 문서, [MS-CFB], 직접 실험.
의존성: Python 3.11 표준 라이브러리 + olefile(CFB 읽기 보조).
사용법: python3 hwp5.py {info|text|slots|edit|guard|fill|tohwpx|fromhwpx} ...
"""
import argparse, json, re, struct, sys, uuid, zipfile, zlib
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

import olefile

# ---------------------------------------------------------------- tag ids (HWPTAG_BEGIN = 0x10)
T_DOCPROP, T_IDMAP, T_FACE, T_BF, T_CS, T_TABDEF, T_PS, T_STYLE = 16, 17, 19, 20, 21, 22, 25, 26
T_COMPAT, T_LAYOUT = 30, 31
T_PH, T_PT, T_PCS, T_PLS, T_PRT, T_CTRL, T_LIST = 66, 67, 68, 69, 70, 71, 72
T_PAGEDEF, T_FNSHAPE, T_PBF, T_TABLE, T_CTRLDATA = 73, 74, 75, 77, 87

CHAR_CTRLS = {0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31}      # 1 WCHAR
INLINE_CTRLS = {4, 5, 6, 7, 8, 9, 19, 20}                     # 8 WCHAR, no CTRL_HEADER
# everything else below 32 is an extended control: 8 WCHAR + one CTRL_HEADER
VIS = {9: '\t', 10: '\n', 24: '-', 30: ' ', 31: ' '}          # control -> visible text
SEP = '===== 컨트롤 안 텍스트 ====='
LANGS = ['HANGUL', 'LATIN', 'HANJA', 'JAPANESE', 'OTHER', 'SYMBOL', 'USER']
LINE_TYPES = ['NONE', 'SOLID', 'DASH', 'DOT', 'DASH_DOT', 'DASH_DOT_DOT', 'LONG_DASH', 'CIRCLE',
              'DOUBLE_SLIM', 'SLIM_THICK', 'THICK_SLIM', 'SLIM_THICK_SLIM', 'WAVE', 'DOUBLE_WAVE',
              'THICK_3D', 'THICK_3D_REVERSE_LIGHTING', 'SOLID_3D', 'SOLID_3D_REVERSE_LIGHTING']
LINE_WIDTHS = ['0.1 mm', '0.12 mm', '0.15 mm', '0.2 mm', '0.25 mm', '0.3 mm', '0.4 mm', '0.5 mm',
               '0.6 mm', '0.7 mm', '1.0 mm', '1.5 mm', '2.0 mm', '3.0 mm', '4.0 mm', '5.0 mm']
ALIGNS = ['JUSTIFY', 'LEFT', 'RIGHT', 'CENTER', 'DISTRIBUTE', 'DISTRIBUTE_SPACE']


class Unsupported(Exception):
    pass


class Fail(Exception):
    pass


# ================================================================ CFB (MS-CFB) write
FREE, ENDOFCHAIN, FATSECT, NOSTREAM = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFF


def _cfb_key(name):
    return (len(name), name.upper())


def cfb_write(root):
    """root: {'name','type':5,'clsid':bytes16,'kids':[...]}; stream nodes have 'data'. Returns bytes (v3, 512B sectors)."""
    entries = []

    def add(node):
        idx = len(entries)
        entries.append(node)
        node['_kids'] = [add(k) for k in node.get('kids', [])]
        return idx
    add(root)
    for e in entries:                       # sibling red-black tree per storage
        e.setdefault('_left', NOSTREAM); e.setdefault('_right', NOSTREAM); e['_color'] = 1
    for e in entries:
        kids = sorted(e['_kids'], key=lambda i: _cfb_key(entries[i]['name']))
        depth = {}

        def build(lo, hi, d):
            if lo >= hi:
                return NOSTREAM
            mid = (lo + hi) // 2
            i = kids[mid]; depth[i] = d
            entries[i]['_left'] = build(lo, mid, d + 1)
            entries[i]['_right'] = build(mid + 1, hi, d + 1)
            return i
        e['_child'] = build(0, len(kids), 0)
        if depth:   # balanced tree: colour deepest level red, rest black -> valid RB tree
            md = max(depth.values())
            for i, d in depth.items():
                entries[i]['_color'] = 0 if (d == md and md > 0) else 1

    sectors, fat = bytearray(), []

    def alloc(data):
        if not data:
            return ENDOFCHAIN
        n = -(-len(data) // 512)
        start = len(fat)
        sectors.extend(data + b'\0' * (n * 512 - len(data)))
        fat.extend(range(start + 1, start + n)); fat.append(ENDOFCHAIN)
        return start

    mini, minifat = bytearray(), []
    for e in entries:
        if e['type'] != 2:
            continue
        data = e['data']
        if len(data) >= 4096:
            e['_start'] = alloc(data)
        elif not data:
            e['_start'] = ENDOFCHAIN
        else:
            n = -(-len(data) // 64)
            e['_start'] = len(minifat)
            mini.extend(data + b'\0' * (n * 64 - len(data)))
            minifat.extend(range(e['_start'] + 1, e['_start'] + n)); minifat.append(ENDOFCHAIN)
    root['_start'] = alloc(bytes(mini)); root['_size'] = len(mini)
    mf = struct.pack('<%dI' % len(minifat), *minifat)
    mf += b'\xff' * (-len(mf) % 512)
    minifat_start = alloc(mf) if minifat else ENDOFCHAIN
    n_minifat = len(mf) // 512 if minifat else 0

    d = bytearray()
    for e in entries:
        nb = e['name'].encode('utf-16le')
        if len(nb) > 62:
            raise Fail('CFB name too long: %r' % e['name'])
        size = e.get('_size', len(e.get('data', b'')))
        d += struct.pack('<64sHBBIII16sIQQIQ', nb, len(nb) + 2, e['type'], e['_color'],
                         e['_left'], e['_right'], e['_child'] if e['type'] != 2 else NOSTREAM,
                         e.get('clsid') or b'\0' * 16, e.get('state', 0), e.get('ctime', 0),
                         e.get('mtime', 0), e.get('_start', ENDOFCHAIN) if e['type'] != 1 else 0,
                         size if e['type'] != 1 else 0)
    while len(d) % 512:
        d += struct.pack('<64sHBBIII16sIQQIQ', b'', 0, 0, 0, NOSTREAM, NOSTREAM, NOSTREAM,
                         b'\0' * 16, 0, 0, 0, 0, 0)
    dir_start = alloc(bytes(d))

    nfat = 0
    while nfat * 128 < len(fat) + nfat:
        nfat += 1
    if nfat > 109:   # ponytail: no DIFAT chain -> files up to ~7 MB; add DIFAT sectors if bigger files matter
        raise Fail('file too large for this CFB writer (no DIFAT support)')
    fat_pos = list(range(len(fat), len(fat) + nfat))
    fat.extend([FATSECT] * nfat)
    fat.extend([FREE] * (nfat * 128 - len(fat)))
    sectors.extend(struct.pack('<%dI' % len(fat), *fat))

    hdr = struct.pack('<8s16sHHHHH6sIIIIIIIII', bytes.fromhex('D0CF11E0A1B11AE1'), b'\0' * 16,
                      0x3E, 3, 0xFFFE, 9, 6, b'\0' * 6, 0, nfat, dir_start, 0, 4096,
                      minifat_start, n_minifat, ENDOFCHAIN, 0)
    hdr += struct.pack('<109I', *(fat_pos + [FREE] * (109 - nfat)))
    return hdr + bytes(sectors)


def cfb_read(path):
    """-> root node tree (same shape cfb_write takes), using olefile for parsing."""
    try:
        ole = olefile.OleFileIO(path)
    except OSError as e:
        raise Fail('not a CFB/HWP 5.0 file: %s' % e)

    def conv(de, parent_path):
        p = parent_path + [de.name] if de.entry_type != 5 else []
        node = {'name': de.name, 'type': de.entry_type,
                'clsid': uuid.UUID(de.clsid).bytes_le if de.clsid else b'\0' * 16,
                'state': de.dwUserFlags, 'ctime': de.createTime, 'mtime': de.modifyTime}
        if de.entry_type == 2:
            node['data'] = ole.openstream(p).read()
        else:
            node['kids'] = [conv(k, p) for k in de.kids]
        return node
    root = conv(ole.root, [])
    ole.close()
    return root


def cfb_find(root, path):
    node = root
    for part in path.split('/'):
        node = next((k for k in node.get('kids', []) if k['name'] == part), None)
        if node is None:
            return None
    return node


# ================================================================ records
class Rec:
    __slots__ = ('tag', 'level', 'data', 'kids')

    def __init__(self, tag, level, data, kids=None):
        self.tag, self.level, self.data, self.kids = tag, level, bytes(data), kids if kids is not None else []


def parse_records(b):
    out, i = [], 0
    while i + 4 <= len(b):
        h, = struct.unpack_from('<I', b, i); i += 4
        size = h >> 20
        if size == 0xFFF:
            size, = struct.unpack_from('<I', b, i); i += 4
        out.append(Rec(h & 0x3FF, (h >> 10) & 0x3FF, b[i:i + size])); i += size
    roots, stack = [], []
    for r in out:
        while stack and stack[-1].level >= r.level:
            stack.pop()
        (stack[-1].kids if stack else roots).append(r)
        stack.append(r)
    return roots


def write_records(roots):
    out = bytearray()

    def w(r):
        n = len(r.data)
        out.extend(struct.pack('<I', r.tag | (r.level << 10) | (min(n, 0xFFF) << 20)))
        if n >= 0xFFF:
            out.extend(struct.pack('<I', n))
        out.extend(r.data)
        for k in r.kids:
            w(k)
    for r in roots:
        w(r)
    return bytes(out)


def walk(recs):
    for r in recs:
        yield r
        yield from walk(r.kids)


# ================================================================ document
class Hwp:
    def __init__(self, path):
        self.path = path
        self.root = cfb_read(path)
        fh = cfb_find(self.root, 'FileHeader')
        if fh is None or not fh['data'].startswith(b'HWP Document File'):
            raise Fail('not an HWP 5.0 file (FileHeader missing)')
        self.ver, self.flags = struct.unpack_from('<II', fh['data'], 32)
        self.compressed = bool(self.flags & 1)
        self.encrypted = bool(self.flags & 2)
        self.distribution = bool(self.flags & 4)
        body = cfb_find(self.root, 'BodyText') or cfb_find(self.root, 'ViewText') or {'kids': []}
        names = [k['name'] for k in body['kids'] if re.fullmatch(r'Section\d+', k['name'])]
        self.section_names = sorted(names, key=lambda n: int(n[7:]))
        self._sec = {}

    @property
    def version(self):
        v = self.ver
        return '%d.%d.%d.%d' % (v >> 24, (v >> 16) & 255, (v >> 8) & 255, v & 255)

    def check(self):
        if self.encrypted:
            raise Unsupported('encrypted')
        if self.distribution:
            raise Unsupported('distribution')

    def _load(self, path):
        data = cfb_find(self.root, path)['data']
        return zlib.decompress(data, -15) if self.compressed else data

    def docinfo(self):
        return parse_records(self._load('DocInfo'))

    def section(self, i):
        if i not in self._sec:
            self._sec[i] = parse_records(self._load('BodyText/' + self.section_names[i]))
        return self._sec[i]

    def sections(self):
        return [self.section(i) for i in range(len(self.section_names))]

    def save(self, out):
        for i, recs in self._sec.items():
            raw = write_records(recs)
            if self.compressed:
                c = zlib.compressobj(9, zlib.DEFLATED, -15)
                raw = c.compress(raw) + c.flush()
            cfb_find(self.root, 'BodyText/' + self.section_names[i])['data'] = raw
        with open(out, 'wb') as f:
            f.write(cfb_write(self.root))


def ctrl_id(rec):
    return rec.data[:4][::-1].decode('latin1')


# ================================================================ paragraph text model
def para_text_rec(ph):
    return next((k for k in ph.kids if k.tag == T_PT), None)


def para_raw(ph):
    t = para_text_rec(ph)
    if t is None:
        return [13]
    return list(struct.unpack('<%dH' % (len(t.data) // 2), t.data[:len(t.data) // 2 * 2]))


def tokens(raw):
    """-> list of [vis_char_or_None, raw_wchars, code_or_None]"""
    out, i = [], 0
    while i < len(raw):
        c = raw[i]
        if c >= 32:
            out.append([chr(c), [c], None]); i += 1
        elif c in CHAR_CTRLS:
            out.append([VIS.get(c), [c], c]); i += 1
        else:
            out.append([VIS.get(c), raw[i:i + 8], c]); i += 8
    return out


def para_ctrls(ph):
    return [k for k in ph.kids if k.tag == T_CTRL]


def units(s):
    b = s.encode('utf-16le', 'surrogatepass')
    return [chr(w) for w in struct.unpack('<%dH' % (len(b) // 2), b)]


def join_units(us):
    return ''.join(us).encode('utf-16le', 'surrogatepass').decode('utf-16le', 'replace')


def para_vis(ph):
    return join_units([t[0] for t in tokens(para_raw(ph)) if t[0] is not None])


def _new_tokens(us):
    out = []
    for u in us:
        if u == '\t':
            out.append(['\t', [9, 0, 0, 0, 0, 0, 0, 9], 9])
        elif u == '\n':
            out.append(['\n', [10], 10])
        elif u == '\r':
            continue
        else:
            out.append([u, [ord(u)], None])
    return out


def replace_tokens(ph, toks, ta, tb, new_us):
    """Replace visible tokens in toks[ta:tb] by new_us; protected controls in the span are kept (after the new text)."""
    kept = [t for t in toks[ta:tb] if t[0] is None]
    new = _new_tokens(new_us)
    a = sum(len(t[1]) for t in toks[:ta])
    b = a + sum(len(t[1]) for t in toks[ta:tb])
    toks2 = toks[:ta] + new + kept + toks[tb:]
    L = sum(len(t[1]) for t in new + kept)
    raw = [w for t in toks2 for w in t[1]]

    def remap(p):
        return p if p <= a else (p + L - (b - a) if p >= b else a + L)

    # PARA_TEXT
    t = para_text_rec(ph)
    if raw == [13] and not [k for k in ph.kids if k.tag == T_CTRL]:
        if t is not None:
            ph.kids.remove(t)
    else:
        data = struct.pack('<%dH' % len(raw), *raw)
        if t is None:
            ph.kids.insert(0, Rec(T_PT, ph.level + 1, data))
        else:
            t.data = data
    counts = {}
    for k in ph.kids:
        if k.tag == T_PCS:
            items = [struct.unpack_from('<II', k.data, i) for i in range(0, len(k.data) - 7, 8)]
            res = []
            for pos, sid in items:
                pos = remap(pos) if pos else 0
                if res and res[-1][0] == pos:
                    res[-1] = (pos, sid)
                else:
                    res.append((pos, sid))
            k.data = b''.join(struct.pack('<II', *x) for x in res); counts[12] = len(res)
        elif k.tag == T_PLS:
            segs, res = [k.data[i:i + 36] for i in range(0, len(k.data) - 35, 36)], []
            for s in segs:
                pos = remap(struct.unpack_from('<I', s)[0])
                if res and struct.unpack_from('<I', res[-1])[0] >= pos and res:
                    continue
                res.append(struct.pack('<I', pos) + s[4:])
            k.data = b''.join(res); counts[16] = len(res)
        elif k.tag == T_PRT:
            items = [struct.unpack_from('<III', k.data, i) for i in range(0, len(k.data) - 11, 12)]
            k.data = b''.join(struct.pack('<III', remap(s), remap(e), g) for s, e, g in items)
    h = bytearray(ph.data)
    n0, mask = struct.unpack_from('<II', h)
    for tok in new:
        if tok[2] is not None:
            mask |= 1 << tok[2]
    struct.pack_into('<II', h, 0, len(raw) | (n0 & 0x80000000), mask)
    for off, v in counts.items():
        struct.pack_into('<H', h, off, v)
    ph.data = bytes(h)


def set_para_text(ph, text):
    toks = tokens(para_raw(ph))
    vpos = [i for i, t in enumerate(toks) if t[0] is not None]
    old = [toks[i][0] for i in vpos]
    new = units(text.replace('\r\n', '\n'))
    if old == new:
        return False
    p = 0
    while p < min(len(old), len(new)) and old[p] == new[p]:
        p += 1
    s = 0
    while s < min(len(old), len(new)) - p and old[-1 - s] == new[-1 - s]:
        s += 1
    if p < len(old) - s:
        ta, tb = vpos[p], vpos[len(old) - s - 1] + 1
    elif p > 0:
        ta = tb = vpos[p - 1] + 1
    elif old:
        ta = tb = vpos[0]
    else:
        ta = tb = max(0, len(toks) - 1) if toks and toks[-1][2] == 13 else len(toks)
    replace_tokens(ph, toks, ta, tb, new[p:len(new) - s])
    return True


# ================================================================ structure walking
def list_paras(kids):
    """Paragraph lists inside a control: [(LIST_HEADER, [PARA_HEADER...]), ...] (searches nested records)."""
    out, i = [], 0
    while i < len(kids):
        k = kids[i]
        if k.tag == T_LIST:
            j = i + 1
            while j < len(kids) and kids[j].tag == T_PH:
                j += 1
            out.append((k, kids[i + 1:j])); i = j
            continue
        if k.tag not in (T_PH, T_PT, T_PCS, T_PLS):
            out.extend(list_paras(k.kids))
        i += 1
    return out


def table_info(ctrl):
    """-> (nrows, ncols, cells) cells: list of dict(row,col,rs,cs,w,h,bf,lh,paras)"""
    kids = ctrl.kids
    ti = next((i for i, k in enumerate(kids) if k.tag == T_TABLE), None)
    if ti is None:
        return 0, 0, []
    nrows, ncols = struct.unpack_from('<HH', kids[ti].data, 4)
    cells = []
    for lh, paras in list_paras(kids[ti + 1:]):
        if len(lh.data) < 34:
            continue
        col, row, cs, rs, w, h = struct.unpack_from('<HHHHII', lh.data, 8)
        bf, = struct.unpack_from('<H', lh.data, 32)
        cells.append(dict(row=row, col=col, rs=max(rs, 1), cs=max(cs, 1), w=w, h=h, bf=bf, lh=lh, paras=paras))
    return nrows, ncols, cells


def para_items(ph):
    """Split a paragraph into ('text', str) and ('ctrl', CTRL_HEADER, code) items in order."""
    toks, ctrls, out, buf, ci = tokens(para_raw(ph)), para_ctrls(ph), [], [], 0
    for vis, raw, code in toks:
        if vis is not None:
            buf.append(vis)
        elif code is not None and code not in CHAR_CTRLS and code not in INLINE_CTRLS:
            if buf:
                out.append(('text', join_units(buf))); buf = []
            if ci < len(ctrls):
                out.append(('ctrl', ctrls[ci], code))
            ci += 1
        elif code in (4,):
            out.append(('fieldend', None, code))
    if buf:
        out.append(('text', join_units(buf)))
    return out


# ================================================================ text
def render_para(ph, md, extras):
    lines, cur = [], ''
    for item in para_items(ph):
        if item[0] == 'text':
            cur += item[1]
        elif item[0] == 'ctrl':
            ctrl = item[1]
            cid = ctrl_id(ctrl)
            if cid == 'tbl ':
                if cur.strip():
                    lines.append(cur)
                cur = ''
                lines.extend(render_table(ctrl, md, extras))
            else:
                for lh, paras in list_paras(ctrl.kids):
                    txt = ' '.join(l for p in paras for l in render_para(p, False, extras) if l.strip())
                    if txt.strip():
                        extras.append('[%s] %s' % (cid.strip(), txt))
    if cur.strip():
        lines.extend(cur.split('\n'))
    return lines


def render_table(ctrl, md, extras):
    nrows, ncols, cells = table_info(ctrl)
    nrows = max([nrows] + [c['row'] + 1 for c in cells]); ncols = max([ncols] + [c['col'] + 1 for c in cells])
    grid = [[''] * ncols for _ in range(nrows)]
    for c in cells:
        parts = [l.strip() for p in c['paras'] for l in render_para(p, False, extras) if l.strip()]
        t = ('<br>' if md else ' ').join(parts).replace('\t', ' ').replace('\n', ' ')
        grid[c['row']][c['col']] = t.replace('|', '\\|') if md else t
    if not md:
        return ['\t'.join(r) for r in grid]
    out = []
    for i, r in enumerate(grid):
        out.append('| ' + ' | '.join(r) + ' |')
        if i == 0:
            out.append('|' + '---|' * ncols)
    return out


def doc_text(doc, md=False):
    doc.check()
    body, extras = [], []
    for recs in doc.sections():
        for ph in recs:
            if ph.tag == T_PH:
                body.extend(render_para(ph, md, extras))
    out = '\n'.join(body)
    if extras:
        out += '\n\n' + SEP + '\n' + '\n'.join(extras)
    return out + '\n'


# ================================================================ slots
def iter_slots(doc):
    doc.check()

    def cells(prefix, ph):
        t = 0
        for ctrl in para_ctrls(ph):
            if ctrl_id(ctrl) != 'tbl ':
                continue
            for c in table_info(ctrl)[2]:
                for cp, cph in enumerate(c['paras']):
                    sid = '%s.t%d.r%d.c%d.p%d' % (prefix, t, c['row'], c['col'], cp)
                    yield sid, cph
                    yield from cells(sid, cph)
            t += 1
    for s, recs in enumerate(doc.sections()):
        for p, ph in enumerate(r for r in recs if r.tag == T_PH):
            yield 's%d.p%d' % (s, p), ph
            yield from cells('s%d.p%d' % (s, p), ph)


# ================================================================ guard
def _struct_sig(recs):
    sig = []
    for r in walk(recs):
        if r.tag in (T_PT,):
            continue
        if r.tag in (T_PCS, T_PLS, T_PRT):
            sig.append((r.tag, r.level, b''))
        elif r.tag == T_PH:
            sig.append((r.tag, r.level, r.data[8:12] + r.data[18:]))
        else:
            sig.append((r.tag, r.level, r.data))
    return sig


def summarize(doc):
    c = {'sections': len(doc.section_names), 'paragraphs': 0, 'tables': 0}
    kinds = {}
    for recs in doc.sections():
        for r in walk(recs):
            if r.tag == T_PH:
                c['paragraphs'] += 1
            elif r.tag == T_CTRL:
                kinds[ctrl_id(r)] = kinds.get(ctrl_id(r), 0) + 1
            elif r.tag == T_TABLE:
                c['tables'] += 1
                c.setdefault('cells', []).append(struct.unpack_from('<HH', r.data, 4))
    c['controls'] = kinds
    return c


def guard(a_path, b_path):
    a, b = Hwp(a_path), Hwp(b_path)
    a.check(); b.check()
    problems = []

    def streams(node, pre=''):
        for k in node.get('kids', []):
            p = pre + k['name']
            if k['type'] == 2:
                yield p, k['data']
            else:
                yield from streams(k, p + '/')
    sa, sb = dict(streams(a.root)), dict(streams(b.root))
    if set(sa) != set(sb):
        problems.append('stream set differs: %s' % sorted(set(sa) ^ set(sb)))
    for name in sorted(set(sa) & set(sb)):
        if not name.startswith('BodyText/') and sa[name] != sb[name]:
            if name == 'DocInfo' and a._load(name) == b._load(name):
                continue
            problems.append('non-text stream changed: %s' % name)
    if a.section_names != b.section_names:
        problems.append('section count differs')
    else:
        for i in range(len(a.section_names)):
            x, y = _struct_sig(a.section(i)), _struct_sig(b.section(i))
            if len(x) != len(y):
                problems.append('section %d: record count %d != %d' % (i, len(x), len(y)))
                continue
            for j, (p, q) in enumerate(zip(x, y)):
                if p != q:
                    problems.append('section %d: record #%d (tag %d) changed' % (i, j, p[0]))
                    break
    sm_a, sm_b = summarize(a), summarize(b)
    if sm_a != sm_b:
        problems.append('summary differs: %s vs %s' % (sm_a, sm_b))
    ta, tb = dict((k, para_vis(v)) for k, v in iter_slots(a)), dict((k, para_vis(v)) for k, v in iter_slots(b))
    changes = [(k, ta[k], tb.get(k)) for k in ta if ta[k] != tb.get(k)]
    return problems, changes, sm_a


# ================================================================ fill
def norm_label(s):
    return re.sub(r'[\s:：]', '', s)


def field_name(ctrl):
    """Field name from CTRL_DATA parameter set: first BSTR item (spec 표 50~52)."""
    cd = next((k for k in ctrl.kids if k.tag == T_CTRLDATA), None)
    if cd is None:
        return None
    d = cd.data
    i = 4
    while i + 4 <= len(d):
        _, typ = struct.unpack_from('<HH', d, i); i += 4
        if typ == 1:
            n, = struct.unpack_from('<H', d, i)
            return d[i + 2:i + 2 + 2 * n].decode('utf-16le', 'replace')
        if typ == 0x8000:
            i += 4          # nested set header; continue scanning its items
            continue
        if typ in (0, 2, 3, 4, 5, 6, 7, 8, 9):
            i += 4
            continue
        return None
    return None


def set_field(ph, idx_ctrl, value):
    """Replace content between the field-start control #idx_ctrl and the next field-end (code 4)."""
    toks = tokens(para_raw(ph))
    ext = [i for i, t in enumerate(toks) if t[2] is not None and t[2] not in CHAR_CTRLS and t[2] not in INLINE_CTRLS]
    start = ext[idx_ctrl]
    end = next((i for i in range(start + 1, len(toks)) if toks[i][2] == 4), None)
    if end is None:
        return False
    replace_tokens(ph, toks, start + 1, end, units(value))
    return True


def fill(doc, sets, checks):
    doc.check()
    filled, missing = [], []
    slots = list(iter_slots(doc))
    tables = []

    def collect(ph):
        for ctrl in para_ctrls(ph):
            if ctrl_id(ctrl) == 'tbl ':
                cells = table_info(ctrl)[2]
                tables.append(cells)
                for c in cells:
                    for p in c['paras']:
                        collect(p)
    for recs in doc.sections():
        for ph in recs:
            if ph.tag == T_PH:
                collect(ph)

    def cell_text(c):
        return ''.join(para_vis(p) for p in c['paras'])

    for label, value in sets:
        key, done = norm_label(label), False
        for cells in tables:
            for c in cells:
                if not key or norm_label(cell_text(c)) != key:
                    continue
                right = next((d for d in cells if d['col'] == c['col'] + c['cs']
                              and d['row'] <= c['row'] < d['row'] + d['rs']), None)
                below = next((d for d in cells if d['row'] == c['row'] + c['rs']
                              and d['col'] <= c['col'] < d['col'] + d['cs']), None)
                target = next((d for d in (right, below) if d is not None and d['paras']
                               and not cell_text(d).strip()), None)
                if target is None:      # neighbours are labels too -> never overwrite them
                    continue
                set_para_text(target['paras'][0], value)
                filled.append((label, 'right' if target is right else 'below', target['row'], target['col']))
                done = True
                break
            if done:
                break
        if not done:
            for sid, ph in slots:
                ext = [c for c in para_items(ph) if c[0] == 'ctrl']
                for n, (_, ctrl, code) in enumerate(ext):
                    if code == 3 and ctrl_id(ctrl).startswith('%') and norm_label(field_name(ctrl) or '') == key:
                        if set_field(ph, n, value):
                            filled.append((label, 'field', sid, ''))
                            done = True
                            break
                if done:
                    break
        if not done:
            missing.append(label)
    for label in checks:
        done = False
        for sid, ph in slots:
            v = para_vis(ph)
            m = re.search(r'□(\s?)' + re.escape(label), v) or re.search(re.escape(label) + r'(\s?)□', v)
            if m:
                i = v.index('□', m.start())
                set_para_text(ph, v[:i] + '■' + v[i + 1:])
                filled.append((label, 'check', sid, ''))
                done = True
                break
        if not done:
            missing.append(label)
    return filled, missing


# ================================================================ HWPX export
def _color(c):
    return '#%02X%02X%02X' % (c & 255, (c >> 8) & 255, (c >> 16) & 255)


def _uncolor(s):
    s = (s or '#000000').lstrip('#')
    if len(s) != 6:
        return 0
    r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return r | (g << 8) | (b << 16)


def read_docinfo(doc):
    recs = list(walk(doc.docinfo()))
    idmap = next(r for r in recs if r.tag == T_IDMAP)
    counts = struct.unpack_from('<%di' % (len(idmap.data) // 4), idmap.data)
    faces_all = []
    for r in recs:
        if r.tag == T_FACE:
            n, = struct.unpack_from('<H', r.data, 1)
            faces_all.append(r.data[3:3 + 2 * n].decode('utf-16le', 'replace'))
    faces, i = [], 0
    for lang in range(7):
        faces.append(faces_all[i:i + counts[1 + lang]]); i += counts[1 + lang]
    cs = []
    for r in recs:
        if r.tag == T_CS:
            d = r.data
            fid = struct.unpack_from('<7H', d, 0)
            size, prop = struct.unpack_from('<iI', d, 42)
            color, = struct.unpack_from('<I', d, 52)
            bf = struct.unpack_from('<H', d, 68)[0] if len(d) >= 70 else 0
            cs.append(dict(fid=fid, size=size, bold=bool(prop & 2), italic=bool(prop & 1), color=color, bf=bf))
    ps = []
    for r in recs:
        if r.tag == T_PS:
            p1, = struct.unpack_from('<I', r.data)
            ps.append(dict(align=(p1 >> 2) & 7))
    bfs = []
    for r in recs:
        if r.tag == T_BF:
            d = r.data
            sides = [struct.unpack_from('<BBI', d, 2 + 6 * k) for k in range(4)]
            fill = None
            ft, = struct.unpack_from('<I', d, 32) if len(d) >= 36 else (0,)
            if ft & 1 and len(d) >= 40:
                fill, = struct.unpack_from('<I', d, 36)
            bfs.append(dict(sides=sides, fill=fill))
    return faces, cs, ps, bfs


def header_xml(faces, cs, ps, bfs, nsec):
    x = ['<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>',
         '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head" '
         'xmlns:hc="http://www.hancom.co.kr/hwpml/2011/core" version="1.4" secCnt="%d">' % nsec,
         '<hh:beginNum page="1" footnote="1" endnote="1" pic="1" tbl="1" equation="1"/><hh:refList>',
         '<hh:fontfaces itemCnt="7">']
    for lang, names in zip(LANGS, faces):
        names = names or ['함초롬바탕']
        x.append('<hh:fontface lang="%s" fontCnt="%d">' % (lang, len(names)))
        x += ['<hh:font id="%d" face=%s type="TTF" isEmbedded="0"/>' % (i, quoteattr(n)) for i, n in enumerate(names)]
        x.append('</hh:fontface>')
    x.append('</hh:fontfaces><hh:borderFills itemCnt="%d">' % len(bfs))
    for i, b in enumerate(bfs):
        x.append('<hh:borderFill id="%d" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0">' % (i + 1))
        for name, (t, w, c) in zip(('left', 'right', 'top', 'bottom'), b['sides']):
            x.append('<hh:%sBorder type="%s" width="%s" color="%s"/>' % (
                name, LINE_TYPES[t] if t < len(LINE_TYPES) else 'SOLID', LINE_WIDTHS[w & 15], _color(c)))
        if b['fill'] is not None:
            x.append('<hc:fillBrush><hc:winBrush faceColor="%s" hatchColor="#000000" alpha="0"/></hc:fillBrush>' % _color(b['fill']))
        x.append('</hh:borderFill>')
    x.append('</hh:borderFills><hh:charProperties itemCnt="%d">' % len(cs))
    for i, c in enumerate(cs):
        x.append('<hh:charPr id="%d" height="%d" textColor="%s" shadeColor="none" useFontSpace="0" '
                 'useKerning="0" symMark="NONE" borderFillIDRef="%d">' % (i, c['size'], _color(c['color']), c['bf'] or 1))
        x.append('<hh:fontRef %s/>' % ' '.join('%s="%d"' % (l.lower() if l != 'LATIN' else 'latin', f)
                                                for l, f in zip(LANGS, c['fid'])))
        # Hangul 2018 draws nothing when spacing/relSz/offset are absent (relSz defaults to 0%).
        # ponytail: ratio/spacing/relSz are fixed defaults, read them from CharShape if 장평/자간 fidelity matters.
        x.append(''.join('<hh:%s hangul="%s" latin="%s" hanja="%s" japanese="%s" other="%s" symbol="%s" user="%s"/>'
                         % ((tag,) + (v,) * 7) for tag, v in
                         (('ratio', 100), ('spacing', 0), ('relSz', 100), ('offset', 0))))
        if c['italic']:
            x.append('<hh:italic/>')
        if c['bold']:
            x.append('<hh:bold/>')
        x.append('<hh:underline type="NONE" shape="SOLID" color="#000000"/><hh:strikeout shape="NONE" color="#000000"/>'
                 '<hh:outline type="NONE"/><hh:shadow type="NONE" color="#C0C0C0" offsetX="10" offsetY="10"/>')
        x.append('</hh:charPr>')
    x.append('</hh:charProperties><hh:tabProperties itemCnt="1"><hh:tabPr id="0" autoTabLeft="0" autoTabRight="0"/>'
             '</hh:tabProperties><hh:paraProperties itemCnt="%d">' % len(ps))
    for i, p in enumerate(ps):
        x.append('<hh:paraPr id="%d" tabPrIDRef="0" condense="0" fontLineHeight="0" snapToGrid="1" '
                 'suppressLineNumbers="0" checked="0"><hh:align horizontal="%s" vertical="BASELINE"/>'
                 '<hh:lineSpacing type="PERCENT" value="160" unit="HWPUNIT"/></hh:paraPr>'
                 % (i, ALIGNS[p['align']] if p['align'] < len(ALIGNS) else 'JUSTIFY'))
    x.append('</hh:paraProperties><hh:styles itemCnt="1"><hh:style id="0" type="PARA" name="바탕글" '
             'engName="Normal" paraPrIDRef="0" charPrIDRef="0" nextStyleIDRef="0" langID="1042" lockForm="0"/>'
             '</hh:styles></hh:refList></hh:head>')
    return ''.join(x)


class Exporter:
    def __init__(self):
        self.dropped = {}

    def drop(self, kind):
        self.dropped[kind] = self.dropped.get(kind, 0) + 1

    def para(self, ph, first=False):
        d = ph.data
        psid, = struct.unpack_from('<H', d, 8)
        pcs = next((k for k in ph.kids if k.tag == T_PCS), None)
        shapes = [struct.unpack_from('<II', pcs.data, i) for i in range(0, len(pcs.data) - 7, 8)] if pcs else [(0, 0)]
        ctrls, ci, pos = para_ctrls(ph), 0, 0
        runs = []  # [cs, [pieces]]

        def cs_at(p):
            cur = shapes[0][1]
            for sp, sid in shapes:
                if sp <= p:
                    cur = sid
            return cur

        def emit(cs, piece):
            if not runs or runs[-1][0] != cs:
                runs.append([cs, []])
            runs[-1][1].append(piece)
        for vis, raw, code in tokens(para_raw(ph)):
            cs = cs_at(pos)
            if code is None:
                emit(cs, ('t', vis))
            elif code == 9:
                emit(cs, ('x', '<hp:tab/>'))
            elif code == 10:
                emit(cs, ('x', '<hp:lineBreak/>'))
            elif code == 30:
                emit(cs, ('x', '<hp:nbSpace/>'))
            elif code == 31:
                emit(cs, ('x', '<hp:fwSpace/>'))
            elif code == 24:
                emit(cs, ('t', '-'))
            elif code not in CHAR_CTRLS and code not in INLINE_CTRLS:
                ctrl = ctrls[ci] if ci < len(ctrls) else None
                ci += 1
                cid = ctrl_id(ctrl) if ctrl else '?'
                if cid == 'secd':
                    emit(cs, ('o', self.secpr(ctrl)))
                elif cid == 'cold':
                    emit(cs, ('o', '<hp:ctrl><hp:colPr id="" type="NEWSPAPER" layout="LEFT" colCount="1" sameSz="1" sameGap="0"/></hp:ctrl>'))
                elif cid == 'tbl ':
                    emit(cs, ('o', self.table(ctrl)))
                else:
                    self.drop(cid.strip())
            pos += len(raw)
        out = ['<hp:p id="0" paraPrIDRef="%d" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">' % psid]
        if not runs:
            runs = [[shapes[0][1], []]]
        for cs, pieces in runs:
            out.append('<hp:run charPrIDRef="%d">' % cs)
            buf = None
            for kind, val in pieces:
                if kind in ('t', 'x'):
                    if buf is None:
                        buf = []
                    buf.append(escape(val) if kind == 't' else val)
                else:
                    if buf is not None:
                        out.append('<hp:t>%s</hp:t>' % ''.join(buf)); buf = None
                    out.append(val)
            if buf is not None:
                out.append('<hp:t>%s</hp:t>' % ''.join(buf))
            out.append('</hp:run>')
        out.append('</hp:p>')
        return ''.join(out)

    def secpr(self, ctrl):
        pd = next((k for k in ctrl.kids if k.tag == T_PAGEDEF), None)
        w, h, l, r, t, b, hd, ft, g, prop = struct.unpack_from('<10I', pd.data) if pd else (
            59528, 84188, 8504, 8504, 5668, 4252, 4252, 4252, 0, 0)
        # Hangul 2018 refuses a secPr holding only pagePr (opens a blank doc); emit the full child set.
        note = ('<hp:autoNumFormat type="DIGIT" userChar="" prefixChar="" suffixChar=")" supscript="0"/>'
                '<hp:noteLine length="-1" type="SOLID" width="0.12 mm" color="#000000"/>'
                '<hp:noteSpacing betweenNotes="283" belowLine="567" aboveLine="850"/>'
                '<hp:numbering type="CONTINUOUS" newNum="1"/>')
        pbf = ''.join('<hp:pageBorderFill type="%s" borderFillIDRef="1" textBorder="PAPER" headerInside="0" '
                      'footerInside="0" fillArea="PAPER"><hp:offset left="1417" right="1417" top="1417" bottom="1417"/>'
                      '</hp:pageBorderFill>' % k for k in ('BOTH', 'EVEN', 'ODD'))
        return ('<hp:secPr id="" textDirection="HORIZONTAL" spaceColumns="1134" tabStop="8000" tabStopVal="4000" '
                'tabStopUnit="HWPUNIT" outlineShapeIDRef="1" memoShapeIDRef="0" textVerticalWidthHead="0" masterPageCnt="0">'
                '<hp:grid lineGrid="0" charGrid="0" wonggojiFormat="0"/>'
                '<hp:startNum pageStartsOn="BOTH" page="0" pic="0" tbl="0" equation="0"/>'
                '<hp:visibility hideFirstHeader="0" hideFirstFooter="0" hideFirstMasterPage="0" border="SHOW_ALL" '
                'fill="SHOW_ALL" hideFirstPageNum="0" hideFirstEmptyLine="0" showLineNumber="0"/>'
                '<hp:lineNumberShape restartType="0" countBy="0" distance="0" startNumber="0"/>'
                '<hp:pagePr landscape="%s" width="%d" height="%d" gutterType="LEFT_ONLY">'
                '<hp:margin header="%d" footer="%d" gutter="%d" left="%d" right="%d" top="%d" bottom="%d"/>'
                '</hp:pagePr>'
                '<hp:footNotePr>%s<hp:placement place="EACH_COLUMN" beneathText="0"/></hp:footNotePr>'
                '<hp:endNotePr>%s<hp:placement place="END_OF_DOCUMENT" beneathText="0"/></hp:endNotePr>%s</hp:secPr>'
                % ('NARROWLY' if prop & 1 else 'WIDELY', w, h, hd, ft, g, l, r, t, b, note, note, pbf))

    def table(self, ctrl):
        nrows, ncols, cells = table_info(ctrl)
        tbl = next(k for k in ctrl.kids if k.tag == T_TABLE)
        spacing, ml, mr, mt, mb = struct.unpack_from('<h4H', tbl.data, 8)
        bf, = struct.unpack_from('<H', tbl.data, 18 + 2 * nrows)
        prop, = struct.unpack_from('<I', ctrl.data, 4)
        w, h = struct.unpack_from('<II', ctrl.data, 16)
        x = ['<hp:tbl id="0" zOrder="0" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" '
             'lock="0" dropcapstyle="None" pageBreak="CELL" repeatHeader="0" rowCnt="%d" colCnt="%d" '
             'cellSpacing="%d" borderFillIDRef="%d" noAdjust="0">' % (nrows, ncols, spacing, bf or 1),
             '<hp:sz width="%d" widthRelTo="ABSOLUTE" height="%d" heightRelTo="ABSOLUTE" protect="0"/>' % (w, h),
             '<hp:pos treatAsChar="%d" affectLSpacing="0" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" '
             'vertRelTo="PARA" horzRelTo="COLUMN" vertAlign="TOP" horzAlign="LEFT" vertOffset="0" horzOffset="0"/>' % (prop & 1),
             '<hp:outMargin left="0" right="0" top="0" bottom="0"/>',
             '<hp:inMargin left="%d" right="%d" top="%d" bottom="%d"/>' % (ml, mr, mt, mb)]
        for r in sorted({c['row'] for c in cells}):
            x.append('<hp:tr>')
            for c in sorted((c for c in cells if c['row'] == r), key=lambda c: c['col']):
                va = ['TOP', 'CENTER', 'BOTTOM'][min(2, (struct.unpack_from('<I', c['lh'].data, 4)[0] >> 5) & 3)]
                cm = struct.unpack_from('<4H', c['lh'].data, 24)
                x.append('<hp:tc name="" header="0" hasMargin="0" protect="0" editable="0" dirty="0" borderFillIDRef="%d">'
                         '<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="%s" linkListIDRef="0" '
                         'linkListNextIDRef="0" textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0">' % (c['bf'] or 1, va))
                x += [self.para(p) for p in c['paras']]
                x.append('</hp:subList><hp:cellAddr colAddr="%d" rowAddr="%d"/><hp:cellSpan colSpan="%d" rowSpan="%d"/>'
                         '<hp:cellSz width="%d" height="%d"/><hp:cellMargin left="%d" right="%d" top="%d" bottom="%d"/>'
                         '</hp:tc>' % ((c['col'], c['row'], c['cs'], c['rs'], c['w'], c['h']) + cm))
            x.append('</hp:tr>')
        x.append('</hp:tbl>')
        return ''.join(x)


NS_HS, NS_HP = 'http://www.hancom.co.kr/hwpml/2011/section', 'http://www.hancom.co.kr/hwpml/2011/paragraph'


def tohwpx(in_path, out_path):
    doc = Hwp(in_path)
    doc.check()
    faces, cs, ps, bfs = read_docinfo(doc)
    ex = Exporter()
    secs = []
    for recs in doc.sections():
        paras = [ex.para(ph) for ph in recs if ph.tag == T_PH]
        secs.append('<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><hs:sec xmlns:hs="%s" xmlns:hp="%s">%s</hs:sec>'
                    % (NS_HS, NS_HP, ''.join(paras)))
    manifest = ''.join('<opf:item id="section%d" href="Contents/section%d.xml" media-type="application/xml"/>' % (i, i)
                       for i in range(len(secs)))
    spine = ''.join('<opf:itemref idref="section%d" linear="yes"/>' % i for i in range(len(secs)))
    with zipfile.ZipFile(out_path, 'w') as z:
        z.writestr(zipfile.ZipInfo('mimetype'), 'application/hwp+zip', compress_type=zipfile.ZIP_STORED)
        z.writestr('version.xml', '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><hv:HCFVersion '
                   'xmlns:hv="http://www.hancom.co.kr/hwpml/2011/version" tagetApplication="WORDPROCESSOR" major="5" '
                   'minor="1" micro="0" buildNumber="0" os="1" xmlVersion="1.4" application="hwp5.py" appVersion="1"/>',
                   compress_type=zipfile.ZIP_DEFLATED)
        z.writestr('META-INF/container.xml', '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><ocf:container '
                   'xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container"><ocf:rootfiles><ocf:rootfile '
                   'full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/></ocf:rootfiles>'
                   '</ocf:container>', compress_type=zipfile.ZIP_DEFLATED)
        z.writestr('Contents/content.hpf', '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><opf:package '
                   'xmlns:opf="http://www.idpf.org/2007/opf/" version="" unique-identifier="" id=""><opf:metadata/>'
                   '<opf:manifest><opf:item id="header" href="Contents/header.xml" media-type="application/xml"/>%s'
                   '</opf:manifest><opf:spine><opf:itemref idref="header" linear="yes"/>%s</opf:spine></opf:package>'
                   % (manifest, spine), compress_type=zipfile.ZIP_DEFLATED)
        z.writestr('Contents/header.xml', header_xml(faces, cs, ps, bfs, len(secs)), compress_type=zipfile.ZIP_DEFLATED)
        for i, s in enumerate(secs):
            z.writestr('Contents/section%d.xml' % i, s, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr('settings.xml', '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><ha:HWPApplicationSetting '
                   'xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app"/>', compress_type=zipfile.ZIP_DEFLATED)
    return ex.dropped


# ================================================================ HWPX import
def _ln(tag):
    return tag.rsplit('}', 1)[-1]


def _kids(el, name):
    return [k for k in el if _ln(k.tag) == name]


def _find(el, name):
    return next((k for k in el.iter() if _ln(k.tag) == name), None)


def _int(el, attr, default=0):
    try:
        return int(el.get(attr, default))
    except (TypeError, ValueError):
        return default


def _wstr(s):
    b = s.encode('utf-16le')
    return struct.pack('<H', len(b) // 2) + b


def _ctrl_chars(code, cid):
    a, b = struct.unpack('<2H', cid[::-1].encode('latin1'))
    return [code, a, b, 0, 0, 0, 0, code]


class Importer:
    def __init__(self, cs_map, ps_map, bf_map):
        self.cs_map, self.ps_map, self.bf_map = cs_map, ps_map, bf_map
        self.dropped = {}
        self.iid = 0

    def para(self, p, level, last, sec_first=False):
        raw, shapes, ctrls, mask = [], [], [], 0

        def shape(cs):
            if not shapes or shapes[-1][1] != cs:
                if shapes and shapes[-1][0] == len(raw):
                    shapes[-1] = (len(raw), cs)
                else:
                    shapes.append((len(raw), cs))
        for run in _kids(p, 'run'):
            cs = self.cs_map.get(run.get('charPrIDRef'), 0)
            for el in run:
                n = _ln(el.tag)
                if n == 'secPr':
                    shape(cs); raw.extend(_ctrl_chars(2, 'secd')); mask |= 4
                    ctrls.append(self.secd(el, level + 1))
                elif n == 'ctrl' and _find(el, 'colPr') is not None:
                    shape(cs); raw.extend(_ctrl_chars(2, 'cold')); mask |= 4
                    ctrls.append(Rec(T_CTRL, level + 1, b'dloc' + struct.pack('<HHHBBI', 0x1004, 0, 0, 0, 0, 0)))
                elif n == 'tbl':
                    shape(cs); raw.extend(_ctrl_chars(11, 'tbl ')); mask |= 1 << 11
                    ctrls.append(self.table(el, level + 1))
                elif n == 't':
                    shape(cs)
                    raw.extend(struct.unpack('<%dH' % len(units(el.text or '')), (el.text or '').encode('utf-16le')))
                    for sub in el:
                        sn = _ln(sub.tag)
                        if sn == 'tab':
                            raw.extend([9, 0, 0, 0, 0, 0, 0, 9]); mask |= 1 << 9
                        elif sn == 'lineBreak':
                            raw.append(10); mask |= 1 << 10
                        elif sn == 'nbSpace':
                            raw.append(30); mask |= 1 << 30
                        elif sn == 'fwSpace':
                            raw.append(31); mask |= 1 << 31
                        else:
                            self.dropped[sn] = self.dropped.get(sn, 0) + 1
                        t = sub.tail or ''
                        raw.extend(struct.unpack('<%dH' % len(units(t)), t.encode('utf-16le')))
                else:
                    self.dropped[n] = self.dropped.get(n, 0) + 1
        if not shapes:
            shapes = [(0, self.cs_map.get(_kids(p, 'run')[0].get('charPrIDRef') if _kids(p, 'run') else None, 0))]
        shapes[0] = (0, shapes[0][1])
        raw.append(13)
        self.iid += 1
        hdr = struct.pack('<IIHBBHHHIH', len(raw) | (0x80000000 if last else 0), mask,
                          self.ps_map.get(p.get('paraPrIDRef'), 0), 0, 0, len(shapes), 0, 1, 0, 0)
        kids = []
        if raw != [13]:
            kids.append(Rec(T_PT, level + 1, struct.pack('<%dH' % len(raw), *raw)))
        kids.append(Rec(T_PCS, level + 1, b''.join(struct.pack('<II', *s) for s in shapes)))
        kids.append(Rec(T_PLS, level + 1, struct.pack('<IiiiiiiiI', 0, 0, 1000, 1000, 850, 600, 0, 0, 0x60000)))
        kids.extend(ctrls)
        return Rec(T_PH, level, hdr, kids)

    def paras(self, parent, level):
        ps = _kids(parent, 'p')
        return [self.para(p, level, i == len(ps) - 1) for i, p in enumerate(ps)]

    def secd(self, el, level):
        pp = _find(el, 'pagePr')
        m = _find(el, 'margin') if pp is not None else None
        g = lambda e, a, d: _int(e, a, d) if e is not None else d
        page = struct.pack('<10I', g(pp, 'width', 59528), g(pp, 'height', 84188), g(m, 'left', 8504), g(m, 'right', 8504),
                           g(m, 'top', 5668), g(m, 'bottom', 4252), g(m, 'header', 4252), g(m, 'footer', 4252),
                           g(m, 'gutter', 0), 1 if pp is not None and pp.get('landscape') == 'NARROWLY' else 0)
        fn = struct.pack('<IHHHHhhhhBBI', 0, 0, 0, 0x29, 1, -1, 0x237, 0x237, 0x352, 1, 0, 0)[:28]
        fn = fn + b'\0' * (28 - len(fn))
        pbf = struct.pack('<IhhhhH', 1, 0x589, 0x589, 0x589, 0x589, 1)
        data = b'dces' + struct.pack('<IhhhIHHHHHH', 0, 1134, 0, 0, 8000, 0, 0, 0, 0, 0, 0) + b'\0' * 8
        kids = [Rec(T_PAGEDEF, level + 1, page), Rec(T_FNSHAPE, level + 1, fn), Rec(T_FNSHAPE, level + 1, fn)]
        kids += [Rec(T_PBF, level + 1, pbf) for _ in range(3)]
        return Rec(T_CTRL, level, data, kids)

    def table(self, el, level):
        nrows, ncols = _int(el, 'rowCnt', 1), _int(el, 'colCnt', 1)
        sz, im = _find(el, 'sz'), _find(el, 'inMargin')
        pos = _find(el, 'pos')
        w, h = (_int(sz, 'width'), _int(sz, 'height')) if sz is not None else (0, 0)
        ml, mr, mt, mb = [(_int(im, a, 141) if im is not None else 141) for a in ('left', 'right', 'top', 'bottom')]
        treat = 1 if pos is None or pos.get('treatAsChar', '1') == '1' else 0
        self.iid += 1
        common = (b' lbt' + struct.pack('<IiiIIi4hIi', 0x082A2310 | treat, 0, 0, w, h, 0, 0, 0, 0, 0, self.iid, 0)
                  + struct.pack('<H', 0))
        cells, rowsizes = [], [0] * nrows
        for tr in _kids(el, 'tr'):
            for tc in _kids(tr, 'tc'):
                # direct children only: a nested table inside subList has its own cellAddr/cellSpan
                addr, span, csz, cm = [next(iter(_kids(tc, n)), None) for n in ('cellAddr', 'cellSpan', 'cellSz', 'cellMargin')]
                col, row = _int(addr, 'colAddr'), _int(addr, 'rowAddr')
                cs, rs = (_int(span, 'colSpan', 1), _int(span, 'rowSpan', 1)) if span is not None else (1, 1)
                cw, chh = (_int(csz, 'width'), _int(csz, 'height')) if csz is not None else (0, 0)
                marg = [(_int(cm, a, 141) if cm is not None else 141) for a in ('left', 'right', 'top', 'bottom')]
                sub = next(iter(_kids(tc, 'subList')), None)
                va = {'TOP': 0, 'CENTER': 1, 'BOTTOM': 2}.get(sub.get('vertAlign') if sub is not None else 'CENTER', 1)
                paras = self.paras(sub if sub is not None else tc, level + 1)
                lh = (struct.pack('<HHI', len(paras), 0, va << 5)
                      + struct.pack('<HHHHII4HH', col, row, cs, rs, cw, chh, *marg, self.bf_map.get(tc.get('borderFillIDRef'), 1))
                      + struct.pack('<I', cw) + b'\0' * 9)
                cells.append((row, col, Rec(T_LIST, level + 1, lh), paras))
                if row < nrows:
                    rowsizes[row] += 1
        cells.sort(key=lambda c: (c[0], c[1]))
        tdata = (struct.pack('<IHHh4H', 0x0400000E, nrows, ncols, _int(el, 'cellSpacing'), ml, mr, mt, mb)
                 + struct.pack('<%dH' % nrows, *rowsizes) + struct.pack('<HH', self.bf_map.get(el.get('borderFillIDRef'), 1), 0))
        kids = [Rec(T_TABLE, level + 1, tdata)]
        for _, _, lh, paras in cells:
            kids.append(lh); kids.extend(paras)
        return Rec(T_CTRL, level, common, kids)


def fromhwpx(in_path, out_path):
    z = zipfile.ZipFile(in_path)
    names = z.namelist()
    head = ET.fromstring(z.read('Contents/header.xml'))
    sec_names = sorted((n for n in names if re.fullmatch(r'Contents/section\d+\.xml', n)),
                       key=lambda n: int(re.findall(r'\d+', n)[-1]))
    # --- fonts
    faces = {l: [] for l in LANGS}
    for ff in (k for k in head.iter() if _ln(k.tag) == 'fontface'):
        lang = ff.get('lang', 'HANGUL').upper()
        if lang in faces:
            faces[lang] = [(f.get('id'), f.get('face', '')) for f in _kids(ff, 'font')]
    for l in LANGS:
        faces[l] = faces[l] or [('0', '함초롬바탕')]
    font_idx = {l: {fid: i for i, (fid, _) in enumerate(faces[l])} for l in LANGS}
    # --- border fills (1-based)
    bf_els = [k for k in head.iter() if _ln(k.tag) == 'borderFill']
    bf_map = {e.get('id'): i + 1 for i, e in enumerate(bf_els)}
    bf_recs = []
    for e in bf_els:
        d = struct.pack('<H', 0)
        for side in ('left', 'right', 'top', 'bottom'):
            s = _find(e, side + 'Border')
            t = LINE_TYPES.index(s.get('type')) if s is not None and s.get('type') in LINE_TYPES else 0
            w = LINE_WIDTHS.index(s.get('width')) if s is not None and s.get('width') in LINE_WIDTHS else 0
            d += struct.pack('<BBI', t, w, _uncolor(s.get('color') if s is not None else None))
        d += struct.pack('<BBI', 0, 0, 0)
        wb = _find(e, 'winBrush')
        d += struct.pack('<IIIi', 1, _uncolor(wb.get('faceColor')), 0, -1) + b'\0' * 5 if wb is not None else struct.pack('<II', 0, 0)
        bf_recs.append(d)
    if not bf_recs:
        bf_recs = [struct.pack('<H', 0) + struct.pack('<BBI', 0, 0, 0) * 5 + struct.pack('<II', 0, 0)]
    # --- char shapes
    cs_els = [k for k in head.iter() if _ln(k.tag) == 'charPr']
    cs_map = {e.get('id'): i for i, e in enumerate(cs_els)}
    cs_recs = []
    for e in cs_els or [ET.Element('charPr', height='1000')]:
        fr = _find(e, 'fontRef')
        fids = [font_idx[l].get(fr.get(l.lower()) if fr is not None else '0', 0) for l in LANGS]
        prop = (1 if _find(e, 'italic') is not None else 0) | (2 if _find(e, 'bold') is not None else 0)
        cs_recs.append(struct.pack('<7H7B7b7B7b', *fids, *[100] * 7, *[0] * 7, *[100] * 7, *[0] * 7)
                       + struct.pack('<iIbbIIIIHI', _int(e, 'height', 1000), prop, 10, 10, _uncolor(e.get('textColor')),
                                     0, 0xFFFFFFFF, 0xC0C0C0, bf_map.get(e.get('borderFillIDRef'), 1) if bf_els else 1, 0))
    # --- para shapes
    ps_els = [k for k in head.iter() if _ln(k.tag) == 'paraPr']
    ps_map = {e.get('id'): i for i, e in enumerate(ps_els)}
    ps_recs = []
    for e in ps_els or [ET.Element('paraPr')]:
        al = _find(e, 'align')
        a = ALIGNS.index(al.get('horizontal')) if al is not None and al.get('horizontal') in ALIGNS else 0
        ps_recs.append(struct.pack('<Iiiiiii', 0x180 | (a << 2), 0, 0, 0, 0, 0, 160)
                       + struct.pack('<HHH4hIII', 0, 0, 1, 0, 0, 0, 0, 0, 0, 160))
    # --- sections
    imp = Importer(cs_map, ps_map, bf_map)
    sections = []
    for n in sec_names:
        sec = ET.fromstring(z.read(n))
        sections.append(imp.paras(sec, 0) or [imp.para(ET.Element('p'), 0, True)])
    # --- DocInfo
    di = [Rec(T_DOCPROP, 0, struct.pack('<7HIII', len(sections), 1, 1, 1, 1, 1, 1, 0, 0, 0))]
    counts = [0] + [len(faces[l]) for l in LANGS] + [len(bf_recs), len(cs_recs), 1, 0, 0, len(ps_recs), 1, 0, 0, 0]
    di.append(Rec(T_IDMAP, 0, struct.pack('<18i', *counts)))
    for l in LANGS:
        di += [Rec(T_FACE, 1, b'\0' + _wstr(name)) for _, name in faces[l]]
    di += [Rec(T_BF, 1, d) for d in bf_recs]
    di += [Rec(T_CS, 1, d) for d in cs_recs]
    di.append(Rec(T_TABDEF, 1, b'\0' * 8))
    di += [Rec(T_PS, 1, d) for d in ps_recs]
    di.append(Rec(T_STYLE, 1, _wstr('바탕글') + _wstr('Normal') + struct.pack('<BBhHH', 0, 0, 0x412, 0, 0) + b'\0\0'))
    di.append(Rec(T_COMPAT, 0, b'\0' * 4))
    di.append(Rec(T_LAYOUT, 1, b'\0' * 20))

    def comp(b):
        c = zlib.compressobj(9, zlib.DEFLATED, -15)
        return c.compress(b) + c.flush()
    fh = b'HWP Document File'.ljust(32, b'\0') + struct.pack('<III', 0x05000304, 1, 0)
    fh = fh.ljust(256, b'\0')
    preview = []
    for recs in sections:
        preview += [para_vis(ph) for ph in recs]
    root = {'name': 'Root Entry', 'type': 5, 'kids': [
        {'name': 'FileHeader', 'type': 2, 'data': fh},
        {'name': 'DocInfo', 'type': 2, 'data': comp(write_records(di))},
        {'name': 'BodyText', 'type': 1, 'kids': [
            {'name': 'Section%d' % i, 'type': 2, 'data': comp(write_records(s))} for i, s in enumerate(sections)]},
        {'name': 'PrvText', 'type': 2, 'data': '\r\n'.join(preview)[:1023].encode('utf-16le')},
    ]}
    with open(out_path, 'wb') as f:
        f.write(cfb_write(root))
    return imp.dropped


# ================================================================ CLI
def _pairs(items, what):
    out = []
    for s in items or []:
        if '=' not in s:
            raise Fail('%s needs KEY=VALUE: %r' % (what, s))
        out.append(tuple(s.split('=', 1)))
    return out


def cmd_edit(a):
    doc = Hwp(a.input)
    doc.check()
    sets = _pairs(a.set, '--set')
    if a.values:
        with open(a.values, encoding='utf-8') as f:
            sets += list(json.load(f).items())
    slots = dict(iter_slots(doc))
    bad = [k for k, _ in sets if k not in slots]
    if bad:
        for k in bad:
            print('UNKNOWN', k)
        return 1
    changed = 0
    for k, v in sets:
        changed += set_para_text(slots[k], v)
    for old, new in _pairs(a.replace, '--replace'):
        hit = 0
        for k, ph in slots.items():
            v = para_vis(ph)
            if old in v:
                hit += 1
                changed += set_para_text(ph, v.replace(old, new))
        if not hit:
            print('NOMATCH', old)
            return 1
    doc.save(a.output)
    print('CHANGED', changed)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog='hwp5.py', description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('info'); p.add_argument('input')
    p = sub.add_parser('text'); p.add_argument('input'); p.add_argument('--md', action='store_true')
    p = sub.add_parser('slots'); p.add_argument('input'); p.add_argument('--json')
    p = sub.add_parser('edit'); p.add_argument('input'); p.add_argument('output')
    p.add_argument('--set', action='append'); p.add_argument('--replace', action='append'); p.add_argument('--values')
    p = sub.add_parser('guard'); p.add_argument('orig'); p.add_argument('edited')
    p = sub.add_parser('fill'); p.add_argument('input'); p.add_argument('output')
    p.add_argument('--set', action='append'); p.add_argument('--check', action='append', default=[])
    p.add_argument('--allow-missing', action='store_true')
    p = sub.add_parser('tohwpx'); p.add_argument('input'); p.add_argument('output')
    p = sub.add_parser('fromhwpx'); p.add_argument('input'); p.add_argument('output')
    a = ap.parse_args(argv)
    out = sys.stdout
    try:
        if a.cmd == 'info':
            doc = Hwp(a.input)
            print('version', doc.version)
            print('compressed', 'yes' if doc.compressed else 'no')
            print('encrypted', 'yes' if doc.encrypted else 'no')
            print('distribution', 'yes' if doc.distribution else 'no')
            print('sections', len(doc.section_names))
            return 0
        if a.cmd == 'text':
            out.write(doc_text(Hwp(a.input), a.md))
            return 0
        if a.cmd == 'slots':
            items = [{'id': k, 'text': para_vis(v)} for k, v in iter_slots(Hwp(a.input))]
            if a.json:
                with open(a.json, 'w', encoding='utf-8') as f:
                    json.dump(items, f, ensure_ascii=False, indent=1)
            for it in items:
                print('%s\t%s' % (it['id'], it['text'].replace('\n', '\\n').replace('\t', '\\t')))
            return 0
        if a.cmd == 'edit':
            return cmd_edit(a)
        if a.cmd == 'guard':
            problems, changes, sm = guard(a.orig, a.edited)
            print('structure sections=%d paragraphs=%d tables=%d controls=%s' % (
                sm['sections'], sm['paragraphs'], sm['tables'], sm['controls']))
            for k, o, n in changes:
                print('TEXT %s: %r -> %r' % (k, o, n))
            for pr in problems:
                print('STRUCTURE', pr)
            print('OK' if not problems else 'FAIL')
            return 1 if problems else 0
        if a.cmd == 'fill':
            doc = Hwp(a.input)
            filled, missing = fill(doc, _pairs(a.set, '--set'), a.check)
            for f in filled:
                print('FILLED %s %s %s %s' % f)
            for m in missing:
                print('MISSING', m)
            if missing and not a.allow_missing:
                return 1
            doc.save(a.output)
            return 0
        if a.cmd == 'tohwpx':
            for k, v in sorted(tohwpx(a.input, a.output).items()):
                print('DROPPED', k, v)
            return 0
        if a.cmd == 'fromhwpx':
            for k, v in sorted(fromhwpx(a.input, a.output).items()):
                print('DROPPED', k, v)
            return 0
    except Unsupported as e:
        print('UNSUPPORTED', e)
        return 2
    except Fail as e:
        print('ERROR', e, file=sys.stderr)
        return 3


if __name__ == '__main__':
    sys.exit(main())
