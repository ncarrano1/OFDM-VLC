"""Render a dump.py JSON to PNG (system python + matplotlib).
render.py in.json out.png [--layers F.Cu,B.Cu] [--rats] [--zoom x0,y0,x1,y1] [--nets]"""
import sys, json, argparse, math
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon, Circle

W, H = 60.0, 50.0
PWR = {'GND': '#2e7d32', '+3V3': '#c62828', '+3.3VA': '#ef6c00', 'VBUS': '#6a1b9a', '/Power/VBUS_A': '#8e24aa',
       '/TX_Chain/VLED': '#ad1457'}
LAYCOL = {'F.Cu': '#d32f2f', 'B.Cu': '#1565c0', 'In1.Cu': '#2e7d32', 'In2.Cu': '#f9a825'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('src'); ap.add_argument('dst')
    ap.add_argument('--rats', action='store_true')
    ap.add_argument('--zoom', default='')
    ap.add_argument('--zones', default='')
    ap.add_argument('--dpi', type=int, default=110)
    a = ap.parse_args()
    d = json.load(open(a.src))
    x0, y0, x1, y1 = (-1, -1, W + 1, H + 1) if not a.zoom else map(float, a.zoom.split(','))
    sc = 0.42 if not a.zoom else 25.0 / max(x1 - x0, y1 - y0)
    fig, ax = plt.subplots(figsize=((x1 - x0) * sc, (y1 - y0) * sc))
    ax.set_xlim(x0, x1); ax.set_ylim(y1, y0); ax.set_aspect('equal'); ax.axis('off')
    ax.add_patch(plt.Rectangle((0, 0), W, H, fill=True, fc='#0b3d2e', ec='#cccc00', lw=1.2, zorder=0))
    zl = a.zones.split(',') if a.zones else []
    for z in d['zones']:
        if z['layer'] in zl:
            for p in z['fill']:
                ax.add_patch(Polygon(p, closed=True, fc=PWR.get(z['net'], '#888'), alpha=0.35, ec='none', zorder=1))
    for f in d['fps']:
        for c in f['court']:
            ax.add_patch(Polygon(c, closed=True, fill=False, ec='#e0e0e0', lw=0.4, ls='--', zorder=2))
        for p in f['pads']:
            col = '#999999' if p['npth'] else PWR.get(p['net'], '#c9a227')
            for pp in p['poly']:
                ax.add_patch(Polygon(pp, closed=True, fc=col, ec='none', zorder=3))
        x, y = f['pos']
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            continue
        fs = 4.5 if not a.zoom else 7
        ax.text(x, y, f['ref'], color='white', fontsize=fs, ha='center', va='center', zorder=9,
                fontweight='bold')
    for t in d['tracks']:
        ax.plot([t['a'][0], t['b'][0]], [t['a'][1], t['b'][1]], color=LAYCOL.get(t['layer'], 'w'),
                lw=t['w'] * 72 * sc, solid_capstyle='round', alpha=0.85,
                zorder=4 if t['layer'] == 'F.Cu' else 3.5)
    for v in d['vias']:
        ax.add_patch(Circle(v['pos'], v['d'] / 2, fc='#bdbdbd', ec='k', lw=0.2, zorder=6))
    if a.rats:
        nets = {}
        for f in d['fps']:
            for p in f['pads']:
                if p['net'] and not p['net'].startswith('unconnected') and p['net'] not in ('GND', '+3V3'):
                    nets.setdefault(p['net'], []).append(p['pos'])
        for n, pts in nets.items():
            # minimum spanning tree (Prim) for a readable ratsnest
            if len(pts) < 2:
                continue
            inn = [pts[0]]; rest = pts[1:]
            while rest:
                best = None
                for i, q in enumerate(rest):
                    for p in inn:
                        dd = math.dist(p, q)
                        if best is None or dd < best[0]:
                            best = (dd, i, p)
                dd, i, p = best
                q = rest.pop(i); inn.append(q)
                ax.plot([p[0], q[0]], [p[1], q[1]], color='#40c4ff', lw=0.35, alpha=0.7, zorder=8)
    fig.savefig(a.dst, dpi=a.dpi, bbox_inches='tight', facecolor='#202020')


if __name__ == '__main__':
    main()
