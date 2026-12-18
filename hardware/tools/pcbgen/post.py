"""Stage 4 (KiCad python): after autorouting.
  - ULPI: widen to the 50 ohm width (0.36 mm) wherever clearance allows; 0.25 mm remains only at the 0.5 mm-pitch pin escapes
  - copper: U6 +3V3 tab pour with thermal vias, U7 +3.3VA tab pour, VLED pour over the LED anode band
  - GND pours on F.Cu and B.Cu (solid pad connections), GND stitching vias on a 3 mm grid where free
  - silkscreen: refdes 0.8 mm for parts, passives' refdes moved to the fab layer, board legends
Run:  $KPY tools/pcbgen/post.py [board]"""
import os, sys, math
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pcbnew
from geom import Board, V, P, MM, TO, F_Cu, B_Cu, In1, In2, W, H

ULPI_W = 0.36


def cleanup(B):
    """Remove vias connected on one layer only and track stubs with a free end (after autorouting)."""
    def touches(pt, layer, net, skip):
        P0 = V(*pt)
        for t in B.b.GetTracks():
            if t is skip or t.GetNetCode() != net:
                continue
            if t.GetClass() == 'PCB_VIA':
                if math.dist(P(t.GetPosition()), pt) < TO(t.GetWidth(F_Cu)) / 2 + 0.01:
                    return True
            elif t.GetLayer() == layer:
                if math.dist(P(t.GetStart()), pt) < 0.02 or math.dist(P(t.GetEnd()), pt) < 0.02:
                    return True
                if pcbnew.SHAPE_SEGMENT(t.GetStart(), t.GetEnd(), t.GetWidth()).Collide(P0, 0):
                    return True
        for m in B.b.GetFootprints():
            for p in m.Pads():
                if p.GetNetCode() == net and p.IsOnLayer(layer) and p.GetEffectiveShape(layer).Collide(P0, 0):
                    return True
        for z in B.b.Zones():
            if z.GetNetCode() == net and z.IsOnLayer(layer) and not z.GetIsRuleArea():
                if z.HitTestFilledArea(layer, P0, 0):
                    return True
        return False
    removed = [0, 0]
    changed = True
    while changed:
        changed = False
        for t in list(B.b.GetTracks()):
            net = t.GetNetCode()
            if t.GetClass() == 'PCB_VIA':
                if t.GetNetname() in ('GND', '+3V3'):
                    continue
                c = P(t.GetPosition())
                if not (touches(c, F_Cu, net, t) and touches(c, B_Cu, net, t)):
                    B.b.Remove(t); removed[0] += 1; changed = True
            else:
                for e in (P(t.GetStart()), P(t.GetEnd())):
                    if not touches(e, t.GetLayer(), net, t):
                        B.b.Remove(t); removed[1] += 1; changed = True
                        break
    return removed


def widen_ulpi(B):
    n_w = n_k = 0
    for t in list(B.b.GetTracks()):
        if t.GetClass() == 'PCB_VIA' or not t.GetNetname().startswith('/MCU/ULPI_'):
            continue
        a, b = P(t.GetStart()), P(t.GetEnd())
        old = TO(t.GetWidth())
        t.SetWidth(MM(ULPI_W))
        ok = B.seg_ok(a, b, ULPI_W, t.GetNet(), layer=t.GetLayer(), clr=0.2)
        # never widen a segment that touches a 0.5 mm-pitch pin (it would crowd the neighbour)
        for ref in ('U1', 'U2'):
            for p in B.fp[ref].Pads():
                if p.GetNetCode() == t.GetNetCode():
                    if math.dist(P(p.GetPosition()), a) < 1.2 or math.dist(P(p.GetPosition()), b) < 1.2:
                        ok = False
        if ok:
            n_w += 1
        else:
            t.SetWidth(MM(old)); n_k += 1
    return n_w, n_k


def tab_pours(B):
    # U6 (AMS1117 +3V3): pour around the tab, thermal vias into the In2 +3V3 plane
    x, y = P(B.pad('U6', '2').GetPosition())          # first pad numbered 2 (centre pin or tab)
    tabs = [p for p in B.fp['U6'].Pads() if p.GetNumber() == '2']
    tab = max(tabs, key=lambda p: p.GetSize(F_Cu).x * p.GetSize(F_Cu).y)
    tx, ty = P(tab.GetPosition())
    B.zone('+3V3', F_Cu, [(tx - 2.6, ty - 3.4), (tx + 2.9, ty - 3.4), (tx + 2.9, ty + 3.4), (tx - 2.6, ty + 3.4)],
           prio=3, name='U6 tab')
    for dx in (2.3,):
        for dy in (-2.2, -1.1, 0.0, 1.1, 2.2):
            q = (tx + dx, ty + dy)
            if B.via_ok(q, '+3V3', 0.6, 0.3):
                B.via(q, '+3V3', 0.6, 0.3)
    tabs = [p for p in B.fp['U7'].Pads() if p.GetNumber() == '2']
    tab = max(tabs, key=lambda p: p.GetSize(F_Cu).x * p.GetSize(F_Cu).y)
    tx, ty = P(tab.GetPosition())
    B.zone('+3.3VA', F_Cu, [(tx - 2.9, ty - 3.4), (tx + 2.6, ty - 3.4), (tx + 2.6, ty + 3.4), (tx - 2.9, ty + 3.4)],
           prio=3, name='U7 tab')


