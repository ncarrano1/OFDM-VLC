"""Small two-layer grid maze router for the connections the autorouter leaves open (system python + numpy/scipy).
  maze.py <dump.json> <drc.rpt> <out.json> [--width NET=W ...]
Reads the board geometry (dump.py) and the open connections from a KiCad DRC report, routes each with A*
on a 0.05 mm grid (8-connected, so every segment is 0/45/90 degrees, F.Cu <-> B.Cu through vias) and writes the
new tracks/vias as JSON for apply.py.  Obstacles are other nets' copper grown by clearance + half the track width."""
import sys, json, re, math, heapq, argparse
import numpy as np
from scipy import ndimage
from matplotlib.path import Path

R = 0.05                       # grid step, mm
W_, H_ = 60.0, 50.0
NX, NY = int(W_ / R) + 1, int(H_ / R) + 1
OX, OY = 100.0, 100.0
LAYERS = ('F.Cu', 'B.Cu')
VIA_D, VIA_DRILL = 0.5, 0.3
CLR = 0.2
KEEPOUT = {'F.Cu': [(24.7, 15.7, 37.3, 28.3), (26.85, 45.05, 36.65, 50.0)]}   # U1 core, J1 shell (top layer only)
HOLES = [(3.5, 3.5), (56.5, 3.5), (3.5, 46.5), (56.5, 46.5)]
TIA_OK = ('/RX_Chain/TIA_IN', 'GND', '/RX_Chain/TIA_OUT', 'Net-(C62-Pad2)')
ESCAPE = {'U1': 0.7, 'U2': 0.6, 'U3': 0.7, 'U4': 0.7}          # mm of reserved escape in front of each pin


def g(x, y):
    return int(round(x / R)), int(round(y / R))


