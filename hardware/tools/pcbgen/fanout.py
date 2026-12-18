"""Stage 2 (KiCad python): hand-placed critical routes, power/ground fan-out and the inner planes.
  - USB 2.0 pair: straight 0.29/0.21 mm run from U2 DP/DM into J1 A6/A7, B6/B7 joined, D6 (DNP ESD) bridged
  - U1: VSS pins tie inward to a GND pour under the package, VDD pins inward to +3V3 plane vias
  - U2: exposed-pad via array, GND pins tied to the pad
  - every other top-side GND / +3V3 pad: its own via to In1 (GND) / In2 (+3V3) next to the pad
  - In1.Cu solid GND, In2.Cu solid +3V3
Run:  $KPY tools/pcbgen/fanout.py [board]"""
import os, sys, math
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pcbnew
from geom import Board, V, P, MM, TO, F_Cu, B_Cu, In1, In2, W, H

PLANE = {'GND': In1, '+3V3': In2}


def usb(B):
    dp, dm = B.pxy('U2', '7'), B.pxy('U2', '8')
    a6, a7, b6, b7 = (B.pxy('J1', n) for n in ('A6', 'A7', 'B6', 'B7'))
    assert abs(dp[0] - a6[0]) < 1e-3 and abs(dm[0] - a7[0]) < 1e-3, 'U2 DP/DM must sit over J1 A6/A7'
    DP, DM = B.net('/USB_PHY/USB_DP'), B.net('/USB_PHY/USB_DM')
    w = 0.29
    B.track(dp, a6, w, net=DP)
    B.track(dm, a7, w, net=DM)
    # D+ second row: B6 joined to A6 under the receptacle body (behind the pad row)
    yb = a6[1] + 1.3
    B.path([b6, (b6[0], yb), (a6[0], yb), a6], 0.2, net=DP)
    # D6 (DNP USBLC6-2SC6): pads 1-6 (I/O1 = D+) and 3-4 (I/O2 = D-) bridged under the package
    p1, p6, p3, p4 = (B.pxy('D6', n) for n in ('1', '6', '3', '4'))
    B.track(p1, p6, 0.2, net=DP)
    B.track(p3, p4, 0.2, net=DM)
    B.track(p6, (dp[0], p6[1]), 0.2, net=DP)                       # D+ tap, 1.3 mm
    # D- second row: B7 -> D6 I/O2 on F.Cu, then one B.Cu hop under the pair to the A7 line
    v1 = (b7[0] - 0.6, p4[1] + 0.6)
    B.path([b7, (b7[0], b7[1] - 0.86), v1, p4], 0.2, net=DM)
    v2 = (a7[0] + 0.75, p4[1] + 0.2)
    B.via(v1, DM, 0.5, 0.3); B.via(v2, DM, 0.5, 0.3)
    B.track(v1, v2, 0.2, layer=B_Cu, net=DM)
    B.track(v2, (a7[0], v2[1]), 0.2, net=DM)
    # VBUS: D6 pin 5 (boxed in by the two bridges) drops to a via in the middle of the package;
    # both receptacle VBUS pads get a via just behind the pad row for the B.Cu trunk
    VB = B.net('VBUS')
    p5 = B.pxy('D6', '5'); dc = P(B.fp['D6'].GetPosition())
    B.track(p5, dc, 0.3, net=VB); B.via(dc, VB, 0.5, 0.3)
    for n in ('A4', 'A9'):
        x, y = B.pxy('J1', n)
        v = (x, y - 1.2)
        B.track((x, y), v, 0.4, net=VB); B.via(v, VB, 0.6, 0.3)
    # no top-layer tracks under the receptacle shell (behind the B-row join)
    jx, jy = P(B.fp['J1'].GetPosition())
    y0 = a6[1] + 1.6
    B.keepout([(jx - 4.9, y0), (jx + 4.9, y0), (jx + 4.9, H), (jx - 4.9, H)], name='J1 shell: no top tracks')


