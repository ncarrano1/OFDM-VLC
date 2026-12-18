"""Tiny KiCad 10 schematic writer used to draw the ofdm_vlc sheets by hand-placed coordinates.

Features: symbols from a cached lib (libcache.json), wires, local/hierarchical labels, power symbols,
no-connects, text notes, hierarchical sheet symbols with pins, automatic junctions, and checks for
overlapping text/bodies and redundant (overlapping collinear) wires.
All coordinates are mm, schematic Y grows downward. Keep positions on the 1.27 mm grid."""
import json, math, os, re, uuid

HERE = os.path.dirname(__file__)
LIB = json.load(open(os.path.join(HERE, 'libcache.json')))
PROJECT = 'ofdm_vlc'
NS = uuid.UUID('6f1c1f7e-3d4b-4d2f-9a6e-0f9a1e0c0b10')
CHAR_W = 1.2       # approx advance of one 1.27 mm stroke-font character incl. spacing (mm)
TEXT_H = 1.27


def uid(*parts):
    return str(uuid.uuid5(NS, '/'.join(str(p) for p in parts)))


def g(v):
    """Round to the 0.01 mm grid used in the file."""
    return round(v + 0.0, 4)


def _block(t, i):
    d = 0
    for k in range(i, len(t)):
        if t[k] == '(':
            d += 1
        elif t[k] == ')':
            d -= 1
            if d == 0:
                return t[i:k + 1]


def lib_pins(lib_id):
    """{unit: [dict(num,name,type,x,y,a,len)]}; unit-0 pins are common to all units."""
    txt = LIB[lib_id]
    base = lib_id.split(':', 1)[1]
    out = {}
    for m in re.finditer(r'\(symbol "' + re.escape(base) + r'_(\d+)_(\d+)"', txt):
        sub = _block(txt, m.start())
        u = int(m.group(1))
        for pm in re.finditer(r'\(pin (\w+) (\w+)', sub):
            pb = _block(sub, pm.start())
            at = re.search(r'\(at ([-\d.]+) ([-\d.]+) ?([-\d.]*)\)', pb).groups()
            out.setdefault(u, []).append(dict(
                num=re.search(r'\(number "([^"]*)"', pb).group(1),
                name=re.search(r'\(name "([^"]*)"', pb).group(1),
                type=pm.group(1), x=float(at[0]), y=float(at[1]), a=int(float(at[2] or 0)),
                len=float(re.search(r'\(length ([\d.]+)\)', pb).group(1))))
    return out