class Copper:
    """Per-layer label image: which net occupies each grid cell (-1 = free)."""
    def __init__(self, d, nets):
        self.nets = nets
        self.img = {L: np.full((NY, NX), -1, np.int32) for L in LAYERS}      # hard copper
        self.soft = {L: np.full((NY, NX), -1, np.int32) for L in LAYERS}     # unlocked (rippable) copper
        self.holes = [(tuple(v['pos']), 0.3) for v in d['vias']]
        for f in d['fps']:
            for p in f['pads']:
                if p.get('drill', 0) > 0:
                    self.holes.append((tuple(p['pos']), p['drill']))
                if p['npth']:
                    if p.get('drill', 0) > 0 and p['drill'] < 2.0:
                        for L in LAYERS:
                            self.disk(L, p['pos'], p['drill'] / 2 + 0.05, -3)
                    continue
                layers = LAYERS if p['pth'] else ('F.Cu',)
                for poly in p['poly']:
                    for L in layers:
                        self.poly(L, poly, self.nid(p['net']))
        # escape zones: a strip in front of each fine-pitch IC pin that only that pin's net may use
        for f in d['fps']:
            if f['ref'] not in ESCAPE:
                continue
            fx, fy = f['pos']
            for p in f['pads']:
                if not p['poly'] or not p['poly'][0] or p['num'] in ('33',) or not p['net'] or p['net'].startswith('unconnected'):
                    continue
                xs = [q[0] for q in p['poly'][0]]; ys = [q[1] for q in p['poly'][0]]
                x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
                dx, dy = p['pos'][0] - fx, p['pos'][1] - fy
                e = ESCAPE[f['ref']]
                if abs(dx) > abs(dy):
                    x0, x1 = (x1, x1 + e) if dx > 0 else (x0 - e, x0)
                else:
                    y0, y1 = (y1, y1 + e) if dy > 0 else (y0 - e, y0)
                nid = self.nid(p['net']) if p['net'] else -2
                self.poly('F.Cu', [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], nid if nid >= 0 else -3)
        for t in d['tracks']:
            if t['layer'] in LAYERS:
                self.seg(t['layer'], t['a'], t['b'], t['w'], self.nid(t['net']), soft=self.rippable(t))
        for v in d['vias']:
            for L in LAYERS:
                self.disk(L, v['pos'], v['d'] / 2, self.nid(v['net']), soft=self.rippable(v))

    PROTECT = ('GND', '+3V3', '/USB_PHY/USB_DP', '/USB_PHY/USB_DM')

    def rippable(self, t):
        return not t.get('locked', True) and t['net'] not in self.PROTECT and not t['net'].startswith('/MCU/ULPI_')

    def owner(self, L):
        o = self.soft[L].copy()
        h = self.img[L] != -1
        o[h] = self.img[L][h]
        return o

    def nid(self, n):
        if n not in self.nets:
            self.nets[n] = len(self.nets)
        return self.nets[n]

    def poly(self, L, poly, nid):
        xs = [p[0] for p in poly]; ys = [p[1] for p in poly]
        i0, j0 = g(min(xs), min(ys)); i1, j1 = g(max(xs), max(ys))
        i0, j0 = max(i0 - 1, 0), max(j0 - 1, 0); i1, j1 = min(i1 + 1, NX - 1), min(j1 + 1, NY - 1)
        if i1 < i0 or j1 < j0:
            return
        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1))
        pts = np.c_[ii.ravel() * R, jj.ravel() * R]
        m = Path(poly).contains_points(pts, radius=R * 0.5).reshape(ii.shape)
        sub = self.img[L][j0:j1 + 1, i0:i1 + 1]
        sub[m] = nid

    def seg(self, L, a, b, w, nid, soft=False):
        r = w / 2
        i0, j0 = g(min(a[0], b[0]) - r, min(a[1], b[1]) - r); i1, j1 = g(max(a[0], b[0]) + r, max(a[1], b[1]) + r)
        i0, j0 = max(i0, 0), max(j0, 0); i1, j1 = min(i1, NX - 1), min(j1, NY - 1)
        if i1 < i0 or j1 < j0:
            return
        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1))
        px, py = ii * R, jj * R
        ax, ay = a; bx, by = b
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = np.clip(((px - ax) * dx + (py - ay) * dy) / l2, 0, 1) if l2 > 0 else 0
        dist = np.hypot(px - (ax + t * dx), py - (ay + t * dy))
        sub = (self.soft if soft else self.img)[L][j0:j1 + 1, i0:i1 + 1]
        sub[dist <= r] = nid

    def disk(self, L, c, r, nid, soft=False):
        self.seg(L, c, c, 2 * r, nid, soft)


import fnmatch, sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from setup_project import CLASSES as _CL, PATTERNS as _PT
_CLR = {c['name']: c['clearance'] for c in _CL}


def net_clr(name):
    for cls, pat in _PT:
        if fnmatch.fnmatchcase(name, pat):
            return _CLR[cls]
    return _CLR['Default']