def chamfer(pts, c=0.4):
    """Replace each 90-degree corner of an orthogonal path by a 45-degree chamfer of leg c."""
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        a, b, d = pts[i - 1], pts[i], pts[i + 1]
        u = (b[0] - a[0], b[1] - a[1]); v = (d[0] - b[0], d[1] - b[1])
        lu, lv = math.hypot(*u), math.hypot(*v)
        if lu < 1e-6 or lv < 1e-6 or abs(u[0] * v[0] + u[1] * v[1]) > 1e-6:
            out.append(b); continue
        k = min(c, lu / 2, lv / 2)
        out.append((b[0] - u[0] / lu * k, b[1] - u[1] / lu * k))
        out.append((b[0] + v[0] / lv * k, b[1] + v[1] / lv * k))
    out.append(pts[-1])
    return out


def ulpi(B):
    """Hand-routed ULPI escape between U1 (bottom-left / bottom / right pins) and U2 (data on top, controls on the right).
    F.Cu where planar; vias placed for the B.Cu legs that the autorouter completes."""
    w = 0.25
    N = lambda n: B.net('/MCU/ULPI_' + n)
    u = lambda n: B.pxy('U1', n)
    q = lambda n: B.pxy('U2', n)
    # D1, D2: straight down
    B.track(u('34'), q('23'), w, net=N('D1'))
    B.track(u('35'), q('22'), w, net=N('D2'))
    # D3, D4: down, left under the unused bottom pins 36-45, down into U2
    for mp, up, y, n in (('46', '21', 30.9, 'D3'), ('47', '20', 31.35, 'D4')):
        a, b = u(mp), q(up)
        B.path(chamfer([a, (a[0], y), (b[0], y), b], 0.3), w, net=N(n))
    # D0: out of the left side, down, across under C21 into U2 D0
    a, b = u('25'), q('24')
    B.path(chamfer([a, (22.0, a[1]), (22.0, 32.35), (b[0], 32.35), b], 0.4), w, net=N('D0'))
    # D5, D6: right-side escape vias (B.Cu leg by the router) and vias above U2 D5/D6, clear of the D4 run
    for mp, vm, n in (('51', (40.1, 28.25), 'D5'), ('52', (40.85, 27.4), 'D6')):
        a = u(mp)
        B.path([a, (a[0] + 0.9, a[1]), vm], w, net=N(n)); B.via(vm, N(n))
    b = q('19'); v5 = (31.1, 31.95)
    B.path([b, (b[0], b[1] - 0.56), v5], w, net=N('D5')); B.via(v5, N('D5'))
    b = q('18'); v6 = (32.15, 31.95)
    B.path([b, (b[0], b[1] - 0.56), v6], w, net=N('D6')); B.via(v6, N('D6'))
    # D7: PB5 is on the top edge of U1: via above pin 91, B.Cu under the package, via right of U2's top-right corner
    a = u('91'); va = (a[0], 12.9)
    B.track(a, va, w, net=N('D7')); B.via(va, N('D7'))
    b = q('17'); vb = (33.3, 32.4)
    B.path([b, (b[0], b[1] - 0.21), (b[0] + 0.9, b[1] - 0.21), vb], w, net=N('D7')); B.via(vb, N('D7'))
    # CK (and the PIXCLK / HSYNC neighbours): vias straight below the pins
    for pin, v, net in (('29', (26.5, 31.2), N('CK')), ('30', (27.25, 31.3), B.net('/MCU/ADC_CLK')),
                        ('28', (25.75, 31.75), B.net('/MCU/DCMI_HSYNC'))):
        a = u(pin)
        B.path([a, (a[0], a[1] + 1.0), v] if pin != '29' else [a, v], w, net=net); B.via(v, net)
    # U2 right side: CK/STP/DIR/NXT fan out at 45 degrees into a row of vias at y = 38.0
    yv, X0 = 38.0, 35.25
    for k, (pin, n) in enumerate((('14', 'CK'), ('13', 'STP'), ('12', 'DIR'), ('11', 'NXT'))):
        a = q(pin)
        vx = X0 + 0.85 * (3 - k)
        xt = vx - (yv - a[1])
        B.path([a, (xt, a[1]), (vx, yv)], w, net=N(n)); B.via((vx, yv), N(n))
    # RESET (USB_PHY_RST): short stub to a via
    a = q('9'); v = (33.6, 37.75)
    B.path([a, (33.25, a[1]), v], w, net=B.net('/MCU/USB_PHY_RST')); B.via(v, B.net('/MCU/USB_PHY_RST'))
    # XI (MCO_24M): left side, out between C12 and C14 to a via
    a = q('28'); v = (24.3, a[1])
    B.track(a, v, w, net=B.net('/MCU/MCO_24M')); B.via(v, B.net('/MCU/MCO_24M'))
    # PHY_1V8 pin 15: to its 4.7 uF (C13) on the right, via for the tie to pin 26 on the left
    a = q('15'); c = B.pxy('C13', '1')
    B.path([a, (c[0] - 0.6, a[1]), c], 0.25, net=B.net('/USB_PHY/PHY_1V8'))
    v = (36.2, 35.05)
    B.path([(c[0] - 0.6, a[1]), v], 0.25, net=B.net('/USB_PHY/PHY_1V8')); B.via(v, B.net('/USB_PHY/PHY_1V8'))
    # left-column caps: vias beside the pad-1 of C12 (PHY_1V8) and C14 (PHY_A1V8) for the B.Cu ties
    for ref, net in (('C12', '/USB_PHY/PHY_1V8'), ('C14', '/USB_PHY/PHY_A1V8')):
        c = B.pxy(ref, '1'); v = (c[0] + 0.57, c[1])
        B.track(c, v, 0.25, net=B.net(net)); B.via(v, B.net(net))


