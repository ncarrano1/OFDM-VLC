"""Add the tracks/vias from maze.py to the board (KiCad python).  apply.py <board> <maze.json>"""
import os, sys, json
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from geom import Board, F_Cu, B_Cu


def rip(board, nets):
    """Remove the unlocked segments/vias of the given nets by editing the board file text."""
    if not nets:
        return 0
    s = open(board).read()
    out, i, n = [], 0, 0
    want = set(f'(net "{x}")' for x in nets)
    while True:
        k = min([x for x in (s.find('\n\t(segment', i), s.find('\n\t(via', i), s.find('\n\t(arc', i)) if x >= 0], default=-1)
        if k < 0:
            out.append(s[i:]); break
        e = s.find('\n\t)', k + 1) + 3
        blk = s[k:e]
        out.append(s[i:k])
        if '(locked yes)' not in blk and any(wn in blk for wn in want):
            n += 1
        else:
            out.append(blk)
        i = e
    open(board, 'w').write(''.join(out))
    return n


def main(board, js):
    d = json.load(open(js))
    nr = rip(board, sorted(set(d.get('rip', []))))
    if nr:
        print(f'ripped {nr} items of {sorted(set(d["rip"]))}')
    B = Board(board)
    for t in d['tracks']:
        if abs(t['a'][0] - t['b'][0]) < 1e-6 and abs(t['a'][1] - t['b'][1]) < 1e-6:
            continue
        B.track(tuple(t['a']), tuple(t['b']), t['w'], F_Cu if t['layer'] == 'F.Cu' else B_Cu, B.net(t['net']),
                locked=d.get('lock', False))
    for v in d['vias']:
        B.via(tuple(v['pos']), B.net(v['net']), 0.5, 0.3, locked=d.get('lock', False))
    B.save()
    print(f"applied {len(d['tracks'])} tracks, {len(d['vias'])} vias; failed: {d['failed']}")


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
