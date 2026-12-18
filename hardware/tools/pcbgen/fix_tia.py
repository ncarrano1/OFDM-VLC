"""Hand-routed TIA input/output nodes (incremental edit, KiCad python).  fix_tia.py board"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from fix_left import rip_text, inbox
from geom import Board, V, P, F_Cu, B_Cu
import fanout

AREA = (42.5, 27.5, 56.5, 39.5)
def pred(net, locked, isvia, pts):
    if net in ('/RX_Chain/TIA_IN', '/RX_Chain/TIA_OUT', 'Net-(C62-Pad2)') and not locked:
        return True
    if net == '/MCU/PD_DC' and not locked and inbox(pts, AREA):
        return True
    if net == 'GND' and inbox(pts, (44.9, 31.3, 46.0, 32.4)):       # C65's old GND stub + via
        return True
    return False

def tia(B):
    n = B.net
    TI, TO = n('/RX_Chain/TIA_IN'), n('/RX_Chain/TIA_OUT')
    d5 = B.pxy('D5', '2'); p2 = B.pxy('U8', '2'); p1 = B.pxy('U8', '1')
    r51a, r51b = B.pxy('R51', '1'), B.pxy('R51', '2'); c62 = B.pxy('C62', '1'); c63b = B.pxy('C63', '2')
    c62b, c63a = B.pxy('C62', '2'), B.pxy('C63', '1')
    x = 49.1
    B.path([d5, (d5[0], d5[1] - 0.55), (d5[0] + 0.585, p2[1]), p2], 0.25, net=TI)
    B.path([(x, p2[1]), (x, c62[1])], 0.25, net=TI)
    B.track((x, r51a[1]), r51a, 0.25, net=TI)
    B.track(c62b, c63a, 0.25, net=n('Net-(C62-Pad2)'))
    # TIA_OUT: pin 1 -> R51.2 -> C63.2; under the SOIC body to C66; over the top of the cluster to R54 and TP6
    B.path([p1, (r51b[0], p1[1] - 0.7), r51b], 0.25, net=TO)
    B.path([r51b, (r51b[0], r51b[1] - 0.5), (c63b[0], c63b[1] + 0.95), c63b], 0.25, net=TO)
    c66 = B.pxy('C66', '1')
    B.path([r51b, (51.88, r51b[1]), (53.78, r51b[1] + 1.9), (53.78, c66[1] - 0.94), c66], 0.25, net=TO)
    r54 = B.pxy('R54', '1'); tp6 = B.pxy('TP6', '1')
    y = 29.2
    B.path([c63b, (c63b[0], y), (r54[0], y), r54], 0.25, net=TO)
    B.path([(r54[0], y), (tp6[0] + 0.4, y), tp6], 0.25, net=TO)
    # PD_DC: R54.2 -> C65.1 (now adjacent)
    B.track(B.pxy('R54', '2'), B.pxy('C65', '1'), 0.25, net=n('/MCU/PD_DC'))

if __name__ == '__main__':
    board = sys.argv[1]
    print('ripped', rip_text(board, pred))
    B = Board(board)
    for ref, rot in (('R54', 180), ('C65', 180)):
        m = B.fp[ref]; m.SetOrientationDegrees(rot)
    tia(B)
    miss = []
    fanout.fan(B, B.pad('C65', '2'), miss)
    B.track((33.5, 41.85), (34.2, 42.255), 0.5, layer=B_Cu, net=B.net('VBUS'), locked=False)
    B.save()
    print('TIA nodes redrawn; fan-out misses:', miss)