def crystal_and_top(B):
    """HSE crystal (pads 1/3 diagonal): IN straight to pad 1, OUT under the crystal body between the pads.
    VSYNC link PB4 (pin 90) -> PB7 (pin 93) runs just inside the pin ring; ADC_D5 escapes over the ULPI_D7 via."""
    n = B.net
    a = B.pxy('U1', '12'); p1 = B.pxy('Y1', '1')
    B.path([a, (p1[0] + 0.7, a[1]), p1], 0.2, net=n('/MCU/HSE_IN'))
    c = B.pxy('C16', '1')
    B.path([p1, (p1[0], c[1] + 0.3), c], 0.2, net=n('/MCU/HSE_IN'))
    a = B.pxy('U1', '13'); p3 = B.pxy('Y1', '3')
    B.path([a, (p3[0] + 0.45, a[1]), (p3[0], a[1] + 0.45), p3], 0.15, net=n('/MCU/HSE_OUT'))
    c = B.pxy('C17', '1')
    B.path([p3, (p3[0], c[1] - 0.45), c], 0.2, net=n('/MCU/HSE_OUT'))
    # VSYNC link inside the ring
    a = B.pxy('U1', '90'); b = B.pxy('U1', '93')
    yi = a[1] + 1.25
    B.path([a, (a[0], yi), (b[0], yi), b], 0.2, net=n('/MCU/DCMI_VSYNC'))
    # DAC bus PD0..PD7 (pins 81..88) -> MS9708 D0..D7 (pins 8..1): nested L, D7 innermost, 45-degree corners
    for i in range(8):
        a = B.pxy('U1', str(81 + i)); b = B.pxy('U3', str(8 - i))
        B.path(chamfer([a, (a[0], b[1]), b], 0.35), 0.2, net=n(f'/MCU/DAC_D{i}'))
    # ADC_D6 / ADC_D7 (pins 95 / 96): up to vias; their B.Cu legs pass over the ULPI_D7 via under the DAC bus
    for pin, v in (('95', (27.5, 11.95)), ('96', (26.75, 11.3))):
        a = B.pxy('U1', pin); net = B.pad('U1', pin).GetNet()
        B.path([a, (a[0], v[1] + 0.6), v] if pin == '96' else [a, v], 0.2, net=net); B.via(v, net)
    # BOOT0 (pin 94): inward to a via inside the ring; its pull-down (R6) sits left of the package
    a = B.pxy('U1', '94')
    v = (a[0], a[1] + 1.95)
    B.track(a, v, 0.2, net=n('/MCU/BOOT0')); B.via(v, n('/MCU/BOOT0'))
    # ADC_D5 (pin 92): up beside the D7 stub, over the D7 via, to a via for its B.Cu leg
    a = B.pxy('U1', '92')
    v = (a[0] + 1.45, 11.7)
    net = B.pad('U1', '92').GetNet()
    B.path([a, (a[0], 12.3), (a[0] + 0.6, 11.7), v], 0.2, net=net); B.via(v, net)