def blocked(cu, nid, w, core_ok=False, hard_only=False):
    """Cells where a track centre of width w for net nid would violate clearance (per layer), plus via-forbidden cells.
    hard_only: ignore unlocked autorouted copper (rip-up search)."""
    out = {}
    for L in LAYERS:
        img = cu.img[L] if hard_only else cu.owner(L)
        other = ((img >= 0) | (img == -3)) & (img != nid)
        inv = {v: k for k, v in cu.nets.items()}
        own = net_clr(inv.get(nid, ''))
        wide = np.zeros_like(other)                       # other copper whose class needs 0.2 mm
        for k, v in cu.nets.items():
            if v >= 0 and v != nid and net_clr(k) > 0.15:
                wide |= (img == v)
        wide |= (img == -3)
        d_all = ndimage.distance_transform_edt(~other) * R
        d_wide = ndimage.distance_transform_edt(~wide) * R
        b = (d_all < own + w / 2 + 0.035) | (d_wide < 0.2 + w / 2 + 0.035)
        tia = cu.nets.get('/RX_Chain/TIA_IN')
        if tia is not None and inv.get(nid, '') not in TIA_OK:
            d_tia = ndimage.distance_transform_edt(~(img == tia)) * R
            b |= d_tia < 0.5 + w / 2 + 0.035
        dist = d_all
        e = int((0.3 + w / 2) / R) + 1                      # copper to board edge
        b[:e, :] = b[-e:, :] = True; b[:, :e] = b[:, -e:] = True
        for k, (x0, y0, x1, y1) in enumerate(KEEPOUT.get(L, [])):
            if core_ok and k == 0:
                continue
            m_ = w / 2 + 0.05
            x0, y0, x1, y1 = x0 - m_, y0 - m_, x1 + m_, y1 + m_
            i0, j0 = g(x0, y0); i1, j1 = g(x1, y1)
            b[j0:j1 + 1, i0:i1 + 1] = True
        out[L] = (b, dist)
    vb = (out["F.Cu"][1] < CLR + VIA_D / 2 + 0.05) | (out["B.Cu"][1] < CLR + VIA_D / 2 + 0.05)
    ii, jj = np.meshgrid(np.arange(NX) * R, np.arange(NY) * R)
    for (hx, hy), dr in cu.holes:                            # hole-to-hole spacing, any net
        i0, j0 = g(hx - 1.2, hy - 1.2); i1, j1 = g(hx + 1.2, hy + 1.2)
        i0, j0 = max(i0, 0), max(j0, 0)
        sub = np.hypot(ii[j0:j1 + 1, i0:i1 + 1] - hx, jj[j0:j1 + 1, i0:i1 + 1] - hy) < dr / 2 + VIA_DRILL / 2 + 0.3
        vb[j0:j1 + 1, i0:i1 + 1] |= sub
    for hx, hy in HOLES:
        vb |= np.hypot(ii - hx, jj - hy) < 3.0
    e = int((0.35 + VIA_D / 2) / R) + 1
    vb[:e, :] = vb[-e:, :] = True; vb[:, :e] = vb[:, -e:] = True
    return {L: out[L][0] for L in LAYERS}, vb


def astar(blk, vb, starts, goals, via_cost=1.5, slow=None, soft=None, soft_cost=12.0):
    """starts/goals: lists of (layer_index, i, j).  Returns list of (layer, i, j)."""
    goalset = set(goals)
    gi = np.array([[gg[1], gg[2]] for gg in goals])
    def h(i, j):
        return float(np.min(np.hypot(gi[:, 0] - i, gi[:, 1] - j))) * R
    openq = []
    best = {}
    prev = {}
    for s in starts:
        best[s] = 0.0
        heapq.heappush(openq, (h(s[1], s[2]), 0.0, s, None))
    moves = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
             (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142)]
    blkL = [blk[LAYERS[0]], blk[LAYERS[1]]]
    n = 0
    while openq:
        f, gcost, cur, d0 = heapq.heappop(openq)
        if gcost > best.get(cur, 1e18) + 1e-9:
            continue
        if cur in goalset:
            path = [cur]
            while path[-1] in prev:
                path.append(prev[path[-1]])
            return path[::-1]
        n += 1
        if n > 3_000_000:
            return None
        l, i, j = cur
        for di, dj, c in moves:
            ni, nj = i + di, j + dj
            if not (0 <= ni < NX and 0 <= nj < NY):
                continue
            nxt = (l, ni, nj)
            if blkL[l][nj, ni] and nxt not in goalset:
                continue
            turn = 0.0 if d0 is None or d0 == (di, dj) else 0.25
            k = 4.0 if (slow is not None and l == 0 and slow[nj, ni]) else 1.0
            if soft is not None and soft[l][nj, ni]:
                k += soft_cost
            ng = gcost + c * R * k + turn * R
            if ng < best.get(nxt, 1e18) - 1e-9:
                best[nxt] = ng; prev[nxt] = cur
                heapq.heappush(openq, (ng + h(ni, nj), ng, nxt, (di, dj)))
        if not vb[j, i]:
            nxt = (1 - l, i, j)
            ng = gcost + via_cost
            if (not blkL[1 - l][j, i] or nxt in goalset) and ng < best.get(nxt, 1e18) - 1e-9:
                best[nxt] = ng; prev[nxt] = cur
                heapq.heappush(openq, (ng + h(i, j), ng, nxt, None))
    return None