def rot(x, y, r):
    """Library (Y-up) offset -> schematic (Y-down) offset for symbol rotation r (deg, CCW on screen)."""
    x, y = x, -y
    for _ in range((r // 90) % 4):
        x, y = y, -x
    return x, y


DIRS = {0: (1, 0), 90: (0, -1), 180: (-1, 0), 270: (0, 1)}  # screen direction of an angle


def esc(s):
    return s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')


class Sheet:
    def __init__(self, name, file, paper='A4', title='', comment=''):
        self.name, self.file, self.paper, self.title, self.comment = name, file, paper, title, comment
        self.syms, self.wires, self.labels, self.hlabels, self.ncs, self.texts = [], [], [], [], [], []
        self.sheets = []          # child sheet symbols (root only)
        self.pwr_n = 0
        self.path = None          # instance path, set by the project
        self.extra_junctions = []

    # ------------------------------------------------------------------ symbols
    def part(self, lib_id, ref, value, x, y, r=0, unit=1, fp='', lcsc=None, ref_at=None, val_at=None,
             dnp=False, in_bom=True, hide_val=False, hide_ref=False):
        """ref_at/val_at: (dx, dy, justify) relative to the symbol origin; justify in left/right/center."""
        s = dict(lib_id=lib_id, ref=ref, value=value, x=g(x), y=g(y), r=r, unit=unit, fp=fp, lcsc=lcsc,
                 ref_at=ref_at, val_at=val_at, dnp=dnp, in_bom=in_bom, hide_val=hide_val, hide_ref=hide_ref)
        self.syms.append(s)
        return s

    def pins_of(self, s):
        allp = lib_pins(s['lib_id'])
        ps = allp.get(0, []) + allp.get(s['unit'], [])
        out = {}
        for p in ps:
            dx, dy = rot(p['x'], p['y'], s['r'])
            a = (p['a'] + s['r']) % 360
            out.setdefault(p['num'], []).append(dict(p, X=g(s['x'] + dx), Y=g(s['y'] + dy), A=a))
        return out

    def pin(self, ref, num, unit=None):
        for s in self.syms:
            if s['ref'] == ref and (unit is None or s['unit'] == unit):
                ps = self.pins_of(s)
                if num in ps:
                    p = ps[num][0]
                    return (p['X'], p['Y'])
        raise KeyError(f'{self.name}: {ref} pin {num}')

    def pin_out(self, ref, num, unit=None):
        """Unit vector pointing away from the symbol body at that pin."""
        for s in self.syms:
            if s['ref'] == ref and (unit is None or s['unit'] == unit):
                ps = self.pins_of(s)
                if num in ps:
                    a = (ps[num][0]['A'] + 180) % 360
                    return DIRS[a]
        raise KeyError(ref + num)

    def power(self, kind, x, y, r=0):
        """kind: GND, +3V3, +3.3VA, VBUS, PWR_FLAG."""
        self.pwr_n += 1
        ref = ('#FLG' if kind == 'PWR_FLAG' else '#PWR') + f'{self.name[:3].upper()}{self.pwr_n:02d}'
        up = kind != 'GND'
        va = (0, -3.81 if kind != 'PWR_FLAG' else -3.3, 'center') if up else (0, 3.81, 'center')
        if r == 180 and kind == 'GND':
            va = (0, -3.81, 'center')
        if r == 180 and kind not in ('GND', 'PWR_FLAG'):
            va = (0, 3.81, 'center')
        # sideways symbols: text beyond the symbol, horizontal
        left = (kind == 'GND' and r == 270) or (kind != 'GND' and r == 90)
        right = (kind == 'GND' and r == 90) or (kind != 'GND' and r == 270)
        if left:
            va = (-3.81, 0, 'right')
        if right:
            va = (3.81, 0, 'left')
        return self.part('power:' + kind, ref, kind, x, y, r=r, val_at=va, hide_ref=True, in_bom=False)

    # ------------------------------------------------------------------ wires & labels
    def wire(self, *pts):
        pts = [(g(a), g(b)) for a, b in pts]
        for p, q in zip(pts, pts[1:]):
            if p == q:
                continue
            assert p[0] == q[0] or p[1] == q[1], f'{self.name}: non-orthogonal wire {p}->{q}'
            self.wires.append((p, q))

    def stub(self, ref, num, length=2.54, unit=None):
        """Short wire straight out of a pin; returns the far end."""
        x, y = self.pin(ref, num, unit)
        dx, dy = self.pin_out(ref, num, unit)
        e = (g(x + dx * length), g(y + dy * length))
        self.wire((x, y), e)
        return e

    def label(self, name, x, y, a=0):
        self.labels.append(dict(name=name, x=g(x), y=g(y), a=a))

    def hlabel(self, name, x, y, a=0, shape='bidirectional'):
        self.hlabels.append(dict(name=name, x=g(x), y=g(y), a=a, shape=shape))

    def nc(self, x, y):
        self.ncs.append((g(x), g(y)))

    def text(self, s, x, y, size=1.27, bold=False):
        self.texts.append(dict(s=s, x=g(x), y=g(y), size=size, bold=bold))

    def junction(self, x, y):
        self.extra_junctions.append((g(x), g(y)))

    # ------------------------------------------------------------------ geometry for checks
    def _pin_points(self):
        pts = []
        for s in self.syms:
            for num, lst in self.pins_of(s).items():
                for p in lst:
                    pts.append((p['X'], p['Y']))
        return pts

    def junctions(self):
        """Points where >= 3 connections meet, or a wire/pin end lands mid-wire."""
        ends = {}
        for p, q in self.wires:
            for e in (p, q):
                ends[e] = ends.get(e, 0) + 1
        pinpts = set(self._pin_points())
        lblpts = {(l['x'], l['y']) for l in self.labels + self.hlabels}
        js = set(self.extra_junctions)
        cand = set(ends) | pinpts
        for c in cand:
            n = ends.get(c, 0) + (1 if c in pinpts else 0)
            mid = sum(1 for p, q in self.wires if _on_interior(c, p, q))
            if n + 2 * mid >= 3 and (n + mid) >= 2:
                js.add(c)
        return sorted(js)

    def boxes(self):
        """(kind, owner, x0, y0, x1, y1) for text and bodies."""
        out = []
        for s in self.syms:
            pins = [p for lst in self.pins_of(s).values() for p in lst]
            if s['lib_id'].startswith('power:'):
                pins = []
                ox, oy = s['x'], s['y']
                d = DIRS[(270 + s['r']) % 360] if s['lib_id'] == 'power:GND' else DIRS[(90 + s['r']) % 360]
                if s['r'] in (90, 270):
                    x0 = ox + (0.3 if d[0] > 0 else -2.4); out.append(('body', s['ref'], x0, oy - 1.27, x0 + 2.1, oy + 1.27))
                elif s['lib_id'] == 'power:GND':
                    out.append(('body', s['ref'], ox - 1.27, oy + 0.3, ox + 1.27, oy + 2.4))
                elif s['lib_id'] == 'power:PWR_FLAG':
                    out.append(('body', s['ref'], ox - 1.27, oy - 2.6, ox + 1.27, oy - 0.3))
                else:
                    out.append(('body', s['ref'], ox - 0.9, oy - 2.4, ox + 0.9, oy - 0.3))
            if pins:
                inner = []
                for p in pins:
                    dx, dy = DIRS[p['A']]
                    inner.append((p['X'] + dx * p['len'], p['Y'] + dy * p['len']))
                xs = [a for a, b in inner]; ys = [b for a, b in inner]
                x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
                if x1 - x0 < 2.0:
                    cx = (x0 + x1) / 2; x0, x1 = cx - 1.0, cx + 1.0
                if y1 - y0 < 2.0:
                    cy = (y0 + y1) / 2; y0, y1 = cy - 1.0, cy + 1.0
                out.append(('body', s['ref'], x0 + 0.2, y0 + 0.2, x1 - 0.2, y1 - 0.2))
            for fld, at, txt, hide in (('ref', s['ref_at'], s['ref'], s['hide_ref']),
                                       ('val', s['val_at'], s['value'], s['hide_val'])):
                if hide or at is None:
                    continue
                out.append(('text', f"{s['ref']}.{fld}") + _tbox(s['x'] + at[0], s['y'] + at[1], txt, at[2], 0))
        for l in self.labels:
            out.append(('text', 'label ' + l['name']) + _lbox(l, 0.0))
        for l in self.hlabels:
            out.append(('text', 'hlabel ' + l['name']) + _lbox(l, 2.0))
        for t in self.texts:
            lines = t['s'].split('\n')
            w = max(len(x) for x in lines) * CHAR_W * t['size'] / 1.27
            h = len(lines) * t['size'] * 1.6
            out.append(('text', 'note', t['x'], t['y'], t['x'] + w, t['y'] + h))
        for sh in self.sheets:
            out.append(('body', 'sheet ' + sh['name'], sh['x'], sh['y'], sh['x'] + sh['w'], sh['y'] + sh['h']))
        return out

    def check(self):
        """Return a list of human-readable problems."""
        probs = []
        bx = self.boxes()
        for i in range(len(bx)):
            for j in range(i + 1, len(bx)):
                a, b = bx[i], bx[j]
                if a[0] == 'body' and b[0] == 'body':
                    if a[1].startswith('sheet') and b[1].startswith('sheet') and _ov(
                            (a[2] - 2, a[3] - 3, a[4] + 2, a[5] + 3), (b[2] - 2, b[3] - 3, b[4] + 2, b[5] + 3)):
                        probs.append(f'sheet boxes too close: {a[1]} / {b[1]}')
                elif _ov(_grow(a), _grow(b)):
                    if a[1].split('.')[0] == b[1].split('.')[0] and 'body' in (a[0], b[0]):
                        continue
                    probs.append(f'overlap: {a[1]} / {b[1]}')
        # text crossing wires (labels sit on their own wire end, so shrink them a bit)
        for k, owner, x0, y0, x1, y1 in bx:
            if k != 'text':
                continue
            for p, q in self.wires:
                if _seg_hits_box(p, q, (x0 + 0.5, y0 + 0.3, x1 - 0.5, y1 - 0.3)):
                    probs.append(f'wire crosses text: {owner} at {p}-{q}')
                    break
        # redundant wires: collinear overlapping segments
        for i in range(len(self.wires)):
            for j in range(i + 1, len(self.wires)):
                if _collinear_overlap(self.wires[i], self.wires[j]):
                    probs.append(f'redundant wire: {self.wires[i]} / {self.wires[j]}')
        # dangling wire ends
        pinpts = set(self._pin_points())
        ends = {}
        for p, q in self.wires:
            for e in (p, q):
                ends[e] = ends.get(e, 0) + 1
        anchors = pinpts | {(l['x'], l['y']) for l in self.labels + self.hlabels} | set(self.ncs)
        for sh in self.sheets:
            for pn in sh['pins']:
                anchors.add((pn['x'], pn['y']))
        for e, n in ends.items():
            if n == 1 and e not in anchors and not any(_on_interior(e, p, q) for p, q in self.wires):
                probs.append(f'dangling wire end at {e}')
        return probs

    # ------------------------------------------------------------------ writer
    def to_text(self, root_uuid, sheet_uuid, pages=None):
        o = []
        A = o.append
        A('(kicad_sch\n\t(version 20260101)\n\t(generator "eeschema")\n\t(generator_version "10.0")')
        A(f'\t(uuid "{sheet_uuid}")\n\t(paper "{self.paper}")')
        A(f'\t(title_block\n\t\t(title "{esc(self.title)}")\n\t\t(date "2026-12-17")\n\t\t(rev "A")'
          f'\n\t\t(company "ofdm_vlc - Nick Carrano")\n\t\t(comment 1 "{esc(self.comment)}")\n\t)')
        used = []
        for s in self.syms:
            if s['lib_id'] not in used:
                used.append(s['lib_id'])
        A('\t(lib_symbols')
        for lid in used:
            A('\t\t' + LIB[lid].replace('\n', '\n\t\t'))
        A('\t)')
        for (x, y) in self.junctions():
            A(f'\t(junction (at {x} {y}) (diameter 0) (color 0 0 0 0) (uuid "{uid(sheet_uuid, "j", x, y)}"))')
        for (x, y) in self.ncs:
            A(f'\t(no_connect (at {x} {y}) (uuid "{uid(sheet_uuid, "nc", x, y)}"))')
        for (p, q) in self.wires:
            A(f'\t(wire (pts (xy {p[0]} {p[1]}) (xy {q[0]} {q[1]})) (stroke (width 0) (type default))'
              f' (uuid "{uid(sheet_uuid, "w", p, q)}"))')
        for l in self.labels:
            j = {0: 'left bottom', 90: 'left bottom', 180: 'right bottom', 270: 'right bottom'}[l['a']]
            A(f'\t(label "{esc(l["name"])}" (at {l["x"]} {l["y"]} {l["a"]}) (effects (font (size 1.27 1.27))'
              f' (justify {j})) (uuid "{uid(sheet_uuid, "l", l["name"], l["x"], l["y"])}"))')
        for l in self.hlabels:
            j = {0: 'left', 90: 'left', 180: 'right', 270: 'right'}[l['a']]
            A(f'\t(hierarchical_label "{esc(l["name"])}" (shape {l["shape"]}) (at {l["x"]} {l["y"]} {l["a"]})'
              f' (effects (font (size 1.27 1.27)) (justify {j})) (uuid "{uid(sheet_uuid, "h", l["name"], l["x"], l["y"])}"))')
        for t in self.texts:
            bold = ' (bold yes)' if t['bold'] else ''
            A(f'\t(text "{esc(t["s"])}" (exclude_from_sim no) (at {t["x"]} {t["y"]} 0)'
              f' (effects (font (size {t["size"]} {t["size"]}){bold}) (justify left top))'
              f' (uuid "{uid(sheet_uuid, "t", t["x"], t["y"])}"))')
        for sh in self.sheets:
            A(self._sheet_text(sh, sheet_uuid, pages))
        for s in self.syms:
            A(self._sym_text(s, root_uuid, sheet_uuid))
        if self.path == 'root':
            A('\t(sheet_instances\n\t\t(path "/" (page "1"))\n\t)')
        A('\t(embedded_fonts no)\n)')
        return '\n'.join(o) + '\n'

    def _field(self, name, val, x, y, just='left', hide=False, sym_r=0):
        h = ' (hide yes)' if hide else ''
        # KiCad applies the symbol rotation to field text; store the inverse so text reads horizontally.
        fa = 90 if sym_r in (90, 270) else 0
        if sym_r in (90, 180) and just in ('left', 'right'):  # displayed angle 180 mirrors justification
            just = 'right' if just == 'left' else 'left'
        jj = '' if just == 'center' else f' (justify {just})'
        return (f'\t\t(property "{name}" "{esc(val)}" (at {g(x)} {g(y)} {fa}){h} (show_name no) (do_not_autoplace no)'
                f' (effects (font (size 1.27 1.27)){jj}))')

    def _sym_text(self, s, root_uuid, sheet_uuid):
        su = uid(sheet_uuid, 'sym', s['ref'], s['unit'])
        mir = ''
        o = [f'\t(symbol (lib_id "{s["lib_id"]}") (at {s["x"]} {s["y"]} {s["r"]}){mir} (unit {s["unit"]})',
             f'\t\t(body_style 1) (exclude_from_sim no) (in_bom {"yes" if s["in_bom"] else "no"}) (on_board yes)'
             f' (in_pos_files {"yes" if s["in_bom"] else "no"}) (dnp {"yes" if s["dnp"] else "no"})',
             f'\t\t(uuid "{su}")']
        ra = s['ref_at'] or (0, -3.81, 'center')
        va = s['val_at'] or (0, 3.81, 'center')
        o.append(self._field('Reference', s['ref'], s['x'] + ra[0], s['y'] + ra[1], ra[2], s['hide_ref'], s['r']))
        o.append(self._field('Value', s['value'], s['x'] + va[0], s['y'] + va[1], va[2], s['hide_val'], s['r']))
        o.append(self._field('Footprint', s['fp'], s['x'], s['y'], 'center', True))
        o.append(self._field('Datasheet', '', s['x'], s['y'], 'center', True))
        if s['lcsc'] is not None:
            o.append(self._field('LCSC', s['lcsc'], s['x'], s['y'], 'center', True))
        for num in self.pins_of(s):
            o.append(f'\t\t(pin "{num}" (uuid "{uid(su, "p", num)}"))')
        path = f'/{root_uuid}' + ('' if self.path == 'root' else f'/{sheet_uuid}')
        o.append(f'\t\t(instances (project "{PROJECT}" (path "{path}" (reference "{s["ref"]}") (unit {s["unit"]}))))')
        o.append('\t)')
        return '\n'.join(o)

    # ------------------------------------------------------------------ root-only sheet symbols
    def sheet_symbol(self, name, file, x, y, w, h, child_uuid):
        sh = dict(name=name, file=file, x=g(x), y=g(y), w=w, h=h, pins=[], uuid=child_uuid)
        self.sheets.append(sh)
        return sh

    def sheet_pin(self, sh, name, side, y_or_x, shape='bidirectional'):
        if side == 'left':
            p = dict(name=name, x=sh['x'], y=g(y_or_x), a=180, shape=shape)
        elif side == 'right':
            p = dict(name=name, x=g(sh['x'] + sh['w']), y=g(y_or_x), a=0, shape=shape)
        sh['pins'].append(p)
        return (p['x'], p['y'])

    def _sheet_text(self, sh, sheet_uuid, pages):
        o = [f'\t(sheet (at {sh["x"]} {sh["y"]}) (size {sh["w"]} {sh["h"]}) (exclude_from_sim no) (in_bom yes)'
             f' (on_board yes) (dnp no) (fields_autoplaced yes)',
             '\t\t(stroke (width 0.1524) (type solid)) (fill (color 0 0 0 0.0000))',
             f'\t\t(uuid "{sh["uuid"]}")',
             f'\t\t(property "Sheetname" "{sh["name"]}" (at {sh["x"]} {g(sh["y"] - 0.7)} 0)'
             f' (effects (font (size 1.27 1.27) (bold yes)) (justify left bottom)))',
             f'\t\t(property "Sheetfile" "{sh["file"]}" (at {sh["x"]} {g(sh["y"] + sh["h"] + 0.6)} 0)'
             f' (effects (font (size 1.27 1.27)) (justify left top)))']
        for p in sh['pins']:
            j = 'left' if p['a'] == 180 else 'right'
            o.append(f'\t\t(pin "{p["name"]}" {p["shape"]} (at {p["x"]} {p["y"]} {p["a"]})'
                     f' (uuid "{uid(sh["uuid"], "pin", p["name"])}") (effects (font (size 1.27 1.27)) (justify {j})))')
        o.append(f'\t\t(instances (project "{PROJECT}" (path "/{sheet_uuid}" (page "{pages[sh["name"]]}"))))')
        o.append('\t)')
        return '\n'.join(o)


# ---------------------------------------------------------------------- geometry helpers
def _on_interior(c, p, q):
    if p[0] == q[0] == c[0]:
        return min(p[1], q[1]) < c[1] < max(p[1], q[1])
    if p[1] == q[1] == c[1]:
        return min(p[0], q[0]) < c[0] < max(p[0], q[0])
    return False


def _collinear_overlap(a, b):
    (p, q), (r, s) = a, b
    if p[0] == q[0] == r[0] == s[0]:
        lo1, hi1 = sorted((p[1], q[1])); lo2, hi2 = sorted((r[1], s[1]))
        return min(hi1, hi2) - max(lo1, lo2) > 1e-6
    if p[1] == q[1] == r[1] == s[1]:
        lo1, hi1 = sorted((p[0], q[0])); lo2, hi2 = sorted((r[0], s[0]))
        return min(hi1, hi2) - max(lo1, lo2) > 1e-6
    return False


def _grow(bx, m=0.3):
    """Text boxes get a little clearance so 'touching' also counts as overlap."""
    if bx[0] != 'text':
        return bx[2:]
    return (bx[2] - m, bx[3] - m / 2, bx[4] + m, bx[5] + m / 2)


def _ov(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _seg_hits_box(p, q, b):
    x0, y0, x1, y1 = b
    if x1 <= x0 or y1 <= y0:
        return False
    if p[0] == q[0]:
        return x0 < p[0] < x1 and max(min(p[1], q[1]), y0) < min(max(p[1], q[1]), y1)
    return y0 < p[1] < y1 and max(min(p[0], q[0]), x0) < min(max(p[0], q[0]), x1)


def _tbox(x, y, txt, just, a):
    w = len(txt) * CHAR_W
    h = TEXT_H
    if just == 'left':
        return (x, y - h / 2, x + w, y + h / 2)
    if just == 'right':
        return (x - w, y - h / 2, x, y + h / 2)
    return (x - w / 2, y - h / 2, x + w / 2, y + h / 2)


def _lbox(l, flag):
    w = len(l['name']) * CHAR_W + flag + 0.6
    h = TEXT_H + 0.8
    x, y, a = l['x'], l['y'], l['a']
    # local labels: text sits just above (or left of) the wire; hierarchical labels are centred on it
    if a == 0:
        return (x, y - TEXT_H - 0.45, x + w, y - 0.1) if flag == 0 else (x, y - h / 2, x + w, y + h / 2)
    if a == 180:
        return (x - w, y - TEXT_H - 0.45, x, y - 0.1) if flag == 0 else (x - w, y - h / 2, x, y + h / 2)
    if a == 90:
        return (x - TEXT_H - 0.3, y - w, x - 0.2, y) if flag == 0 else (x - h / 2, y - w, x + h / 2, y)
    return (x - TEXT_H - 0.3, y, x - 0.2, y + w) if flag == 0 else (x - h / 2, y, x + h / 2, y + w)