def left_edge(B):
    """U1 pins 20-23: VREF+/VDDA tied and decoupled (C26, C27 moved left), PD_DC and USB_CC1 straight out to the left,
    down the free channel at x = 17.2 / 17.7 mm. PD_DC drops to B.Cu for its run to the RX side; CC1 goes to its Rd (R1).
    J1 A5 (CC1 on the receptacle) drops to a via behind the pad row."""
    n = B.net
    a20, a21, a22, a23 = (B.pxy('U1', k) for k in ('20', '21', '22', '23'))
    VA = n('+3.3VA')
    B.track((a20[0] - 0.6, a20[1]), (a21[0] - 0.6, a21[1]), 0.25, net=VA)
    c26 = B.pxy('C26', '1'); B.path([c26, (c26[0] + 0.2, a20[1]), (a20[0] - 0.6, a20[1])], 0.25, net=VA)
    c27 = B.pxy('C27', '1'); B.path([c27, (c27[0] + 0.25, a21[1]), a21], 0.3, net=VA)
    g27 = B.pxy('C27', '2'); v = (g27[0] - 0.52, g27[1] + 0.2)
    B.track(g27, v, 0.3, net=n('GND')); B.via(v, n('GND'), 0.5, 0.3)
    PD = n('/MCU/PD_DC')
    vpd = (17.2, 40.4)
    B.path([a22, (17.7, a22[1]), (17.2, a22[1] + 0.5), (17.2, 40.6), vpd], 0.2, net=PD); B.via(vpd, PD)
    CC = n('/MCU/USB_CC1'); r1 = B.pxy('R1', '1')
    B.path([a23, (18.05, a23[1]), (17.8, a23[1] + 0.25), (17.8, r1[1] - 0.25), (18.05, r1[1]), r1], 0.2, net=CC)
    a5 = B.pxy('J1', 'A5'); v5 = (a5[0], a5[1] + 1.1)
    B.track(a5, v5, 0.2, net=CC); B.via(v5, CC)


def mcu_core(B):
    cx, cy = P(B.fp['U1'].GetPosition())
    s = 6.4
    B.zone('GND', F_Cu, [(cx - s, cy - s), (cx + s, cy - s), (cx + s, cy + s), (cx - s, cy + s)], prio=5,
           clearance=0.25, name='U1 core GND')

    gnd, v33 = B.net('GND'), B.net('+3V3')
    for p in B.fp['U1'].Pads():
        n = p.GetNetname()
        if n not in ('GND', '+3V3'):
            continue
        x, y = P(p.GetPosition())
        dx, dy = x - cx, y - cy
        # unit vector pointing inward along the pin
        if abs(dx) > abs(dy):
            u = (-math.copysign(1, dx), 0)
        else:
            u = (0, -math.copysign(1, dy))
        r = max(abs(dx), abs(dy))
        if n == 'GND':
            end = (x + u[0] * (r - 6.0), y + u[1] * (r - 6.0))
            B.track((x, y), end, 0.25, net=gnd)
        else:
            # step the via 0.35 mm sideways, away from an adjacent VSS pin, so the core pour stays wide there
            side = (u[1], -u[0])
            num = int(p.GetNumber())
            nb = [q for q in B.fp['U1'].Pads() if q.GetNumber() in (str(num - 1), str(num + 1)) and q.GetNetname() == 'GND']
            sgn = 0.0
            if nb:
                qx, qy = P(nb[0].GetPosition())
                sgn = -1.0 if (qx - x) * side[0] + (qy - y) * side[1] > 0 else 1.0
            mid = (x + u[0] * (r - 6.2), y + u[1] * (r - 6.2))
            end = (x + u[0] * (r - 5.55) + side[0] * 0.35 * sgn, y + u[1] * (r - 5.55) + side[1] * 0.35 * sgn)
            B.path([(x, y), mid, end], 0.25, net=v33)
            B.via(end, v33, 0.5, 0.3)
    # GND stitching vias in the core
    for ox in (-3.0, 0.0, 3.0):
        for oy in (-3.0, 0.0, 3.0):
            B.via((cx + ox, cy + oy), gnd, 0.6, 0.3)