def led_pour(B):
    # VLED copper over the anode band between the two LED rows, out to the board edge
    a = [P(B.pad(d, '2').GetPosition()) for d in ('D1', 'D2', 'D3', 'D4')]
    y0 = min(p[1] for p in a) - 1.3
    y1 = max(p[1] for p in a) + 1.3
    B.zone('/TX_Chain/VLED', F_Cu, [(0.6, y0), (12.0, y0), (12.0, y1), (0.6, y1)], prio=3, name='VLED anode band')


def gnd_pours(B):
    outline = [(0, 0), (W, 0), (W, H), (0, H)]
    B.zone('GND', F_Cu, outline, prio=1, clearance=0.25, name='GND top')
    B.zone('GND', B_Cu, outline, prio=1, clearance=0.25, name='GND bottom')


def stitch(B, pitch=3.0):
    n = 0
    y = 1.6
    while y < H - 1.0:
        x = 1.6
        while x < W - 1.0:
            if B.via_ok((x, y), 'GND', 0.5, 0.3, clr=0.3, other_via=0.9, same_via=1.5):
                B.via((x, y), 'GND', 0.5, 0.3, locked=False)
                n += 1
            x += pitch
        y += pitch
    return n


KEEP_SILK = ('U', 'J', 'D', 'Q', 'TP', 'Y')


def silk(B):
    for ref, m in B.fp.items():
        r = m.Reference()
        r.SetTextSize(pcbnew.VECTOR2I(MM(0.8), MM(0.8)))
        r.SetTextThickness(MM(0.15))
        if not ref.startswith(KEEP_SILK) or ref.startswith('H'):
            r.SetLayer(pcbnew.F_Fab)
        m.Value().SetVisible(False)


def text(B, s, x, y, size=1.0, thick=0.18, layer=pcbnew.F_SilkS, angle=0, just=None):
    t = pcbnew.PCB_TEXT(B.b)
    t.SetText(s)
    t.SetPosition(V(x, y))
    t.SetLayer(layer)
    t.SetTextSize(pcbnew.VECTOR2I(MM(size), MM(size)))
    t.SetTextThickness(MM(thick))
    t.SetTextAngleDegrees(angle)
    if just == 'left':
        t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
    B.b.Add(t)
    return t


TP_NAMES = {'TP1': '5V', 'TP2': '3V3', 'TP3': 'GND', 'TP4': 'DAC', 'TP5': 'ISNS', 'TP6': 'TIA', 'TP7': 'ADC'}


def legends(B):
    F, BK = pcbnew.F_SilkS, pcbnew.B_SilkS
    # test points: show the signal name instead of the refdes
    for ref, name in TP_NAMES.items():
        m = B.fp[ref]
        m.Reference().SetVisible(False)
        x, y = P(m.GetPosition())
        dy = 1.95 if y < 46 else -1.95
        text(B, name, x, y + dy, 0.8, 0.15)
    # functional labels (front)
    text(B, 'TX LEDs', 0.95, 13.8, 0.8, 0.15, angle=90)
    text(B, 'RX PHOTODIODE', 44.9, 38.75, 0.8, 0.15)
    j2x, j2y = P(B.fp['J2'].GetPosition())
    p1 = B.pxy('J2', '1')
    text(B, '1', p1[0] - 1.75, p1[1], 0.8, 0.15)
    text(B, 'SWD', j2x, j2y + 4.35, 0.8, 0.15)
    text(B, 'OFDM-VLC', 38.6, 1.25, 0.8, 0.15)
    text(B, 'REV A', 38.6, 2.6, 0.8, 0.15)
    # back side: product legend (no parts on the bottom, so the whole face is free)
    lines = [('OFDM-VLC', 2.2), ('visible-light OFDM transceiver', 1.0), ('USB 2.0 HS light SDR', 1.0),
             ('REV A  2026-12', 1.0), ('Nick Carrano', 1.0)]
    y = 16.0
    for s_, h in lines:
        t = text(B, s_, 30.0, y, h, 0.2 if h > 1.5 else 0.15, layer=BK)
        t.SetMirrored(True)
        y += h + 1.4
    for s_, x in (('TX', 7.0), ('RX', 53.0)):
        t = text(B, s_, x, 25.0, 1.6, 0.25, layer=BK); t.SetMirrored(True)


def ulpi_report(B):
    L = {}
    for t in B.b.GetTracks():
        n = t.GetNetname()
        if n.startswith('/MCU/ULPI_') and t.GetClass() != 'PCB_VIA':
            L[n[10:]] = L.get(n[10:], 0) + TO(t.GetLength())
    return dict(sorted(L.items()))


def main(path):
    B = Board(path)
    B.fill()
    rv, rt = cleanup(B)
    print(f'cleanup: removed {rv} dangling vias, {rt} stub segments')
    nw, nk = widen_ulpi(B)
    print(f'ULPI segments widened to {ULPI_W} mm: {nw}, kept at route width: {nk}')
    tab_pours(B)
    led_pour(B)
    gnd_pours(B)
    B.fill()
    n = stitch(B)
    print('GND stitching vias:', n)
    silk(B)
    legends(B)
    B.fill()
    B.save()
    L = ulpi_report(B)
    print('ULPI lengths (mm):', ', '.join(f'{k} {v:.1f}' for k, v in L.items()))
    if L:
        print(f'  spread {max(L.values()) - min(L.values()):.1f} mm; CK {L.get("CK", 0):.1f} vs DIR {L.get("DIR", 0):.1f} / NXT {L.get("NXT", 0):.1f}')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', '..', 'ofdm_vlc.kicad_pcb'))