def simplify(path):
    """Grid path -> list of (layer, [points]) runs, collinear steps merged; via positions between runs."""
    runs = []
    cur_l = path[0][0]; pts = [path[0]]
    for p in path[1:]:
        if p[0] != cur_l:
            runs.append((cur_l, pts)); cur_l = p[0]; pts = [p]
        else:
            pts.append(p)
    runs.append((cur_l, pts))
    out = []
    for l, pts in runs:
        keep = [pts[0]]
        for k in range(1, len(pts) - 1):
            a, b, c = keep[-1], pts[k], pts[k + 1]
            d1 = (np.sign(b[1] - a[1]), np.sign(b[2] - a[2])); d2 = (np.sign(c[1] - b[1]), np.sign(c[2] - b[2]))
            if d1 != d2:
                keep.append(b)
        keep.append(pts[-1])
        out.append((LAYERS[l], [(p[1] * R, p[2] * R) for p in keep]))
    return out


def parse_drc(path):
    s = open(path).read()
    items = []
    for blk in s.split('\n[')[1:]:
        if not blk.startswith('unconnected_items'):
            continue
        locs = re.findall(r'@\(([\d.]+) mm, ([\d.]+) mm\): (.*)', blk)
        ends = []
        for x, y, desc in locs:
            net = re.search(r'\[(.*?)\]', desc).group(1)
            lay = 'both' if ' - B.Cu' in desc or 'Zone' in desc else ('B.Cu' if 'on B.Cu' in desc else 'F.Cu')
            if desc.startswith('Pad') and ' of J1' not in desc:
                lay = 'F.Cu'
            ends.append((float(x), float(y), lay, desc))
        if len(ends) == 2:
            items.append((net, ends))
    return items


