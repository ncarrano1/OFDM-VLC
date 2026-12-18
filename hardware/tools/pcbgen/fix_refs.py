"""One-off incremental edit: ADC reference cap C81 turned around, VDDA island via, rip the copper the maze will redo."""
import os, sys, math
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from fix_left import rip_text, inbox, segd
from geom import Board, V, P, B_Cu

def pred(net, locked, isvia, pts):
    if locked:
        return False
    if net == '/RX_Chain/ADC_REFTF' and inbox(pts, (51.6, 14.4, 53.3, 14.8)):
        return True
    if net == '/RX_Chain/ADC_REFBF' and inbox(pts, (54.1, 14.4, 55.6, 15.7)):
        return True
    if net == '/MCU/PD_DC' and inbox(pts, (40.0, 28.0, 49.0, 33.0)):
        return True
    if net == 'VBUS' and inbox(pts, (24.0, 40.5, 37.5, 50.0)):
        return True
    return False

board = sys.argv[1]
print('ripped', rip_text(board, pred))
B = Board(board)
m = B.fp['C81']; m.SetPosition(V(53.7, 14.4)); m.SetOrientationDegrees(180)
n = B.net
# REFTF: U4.22 -> under C81's REFBF pad -> C81 REFTF pad -> C79 REFTF pad
a = B.pxy('U4', '22'); c1 = B.pxy('C81', '1'); c79 = B.pxy('C79', '1')
B.path([a, (52.6, a[1]), (52.72, 15.0), (c1[0], 15.0), c1], 0.2, net=n('/RX_Chain/ADC_REFTF'))
B.track(c1, c79, 0.25, net=n('/RX_Chain/ADC_REFTF'))
# REFBF: U4.24 stub -> C81 REFBF pad
c2 = B.pxy('C81', '2')
B.track((52.51, 13.58), c2, 0.25, net=n('/RX_Chain/ADC_REFBF'))
# VDDA island (C26/C27/pins 20-21) -> +3.3VA trunk on B.Cu
VA = n('+3.3VA'); c27 = B.pxy('C27', '1'); v = (19.75, 24.55)
B.track(c27, v, 0.25, net=VA); B.via(v, VA, 0.5, 0.3)
B.path([v, (19.3, 24.1), (15.8, 24.1)], 0.3, layer=B_Cu, net=VA)
B.save()
print('C81 turned, REFTF/REFBF re-tied, VDDA via added')
