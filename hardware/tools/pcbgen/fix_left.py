"""One-off incremental edit of the routed board: rip conflicting copper, move C27, draw left_edge() (KiCad python)."""
import os, sys, re
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import pcbnew
from geom import Board, V, P

def rip_text(path, pred):
    s = open(path).read(); out = []; i = 0; n = 0
    while True:
        ks = [x for x in (s.find('\n\t(segment', i), s.find('\n\t(via', i)) if x >= 0]
        if not ks: out.append(s[i:]); break
        k = min(ks); e = s.find('\n\t)', k + 1) + 3
        blk = s[k:e]; out.append(s[i:k])
        net = re.search(r'\(net "([^"]*)"\)', blk).group(1)
        pts = [(float(a) - 100, float(b) - 100) for a, b in re.findall(r'\((?:start|end|at) ([\d.]+) ([\d.]+)\)', blk)]
        if pred(net, '(locked yes)' in blk, 'via' in blk[:10], pts):
            n += 1
        else:
            out.append(blk)
        i = e
    open(path, 'w').write(''.join(out)); return n

inbox = lambda pts, b: any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for x, y in pts)
CORR = (16.85, 25.9, 22.55, 42.45)          # new PD_DC / CC1 channel (left edge)
OLD27 = (19.9, 25.3, 22.3, 28.0)            # old C27 position and its stubs
import math
def segd(c, a, b):
    ax, ay = a; bx, by = b; dx, dy = bx - ax, by - ay; l2 = dx * dx + dy * dy
    t = 0 if l2 == 0 else max(0, min(1, ((c[0] - ax) * dx + (c[1] - ay) * dy) / l2))
    return math.dist(c, (ax + t * dx, ay + t * dy))
KEEP_CLEAR = [(16.48, 30.8)]                 # new C52 GND via
def pred(net, locked, isvia, pts):
    if not locked and len(pts) >= 2 and any(segd(c, pts[0], pts[1]) < 0.9 for c in KEEP_CLEAR):
        return True
    if net in ('/MCU/PD_DC', '/MCU/USB_CC1', 'Net-(J1-SHIELD)') and not locked:
        return True
    if not locked and (inbox(pts, CORR) or inbox(pts, OLD27)):
        return True
    if locked and net == 'GND' and inbox(pts, (20.0, 26.2, 20.9, 26.6)):      # old C27 GND stub + via
        return True
    if net == '/MCU/USB_CC2' and inbox(pts, (26.0, 43.9, 35.0, 46.0)):         # CC2 jumper under J1 (re-routed)
        return True
    if locked and net == 'GND' and inbox(pts, (16.4, 29.7, 17.5, 30.3)):      # C52 GND via in the new channel
        return True
    if net == 'Net-(U2-RBIAS)':                                                # 3 um short of 0.2 mm: re-route
        return True
    return False

if __name__ == '__main__':
    board = sys.argv[1]
    print('ripped', rip_text(board, pred), 'items')
    B = Board(board)
    m = B.fp['C27']; m.SetPosition(V(18.8, 25.7)); m.SetOrientationDegrees(180)
    import fanout
    fanout.left_edge(B)
    g = B.pxy('C52', '2'); v = (g[0], g[1] + 0.8)
    B.track(g, v, 0.3, net=B.net('GND')); B.via(v, B.net('GND'), 0.5, 0.3)
    B.save()
    print('C27 moved, left-edge escapes drawn')