def cells(cu, nid, x, y, lay):
    """Grid cells of same-net copper connected to the point (x, y) on the given layer(s)."""
    out = []
    ls = (0, 1) if lay == 'both' else (LAYERS.index(lay),)
    i, j = g(x, y)
    for l in ls:
        img = cu.img[LAYERS[l]] == nid
        lab, _ = ndimage.label(img)
        k = lab[j, i]
        if k == 0:
            out.append((l, i, j)); continue
        jj, ii = np.nonzero(lab == k)
        out += [(l, a, b) for a, b in zip(ii, jj)]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dump'); ap.add_argument('drc'); ap.add_argument('out')
    ap.add_argument('--width', nargs='*', default=[])
    ap.add_argument('--only', nargs='*', default=[])
    ap.add_argument('--pairs', default='')
    ap.add_argument('--via-cost', type=float, default=3.0)
    ap.add_argument('--core', nargs='*', default=[], help='nets allowed a top-layer hop inside the U1 core')
    ap.add_argument('--ripup', action='store_true')
    ap.add_argument('--lock', action='store_true', help='mark the new copper as locked (pre-routes)')
    a = ap.parse_args()
    widths = dict(w.split('=') for w in a.width)
    d = json.load(open(a.dump))
    nets = {'': -2}
    cu = Copper(d, nets)
    res = {'tracks': [], 'vias': [], 'failed': []}
    if a.pairs:
        pads = {f"{f['ref']}.{p['num']}": (p['pos'], p['net']) for f in d['fps'] for p in f['pads']}
        def ep(spec):
            if spec.startswith('via:'):
                x, y = map(float, spec[4:].split(','))
                return (x + OX, y + OY, 'both', 'Via')
            (x, y), n = pads[spec]
            return (x + OX, y + OY, 'F.Cu', 'Pad')
        work = [(q['net'], [ep(q['a']), ep(q['b'])], q.get('w'), q.get('core', False)) for q in json.load(open(a.pairs))]
    else:
        work = [(n, e, None, n in a.core) for n, e in parse_drc(a.drc)]
    for net, ends, wq, core_ok in work:
        if net in ('GND', '+3V3') and any('Zone' in e[3] for e in ends):
            continue
        if a.only and net not in a.only:
            continue
        w = float(wq or widths.get(net, 0.25))
        nid = cu.nid(net)
        blk, vb = blocked(cu, nid, w, core_ok)
        S = cells(cu, nid, ends[0][0] - OX, ends[0][1] - OY, ends[0][2])
        G = cells(cu, nid, ends[1][0] - OX, ends[1][1] - OY, ends[1][2])
        if set(S) & set(G):
            print('already connected', net); continue
        # interior cells of the start/goal copper are free to walk on
        for (l, i, j) in S + G:
            blk[LAYERS[l]][j, i] = False
        slow = None
        if core_ok:
            slow = np.zeros((NY, NX), bool)
            x0, y0, x1, y1 = KEEPOUT['F.Cu'][0]
            i0, j0 = g(x0, y0); i1, j1 = g(x1, y1)
            slow[j0:j1 + 1, i0:i1 + 1] = True
        p = astar(blk, vb, S, G, via_cost=a.via_cost, slow=slow)
        if p is None and a.ripup:
            hb, hvb = blocked(cu, nid, w, core_ok, hard_only=True)
            for (l, i, j) in S + G:
                hb[LAYERS[l]][j, i] = False
            softmask = [blk[LAYERS[0]] & ~hb[LAYERS[0]], blk[LAYERS[1]] & ~hb[LAYERS[1]]]
            p = astar(hb, hvb, S, G, via_cost=a.via_cost, slow=slow, soft=softmask)
            if p is not None:
                # nets whose unlocked copper is within clearance of the new path: rip them
                rip = set()
                inv = {v: k for k, v in cu.nets.items()}
                rr = int((CLR + w / 2 + 0.05) / R) + 1
                for (l, i, j) in p:
                    blkS = cu.soft[LAYERS[l]][max(j - rr, 0):j + rr + 1, max(i - rr, 0):i + rr + 1]
                    rip |= set(int(x) for x in np.unique(blkS) if x >= 0 and x != nid)
                    if (l, i, j) in set():
                        pass
                for x in rip:
                    for L2 in LAYERS:
                        cu.soft[L2][cu.soft[L2] == x] = -1
                names = sorted(inv[x] for x in rip)
                res.setdefault('rip', []).extend(names)
                print('  rip-up for', net, '->', names)
        if p is None:
            res['failed'].append(net); print('FAILED', net); continue
        runs = simplify(p)
        for k, (L, pts) in enumerate(runs):
            for q0, q1 in zip(pts, pts[1:]):
                res['tracks'].append({'a': q0, 'b': q1, 'w': w, 'layer': L, 'net': net})
                cu.seg(L, q0, q1, w, nid)
            if k < len(runs) - 1:
                res['vias'].append({'pos': pts[-1], 'net': net})
                cu.holes.append((tuple(pts[-1]), VIA_DRILL))
                for L2 in LAYERS:
                    cu.disk(L2, pts[-1], VIA_D / 2, nid)
        L = sum(math.dist(t['a'], t['b']) for t in res['tracks'] if t['net'] == net)
        print(f'routed {net}: {len(runs)} run(s), {len(runs) - 1} via(s)')
    res['lock'] = a.lock
    json.dump(res, open(a.out, 'w'))


if __name__ == '__main__':
    main()