def u2_core(B):
    cx, cy = B.pxy('U2', '33')
    gnd = B.net('GND')
    for ox in (-1.1, 0.0, 1.1):
        for oy in (-1.1, 0.0, 1.1):
            B.via((cx + ox, cy + oy), gnd, 0.5, 0.3)
    # pin 2 straight into the exposed pad, pin 1 bridged to pin 2 along the pad ends, pin 10 into the pad
    x1, y1 = B.pxy('U2', '1'); x2, y2 = B.pxy('U2', '2')
    B.track((x2, y2), (x2, cy + 1.35), 0.25, net=gnd)
    B.track((x1, y1 - 0.13), (x2, y2 - 0.13), 0.25, net=gnd)
    x, y = B.pxy('U2', '10')
    B.track((x, y), (cx + 1.35, y), 0.25, net=gnd)
    # +3V3: REG_EN (31) bridged to VDD3.3 (30) along the pad ends; VDD3.3 pin 6 to its own plane via
    v33 = B.net('+3V3')
    x0, y0 = B.pxy('U2', '30'); x1, y1 = B.pxy('U2', '31')
    B.track((x0 - 0.2, y0), (x1 - 0.2, y1), 0.25, net=v33)
    x, y = B.pxy('U2', '6')
    B.path([(x, y), (x, y + 0.6), (30.85, 38.85)], 0.25, net=v33); B.via((30.85, 38.85), v33, 0.5, 0.3)


DIRECT = [('U1', '11', 'C20', '1'), ('U1', '27', 'C21', '1'), ('U1', '50', 'C22', '1'), ('U1', '75', 'C23', '1'),
          ('U1', '100', 'C24', '1'), ('U1', '73', 'C19', '1'), ('U1', '48', 'C18', '1'),
          ('U2', '25', 'C8', '1'), ('U2', '30', 'C9', '1'), ('U2', '16', 'C11', '1'), ('U2', '26', 'C12', '1'),
          ('U2', '29', 'C14', '1'), ('U2', '15', 'C13', '1'),
          ('U3', '27', 'C47', '1'), ('U4', '2', 'C76', '1')]


def direct(B, miss):
    for r1, n1, r2, n2 in DIRECT:
        p1, p2 = B.pad(r1, n1), B.pad(r2, n2)
        a, b = P(p1.GetPosition()), P(p2.GetPosition())
        net = p1.GetNet()
        w = 0.25
        # L-route: leave the IC pin straight out along its axis, then to the cap
        fpc = P(B.fp[r1].GetPosition())
        dx, dy = a[0] - fpc[0], a[1] - fpc[1]
        corner = (b[0], a[1]) if abs(dx) > abs(dy) else (a[0], b[1])
        ok = False
        for pts in ([a, b], [a, corner, b], [a, (a[0], b[1]) if corner == (b[0], a[1]) else (b[0], a[1]), b]):
            if all(B.seg_ok(pts[i], pts[i + 1], w, net, clr=0.2) for i in range(len(pts) - 1)):
                B.path(pts, w, net=net)
                ok = True
                break
        if not ok:
            miss.append(f'direct {r1}.{n1}-{r2}.{n2}')


def keepouts(B):
    """Fan-out corridors in front of fine-pitch pin rows: no plane vias there."""
    K = []
    x0, y0, x1, y1 = 22.5, 13.55, 39.5, 30.45      # U1 pad tips
    K += [(x0 - 1.7, 15.6, x0, 28.4), (x1, 15.6, x1 + 1.7, 28.4), (24.6, y0 - 1.7, 37.4, y0), (24.6, y1, 37.4, y1 + 1.7)]
    cx, cy = B.pxy('U2', '33')                       # U2 QFN pad tips at 2.85 from centre
    K += [(cx - 2.0, cy - 3.9, cx + 2.0, cy - 2.85), (cx + 2.85, cy - 2.0, cx + 3.9, cy + 2.0)]
    ux, uy = P(B.fp['U3'].GetPosition())             # DAC data pins (right side, rows 1..8)
    K += [(ux + 3.6, uy - 0.8, ux + 5.0, uy + 4.6)]
    ax, ay = P(B.fp['U4'].GetPosition())             # ADC data pins (left side, rows 3..12)
    K += [(ax - 6.0, ay - 3.4, ax - 4.45, ay + 3.4)]
    B.keepouts = K


def pad_extent(p, ang):
    sx, sy = TO(p.GetSize(F_Cu).x) / 2, TO(p.GetSize(F_Cu).y) / 2
    o = math.radians(-p.GetOrientationDegrees())
    a = ang - o
    return abs(sx * math.cos(a)) + abs(sy * math.sin(a))


