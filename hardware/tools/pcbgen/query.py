"""List copper (pads, tracks, vias) inside a box: query.py dump.json x0 y0 x1 y1 [layer]"""
import sys, json
d = json.load(open(sys.argv[1])); x0, y0, x1, y1 = map(float, sys.argv[2:6]); lay = sys.argv[6] if len(sys.argv) > 6 else None
inb = lambda p: x0 <= p[0] <= x1 and y0 <= p[1] <= y1
for f in d['fps']:
    for p in f['pads']:
        if inb(p['pos']) and p['poly'] and p['poly'][0]:
            xs = [q[0] for q in p['poly'][0]]; ys = [q[1] for q in p['poly'][0]]
            print(f"PAD {f['ref']}.{p['num']:3} {p['net'][:22]:22} x {min(xs):.2f}-{max(xs):.2f}  y {min(ys):.2f}-{max(ys):.2f}")
for t in d['tracks']:
    if (inb(t['a']) or inb(t['b'])) and (lay is None or t['layer'] == lay):
        print(f"TRK {t['layer']} {t['net'][:22]:22} w{t['w']:.2f} ({t['a'][0]:.2f},{t['a'][1]:.2f})-({t['b'][0]:.2f},{t['b'][1]:.2f}) {'L' if t.get('locked') else ''}")
for v in d['vias']:
    if inb(v['pos']):
        print(f"VIA {v['net'][:22]:22} ({v['pos'][0]:.2f},{v['pos'][1]:.2f}) d{v['d']}")