def fan(B, p, miss, d=0.5, drill=0.3):
    net = p.GetNet()
    c = P(p.GetPosition())
    m = p.GetParentFootprint()
    fc = P(m.GetPosition())
    out = math.atan2(c[1] - fc[1], c[0] - fc[0]) if math.dist(c, fc) > 0.05 else 0.0
    # pad long axis also acceptable
    best = None
    for k in range(24):
        ang = out + math.radians(15 * k) * (1 if k % 2 else -1) * ((k + 1) // 2) / max(1, (k + 1) // 2)
        ang = out + math.radians(15) * (((k + 1) // 2) * (1 if k % 2 else -1))
        e = pad_extent(p, ang)
        for g in (0.12, 0.25, 0.45, 0.7, 1.0, 1.4):
            dist = e + d / 2 + g
            q = (c[0] + dist * math.cos(ang), c[1] + dist * math.sin(ang))
            dev = abs((ang - out + math.pi) % (2 * math.pi) - math.pi)
            cost = dist + 0.9 * dev
            if best and cost >= best[0]:
                continue
            if not B.via_ok(q, net, d, drill):
                continue
            short = TO(min(p.GetSize(F_Cu).x, p.GetSize(F_Cu).y))
            w = 0.25 if short < 0.5 else min(0.4, short)
            if not B.seg_ok(c, q, w, net, clr=0.2):
                continue
            best = (cost, q, w)
    if best is None:
        miss.append(f'{m.GetReference()}.{p.GetNumber()} ({p.GetNetname()})')
        return
    _, q, w = best
    B.track(c, q, w, net=net)
    B.via(q, net, d, drill)


def has_via(B, p):
    """True if the pad already reaches a via or plane tie through copper drawn in this stage."""
    c = P(p.GetPosition())
    sh = p.GetEffectiveShape(F_Cu)
    for t in B.b.GetTracks():
        if t.GetNetCode() != p.GetNetCode():
            continue
        if t.GetClass() == 'PCB_VIA':
            if sh.Collide(pcbnew.SHAPE_CIRCLE(t.GetPosition(), t.GetWidth(F_Cu) // 2), MM(0.05)):
                return True
        elif t.GetLayer() == F_Cu:
            if sh.Collide(pcbnew.SHAPE_SEGMENT(t.GetStart(), t.GetEnd(), t.GetWidth()), 0):
                # follow one hop: a stub that ends on a via, or the U1 core / U2 pad ties
                for e in (t.GetStart(), t.GetEnd()):
                    for v in B.b.GetTracks():
                        if v.GetClass() == 'PCB_VIA' and v.GetNetCode() == p.GetNetCode() and \
                                math.dist(P(v.GetPosition()), P(e)) < 0.05:
                            return True
    return False


SKIP = {('U1',), ('U2',), ('H1',), ('H2',), ('H3',), ('H4',)}


def main(path):
    B = Board(path)
    for t in list(B.b.GetTracks()):
        B.b.Remove(t)
    for z in list(B.b.Zones()):
        B.b.Remove(z)
    miss = []
    usb(B)
    ulpi(B)
    crystal_and_top(B)
    left_edge(B)
    mcu_core(B)
    u2_core(B)
    direct(B, miss)
    keepouts(B)
    order = []
    for m in B.b.GetFootprints():
        ref = m.GetReference()
        if ref in ('U1', 'U2') or ref.startswith('H'):
            continue
        for p in m.Pads():
            if p.GetNetname() in PLANE and p.IsOnLayer(F_Cu) and p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD:
                order.append(p)
    # small pads first (they have fewer options), big pads (tabs, LEDs) last
    order.sort(key=lambda p: TO(p.GetSize(F_Cu).x) * TO(p.GetSize(F_Cu).y))
    for p in order:
        if p.GetNetname() == '+3V3' and has_via(B, p) and p.GetParentFootprint().GetReference() not in ('U6',):
            pass
        fan(B, p, miss)
    # planes
    outline = [(0, 0), (W, 0), (W, H), (0, H)]
    B.zone('GND', In1, outline, prio=0, clearance=0.25, name='GND plane')
    B.zone('+3V3', In2, outline, prio=0, clearance=0.25, name='+3V3 plane')
    B.fill()
    B.save()
    nv = sum(1 for t in B.b.GetTracks() if t.GetClass() == 'PCB_VIA')
    print(f'fan-out done: {nv} vias; {len(miss)} pads without a via:')
    for x in miss:
        print('   ', x)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', '..', 'ofdm_vlc.kicad_pcb'))
