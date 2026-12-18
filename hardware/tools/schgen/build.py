"""Draw the ofdm_vlc schematic: hierarchical, wired, readable. Run from hardware/:
    python3 tools/schgen/build.py            # write all sheets + checks
Sheets are written to hardware/*.kicad_sch (the root is ofdm_vlc.kicad_sch)."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from kisch import Sheet, uid, g
from parts import lcsc_for

FP_R = 'Resistor_SMD:R_0603_1608Metric'
FP_C04 = 'Capacitor_SMD:C_0402_1005Metric'
FP_C06 = 'Capacitor_SMD:C_0603_1608Metric'
FP_C08 = 'Capacitor_SMD:C_0805_2012Metric'
FP_FB = 'Inductor_SMD:L_0603_1608Metric'
FP_TP = 'TestPoint:TestPoint_Pad_D1.5mm'
U = 2.54  # grid unit


# ---------------------------------------------------------------- part helpers
def R(sh, ref, val, x, y, r=0, side='right'):
    """Resistor (zigzag). r=0 vertical (pin1 top), r=90 horizontal (pin1 left)."""
    ra, va = _fields2(r, side)
    return sh.part('Device:R_US', ref, val, x, y, r=r, fp=FP_R, lcsc=lcsc_for(ref, val, FP_R), ref_at=ra, val_at=va)


def C(sh, ref, val, x, y, r=0, fp=FP_C04, side='right'):
    ra, va = _fields2(r, side)
    return sh.part('Device:C', ref, val, x, y, r=r, fp=fp, lcsc=lcsc_for(ref, val, fp), ref_at=ra, val_at=va)


def _fields2(r, side):
    if r in (0, 180):
        if side == 'right':
            return (1.905, -1.27, 'left'), (1.905, 1.27, 'left')
        return (-1.905, -1.27, 'right'), (-1.905, 1.27, 'right')
    if side == 'below':
        return (0, 2.54, 'center'), (0, 4.445, 'center')
    return (0, -4.445, 'center'), (0, -2.54, 'center')


def cap_to_rail(sh, ref, val, x, rail_y, fp=FP_C04, gnd=True, side='right'):
    """Vertical cap hanging from a horizontal rail at rail_y, GND symbol on pin 2."""
    c = C(sh, ref, val, x, rail_y + 3.81, fp=fp, side=side)
    if gnd:
        sh.power('GND', x, rail_y + 7.62)
    return c


def decoupler(sh, ref, val, x, y, rail, fp=FP_C04):
    """Stand-alone decoupling cap: rail power symbol on top, GND below. (x, y) = cap centre."""
    C(sh, ref, val, x, y, fp=fp)
    sh.power(rail, x, y - 3.81)
    sh.power('GND', x, y + 3.81)


def tp(sh, ref, name, x, y):
    """Test pad, pin at (x, y), body above."""
    return sh.part('Connector:TestPoint', ref, name, x, y, fp=FP_TP, in_bom=False,
                   ref_at=(1.27, -5.08, 'left'), val_at=(1.27, -3.175, 'left'))


def notes(sh, x, y, title, lines, width=None):
    sh.text(title, x, y, size=1.524, bold=True)
    sh.text('\n'.join(lines), x, y + 3.2, size=1.27)


# ---------------------------------------------------------------- Power sheet
def power_sheet():
    sh = Sheet('Power', 'power.kicad_sch', 'A4', 'Power: VBUS, digital 3V3 and analog 3V3A LDOs',
               'U6 digital 3V3, U7 analog 3V3A (via FB1)')
    # ---- digital rail, y = 60.96
    y = 60.96
    sh.power('VBUS', 38.1, y)
    sh.power('PWR_FLAG', 50.8, y)
    tp(sh, 'TP1', '5V', 60.96, y)
    cap_to_rail(sh, 'C1', '10u', 71.12, y, fp=FP_C08)
    u6 = sh.part('Regulator_Linear:AMS1117-3.3', 'U6', 'AMS1117-3.3', 91.44, y,
                 fp='Package_TO_SOT_SMD:SOT-223-3_TabPin2', lcsc=lcsc_for('U6', '', ''),
                 ref_at=(0, -6.35, 'center'), val_at=(0, -4.445, 'center'))
    vi, vo, gp = sh.pin('U6', '3'), sh.pin('U6', '2'), sh.pin('U6', '1')
    sh.wire((38.1, y), vi)
    sh.power('GND', gp[0], gp[1])
    cap_to_rail(sh, 'C2', '22u', 104.14, y, fp=FP_C06)
    cap_to_rail(sh, 'C3', '100n', 114.3, y)
    tp(sh, 'TP2', '3V3', 124.46, y)
    sh.power('+3V3', 134.62, y)
    sh.wire(vo, (134.62, y))
    # ---- analog rail, y = 106.68
    y2 = 106.68
    sh.power('VBUS', 38.1, y2)
    fb = sh.part('Device:FerriteBead_Small', 'FB1', '120R@100MHz', 48.26, y2, r=90, fp=FP_FB,
                 lcsc=lcsc_for('FB1', '', ''), ref_at=(0, -4.445, 'center'), val_at=(0, 3.175, 'center'))
    sh.wire((38.1, y2), sh.pin('FB1', '1'))
    sh.label('VBUS_A', 55.88, y2)
    sh.power('PWR_FLAG', 71.12, y2)
    cap_to_rail(sh, 'C4', '10u', 78.74, y2, fp=FP_C08)
    sh.part('Regulator_Linear:AMS1117-3.3', 'U7', 'AMS1117-3.3', 99.06, y2,
            fp='Package_TO_SOT_SMD:SOT-223-3_TabPin2', lcsc=lcsc_for('U7', '', ''),
            ref_at=(0, -6.35, 'center'), val_at=(0, -4.445, 'center'))
    sh.wire(sh.pin('FB1', '2'), sh.pin('U7', '3'))
    gp = sh.pin('U7', '1'); sh.power('GND', gp[0], gp[1])
    cap_to_rail(sh, 'C5', '22u', 111.76, y2, fp=FP_C06)
    cap_to_rail(sh, 'C6', '100n', 121.92, y2)
    sh.power('+3.3VA', 134.62, y2)
    sh.wire(sh.pin('U7', '2'), (134.62, y2))
    # ---- GND test pad + flag
    sh.part('Connector:TestPoint', 'TP3', 'GND', 160.02, 68.58, fp=FP_TP, in_bom=False,
            ref_at=(1.27, -5.08, 'left'), val_at=(1.27, -3.175, 'left'))
    sh.power('GND', 160.02, 68.58)
    sh.power('PWR_FLAG', 172.72, 68.58)
    sh.power('GND', 172.72, 68.58)
    # ---- mounting holes
    for i, x in enumerate((160.02, 172.72, 185.42, 198.12)):
        sh.part('Mechanical:MountingHole', f'H{i+1}', 'M3', x, 106.68, fp='MountingHole:MountingHole_3.2mm_M3',
                in_bom=False, ref_at=(0, -3.81, 'center'), val_at=(0, 3.81, 'center'))
    sh.text('M3 mounting holes, one per corner', 157.48, 113.03)
    notes(sh, 25.4, 132.08, 'Design notes', [
        'VBUS (5 V) comes from USB-C J1 (sheet USB_PHY). Budget ~565 mA average, ~665 mA peak:',
        '  U6 3V3 digital: H750 ~300 mA, USB3300 55 mA, misc 10 mA -> 0.62 W in U6 (0.71 W at 5.25 V).',
        '  U7 3V3A analog: MS9708 15 mA, MS9280 32 mA, 3x OPA2365 28 mA, refs 5 mA -> 80 mA, 0.14 W.',
        '  LED string (sheet TX_Chain) draws 120 mA average / 220 mA peak straight from VBUS.',
        'Above 500 mA the host must advertise >= 1.5 A on CC; firmware reads USB_CC1/2 on PA1/PA2 first.',
        'Layout: U6 tab (3V3) needs a copper pour of a few cm2 on L1 with vias to L3 for heat.',
        'U7 is a separate LDO (not an LC filter off 3V3) because MCU/PHY noise sits in the 0-5 MHz OFDM band.',
        'FB1 (BLM18PG121, 2 A) keeps VBUS hash out of U7; VBUS_A is only U7 input.',
    ])
    return sh


# ---------------------------------------------------------------- USB + PHY sheet
def usb_sheet():
    sh = Sheet('USB_PHY', 'usb_phy.kicad_sch', 'A4', 'USB-C and USB3300 ULPI PHY',
               'REFCLK = H750 MCO1 24 MHz on XI; D6 is DNP')
    Y = 101.6
    sh.part('Connector:USB_C_Receptacle_USB2.0_16P', 'J1', 'USB-C', 38.1, Y,
            fp='Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12', lcsc=lcsc_for('J1', '', ''),
            ref_at=(-12.7, -24.13, 'left'), val_at=(-12.7, -22.225, 'left'))
    jx = 53.34
    # VBUS
    sh.wire((jx, 86.36), (58.42, 86.36)); sh.power('VBUS', 58.42, 86.36)
    # CC lines, raised above the USB pair, to Rd pull-downs and hierarchical labels
    sh.wire((jx, 91.44), (63.5, 91.44), (63.5, 71.12), (104.14, 71.12))
    sh.wire((jx, 93.98), (68.58, 93.98), (68.58, 83.82), (104.14, 83.82))
    R(sh, 'R1', '5.1k', 86.36, 74.93); sh.power('GND', 86.36, 78.74)
    R(sh, 'R2', '5.1k', 96.52, 87.63); sh.power('GND', 96.52, 91.44)
    sh.hlabel('USB_CC1', 104.14, 71.12, 0, 'output')
    sh.hlabel('USB_CC2', 104.14, 83.82, 0, 'output')
    # D-/D+ : A7/B7 and A6/B6 tied at the connector, straight through D6 to the PHY
    sh.wire((jx, 99.06), (jx, Y))
    sh.wire((jx, 104.14), (jx, 106.68))
    # D6 (DNP ESD array) taps the pair by net labels; in layout the pair runs straight through its pads
    dx6, dy6 = 76.2, 127.0
    sh.part('Power_Protection:USBLC6-2SC6', 'D6', 'USBLC6-2SC6 (DNP)', dx6, dy6, fp='Package_TO_SOT_SMD:SOT-23-6',
            lcsc='', dnp=True, ref_at=(7.62, -6.35, 'left'), val_at=(7.62, -4.445, 'left'))
    for n, net, a in (('1', 'USB_DP', 180), ('6', 'USB_DP', 0), ('3', 'USB_DM', 180), ('4', 'USB_DM', 0)):
        e = sh.stub('D6', n, 2.54); sh.label(net, e[0], e[1], a)
    p5 = sh.pin('D6', '5'); sh.power('VBUS', *p5)
    p2 = sh.pin('D6', '2'); sh.power('GND', *p2)
    xu, yu = 149.86, 116.84
    sh.part('ofdm_vlc:USB3300-EZK', 'U2', 'USB3300-EZK', xu, yu,
            fp='Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm', lcsc=lcsc_for('U2', '', ''),
            ref_at=(12.7, 31.75, 'left'), val_at=(12.7, 33.655, 'left'))
    sh.wire((jx, Y), sh.pin('U2', '8'))
    sh.wire((jx, 104.14), sh.pin('U2', '7'))
    sh.label('USB_DM', 93.98, Y); sh.label('USB_DP', 93.98, 104.14)
    # PHY VBUS sense through R5 (vertical, fed from above)
    pv = sh.pin('U2', '4')
    sh.wire(pv, (121.92, pv[1]), (121.92, 95.25))
    R(sh, 'R5', '820', 121.92, 91.44, side='left')
    sh.power('VBUS', 121.92, 87.63)
    # left-side straps
    lx = xu - 20.32
    for n in ('5', '27', '3'):
        sh.nc(*sh.pin('U2', n))
    e = sh.stub('U2', '28', 5.08); sh.hlabel('MCO_24M', e[0], e[1], 180, 'input')
    sh.wire(sh.pin('U2', '10'), (109.22, 124.46)); sh.power('GND', 109.22, 124.46)
    sh.wire(sh.pin('U2', '31'), (104.14, 129.54)); sh.power('+3V3', 104.14, 129.54)
    sh.wire(sh.pin('U2', '32'), (99.06, 134.62))
    R(sh, 'R4', '12k 1%', 99.06, 138.43, side='left'); sh.power('GND', 99.06, 142.24)
    # VDD3.3 pins tied on top, +3V3
    tops = [sh.pin('U2', n) for n in ('6', '16', '25', '30')]
    for t in tops:
        sh.wire(t, (t[0], 86.36))
    sh.wire((tops[0][0], 86.36), (tops[-1][0], 86.36))
    sh.wire((tops[0][0], 86.36), (tops[0][0], 83.82)); sh.power('+3V3', tops[0][0], 83.82)
    for i, x in enumerate((172.72, 182.88, 193.04, 203.2)):
        decoupler(sh, f'C{8+i}', '100n', x, 73.66, '+3V3')
    # GND pins tied below
    bots = [sh.pin('U2', n) for n in ('1', '2', '33')]
    for b in bots:
        sh.wire(b, (b[0], 147.32))
    sh.wire((bots[0][0], 147.32), (bots[-1][0], 147.32))
    sh.power('GND', bots[1][0], 147.32)
    # ULPI + reset to hierarchical labels
    rx = xu + 20.32
    for n, name, shape in (('17', 'ULPI_D7', 'bidirectional'), ('18', 'ULPI_D6', 'bidirectional'),
                           ('19', 'ULPI_D5', 'bidirectional'), ('20', 'ULPI_D4', 'bidirectional'),
                           ('21', 'ULPI_D3', 'bidirectional'), ('22', 'ULPI_D2', 'bidirectional'),
                           ('23', 'ULPI_D1', 'bidirectional'), ('24', 'ULPI_D0', 'bidirectional'),
                           ('11', 'ULPI_NXT', 'output'), ('12', 'ULPI_DIR', 'output'), ('13', 'ULPI_STP', 'input'),
                           ('14', 'ULPI_CK', 'output'), ('9', 'USB_PHY_RST', 'input')):
        e = sh.stub('U2', n, 5.08); sh.hlabel(name, e[0], e[1], 0, shape)
    # 1.8 V regulator outputs: pins 15 + 26 tied (VDD1.8), pin 29 (VDDA1.8)
    p15, p26, p29 = sh.pin('U2', '15'), sh.pin('U2', '26'), sh.pin('U2', '29')
    sh.wire(p26, (172.72, p26[1]), (172.72, p15[1]))
    sh.wire(p15, (195.58, p15[1]), (195.58, 86.36), (210.82, 86.36))
    sh.label('PHY_1V8', 175.26, p15[1])
    C(sh, 'C12', '100n', 200.66, 90.17); sh.power('GND', 200.66, 93.98)
    C(sh, 'C13', '4.7u', 210.82, 90.17, fp=FP_C06); sh.power('GND', 210.82, 93.98)
    sh.wire(p29, (231.14, p29[1]))
    sh.label('PHY_A1V8', 175.26, p29[1])
    C(sh, 'C14', '100n', 220.98, 105.41); sh.power('GND', 220.98, 109.22)
    C(sh, 'C15', '4.7u', 231.14, 105.41, fp=FP_C06); sh.power('GND', 231.14, 109.22)
    # shield: 1M || 4.7n to GND
    shp = sh.pin('J1', 'SH')
    sh.wire(shp, (shp[0], 129.54))
    sh.wire((shp[0], 129.54), (22.86, 129.54))
    C(sh, 'C7', '4.7n', shp[0], 133.35); sh.power('GND', shp[0], 137.16)
    R(sh, 'R3', '1M', 22.86, 133.35, side='left'); sh.power('GND', 22.86, 137.16)
    g1 = sh.pin('J1', 'A1'); sh.power('GND', *g1)
    for n in ('A8', 'B8'):
        sh.nc(*sh.pin('J1', n))
    notes(sh, 20.32, 152.4, 'Design notes', [
        'USB 2.0 HS: J1 D+/D- -> U2 (USB3300) -> ULPI to the H750 (sheet MCU).',
        'Route D+/D- as a 90 ohm differential pair over solid GND, length-matched, no stubs.',
        'D6 USBLC6-2SC6 (DNP footprint) taps D+/D- by label; in layout the pair runs straight through its pads.',
        'R1/R2 5.1k Rd = USB-C sink. USB_CC1/2 also go to H750 ADC to read the host current advert.',
        'U2 REFCLK: 24 MHz CMOS from H750 MCO1 on XI (0-3.3 V allowed, DS00001783C 6.3); XO open.',
        'U2 RESET is active HIGH (internal pull-down). VDD1.8 pins 15+26 tied per datasheet.',
        'ULPI: 50 ohm, all lines within ~10 mm; ULPI_CK no longer than DIR/NXT (hold margin, pinout.md).',
    ])
    return sh


def pinlab(sh, ref, num, name, hier=False, length=5.08, shape='bidirectional'):
    # NB: local labels directly below a hierarchical-label row get a long stub (length=17.78) so their
    # text clears the hierarchical label column.
    """Stub out of a pin ending in a local or hierarchical label facing away from the part."""
    e = sh.stub(ref, num, length)
    dx, dy = sh.pin_out(ref, num)
    a = {(1, 0): 0, (-1, 0): 180, (0, -1): 90, (0, 1): 270}[(dx, dy)]
    if hier:
        sh.hlabel(name, e[0], e[1], a, shape)
    else:
        sh.label(name, e[0], e[1], a)
    return e


def pinlab_u(sh, ref, num, name, hier=False, length=5.08, shape='bidirectional'):
    return pinlab(sh, ref, num, name, hier, length, shape)


def inline_r(sh, ref, val, num, name, upin, shape, dist=12.7):
    """MCU pin -> horizontal series R -> hierarchical label (fields below the resistor)."""
    px, py = sh.pin('U1', num)
    dx, _ = sh.pin_out('U1', num)
    rx = px + dx * dist
    R(sh, ref, val, rx, py, r=90, side='below')
    a, b = sh.pin(ref, '1'), sh.pin(ref, '2')
    near, far = (a, b) if abs(a[0] - px) < abs(b[0] - px) else (b, a)
    sh.wire((px, py), near)
    end = (far[0] + dx * 5.08, py)
    sh.wire(far, end)
    sh.hlabel(name, end[0], end[1], 0 if dx > 0 else 180, shape)


# ---------------------------------------------------------------- MCU sheet
def mcu_sheet():
    sh = Sheet('MCU', 'mcu.kicad_sch', 'A3', 'STM32H750VBT6 MCU',
               'Pin map: docs/pinout.md (checked against DS12556 Rev 8)')
    ux, uy = 228.6, 152.4
    sh.part('MCU_ST_STM32H7:STM32H750VBTx', 'U1', 'STM32H750VBT6', ux, uy,
            fp='Package_QFP:LQFP-100_14x14mm_P0.5mm', lcsc=lcsc_for('U1', '', ''),
            ref_at=(-20.32, -79.375, 'left'), val_at=(-20.32, 78.74, 'left'))
    H = lambda n, name, shape='bidirectional': pinlab(sh, 'U1', n, name, True, shape=shape)
    L = lambda n, name: pinlab(sh, 'U1', n, name)
    # ---- left side
    L('14', 'NRST'); L('94', 'BOOT0')
    vr = sh.stub('U1', '20', 5.08); sh.power('+3.3VA', *vr)
    L('12', 'HSE_IN'); L('13', 'HSE_OUT')
    L('1', 'LED1'); L('2', 'LED2')
    H('3', 'USB_PHY_RST', 'output'); H('7', 'DAC_SLEEP', 'output'); H('5', 'ADC_STBY', 'output')
    inline_r(sh, 'R11', '33', '4', 'DAC_CLK', 'U1', 'output', dist=27.94)
    for i, n in enumerate(('81', '82', '83', '84', '85', '86', '87', '88')):
        H(n, f'DAC_D{i}', 'output')
    inline_r(sh, 'R12', '33', '59', 'ADC_CLK', 'U1', 'output')
    L('48', 'VCAP1'); L('73', 'VCAP2')
    # ---- right side
    H('22', 'PD_DC', 'input'); H('23', 'USB_CC1', 'input'); H('24', 'USB_CC2', 'input')
    H('25', 'ULPI_D0'); pinlab(sh, 'U1', '28', 'DCMI_HSYNC', length=17.78); H('29', 'ULPI_CK', 'input'); pinlab(sh, 'U1', '30', 'ADC_CLK', length=17.78)
    inline_r(sh, 'R7', '33', '67', 'MCO_24M', 'U1', 'output')
    L('72', 'SWDIO'); L('76', 'SWCLK')
    H('34', 'ULPI_D1'); H('35', 'ULPI_D2'); L('90', 'DCMI_VSYNC'); H('91', 'ULPI_D7')
    H('92', 'ADC_D0', 'input'); pinlab(sh, 'U1', '93', 'DCMI_VSYNC', length=17.78); H('95', 'ADC_D1', 'input'); H('96', 'ADC_D2', 'input')
    H('46', 'ULPI_D3'); H('47', 'ULPI_D4'); H('51', 'ULPI_D5'); H('52', 'ULPI_D6')
    H('15', 'ULPI_STP', 'output'); H('17', 'ULPI_DIR', 'input'); H('18', 'ULPI_NXT', 'input')
    for n, d in (('63', 9), ('64', 8), ('65', 7), ('66', 6), ('79', 4), ('78', 5), ('80', 3)):
        H(n, f'ADC_D{d}', 'input')
    # ---- unused pins
    for n in ('8', '9', '16', '31', '32', '33', '36', '37', '38', '39', '40', '41', '42', '43', '44', '45', '53', '54',
              '55', '56', '57', '58', '60', '61', '62', '68', '69', '70', '71', '77', '89', '97', '98'):
        sh.nc(*sh.pin('U1', n))
    # ---- supplies: VBAT + VDD x5 tied to +3V3 on top, VDDA to +3.3VA, VSS/VSSA to GND
    tops = [sh.pin('U1', n) for n in ('6', '11', '27', '50', '75', '100')]
    for t in tops:
        sh.wire(t, (t[0], t[1] - 2.54))
    yt = tops[0][1] - 2.54
    sh.wire((tops[0][0], yt), (tops[-1][0], yt))
    sh.wire((tops[0][0], yt), (tops[0][0], yt - 2.54)); sh.power('+3V3', tops[0][0], yt - 2.54)
    va = sh.stub('U1', '21', 5.08); sh.power('+3.3VA', *va)
    vs = sh.pin('U1', '10'); vsa = sh.pin('U1', '19')
    sh.wire(vs, (vs[0], vs[1] + 2.54)); sh.wire(vsa, (vsa[0], vsa[1] + 2.54))
    sh.wire((vs[0], vs[1] + 2.54), (vsa[0], vsa[1] + 2.54))
    sh.power('GND', vs[0], vs[1] + 2.54)

    # ================= peripheral groups (left of the MCU) =================
    # HSE crystal 24 MHz, CL 12 pF -> 2 x 18 pF
    cx, cy = 76.2, 50.8
    sh.part('Device:Crystal_GND24', 'Y1', '24MHz', cx, cy, fp='Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm',
            lcsc=lcsc_for('Y1', '', ''), ref_at=(0, -5.08, 'center'), val_at=(0, -3.175, 'center'))
    p1, p3, pg = sh.pin('Y1', '1'), sh.pin('Y1', '3'), sh.pin('Y1', '2')
    sh.wire(p1, (55.88, cy)); sh.label('HSE_IN', 55.88, cy, 180)
    sh.wire(p3, (96.52, cy)); sh.label('HSE_OUT', 96.52, cy, 0)
    C(sh, 'C16', '18p', 66.04, cy + 3.81, side='left'); sh.power('GND', 66.04, cy + 7.62)
    C(sh, 'C17', '18p', 86.36, cy + 3.81); sh.power('GND', 86.36, cy + 7.62)
    sh.power('GND', *pg)
    sh.text('Y1: TAXM24M4RFBCCT2T, CL 12 pF, ESR 30 R.\nC16/C17 = 2 x (12 - ~3 pF stray) = 18 pF.', 50.8, 63.5)
    # Reset, BOOT0, SWD header (Nick's pinout)
    jx, jy = 76.2, 96.52
    sh.part('Connector_Generic:Conn_02x05_Odd_Even', 'J2', 'SWD', jx, jy,
            fp='Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical_SMD', lcsc=lcsc_for('J2', '', ''),
            ref_at=(1.27, -10.16, 'center'), val_at=(1.27, 10.16, 'center'))
    e = sh.stub('J2', '1', 7.62); sh.label('NRST', e[0], e[1], 180)
    e = sh.stub('J2', '2', 7.62); sh.label('SWCLK', e[0], e[1], 0)
    e = sh.stub('J2', '4', 7.62); sh.label('SWDIO', e[0], e[1], 0)
    for n, kind, side in (('5', 'GND', 'L'), ('6', 'GND', 'R'), ('7', '+3V3', 'L'), ('8', '+3V3', 'R')):
        e = sh.stub('J2', n, 7.62)
        r = {('GND', 'L'): 270, ('GND', 'R'): 90, ('+3V3', 'L'): 90, ('+3V3', 'R'): 270}[(kind, side)]
        sh.power(kind, e[0], e[1], r=r)
    for n in ('3', '9', '10'):
        sh.nc(*sh.pin('J2', n))
    sh.text('J2 SWD (Nick std): 1 NRST, 2 SWCLK, 4 SWDIO,\n5/6 GND, 7/8 3V3, 3/9/10 NC. Silkscreen pin 1.', 50.8, 109.22)
    # NRST cap
    sh.label('NRST', 50.8, 127.0, 0); sh.wire((50.8, 127.0), (60.96, 127.0))
    C(sh, 'C29', '100n', 60.96, 130.81); sh.power('GND', 60.96, 134.62)
    # BOOT0 pull-down
    sh.label('BOOT0', 76.2, 127.0, 0); sh.wire((76.2, 127.0), (86.36, 127.0))
    R(sh, 'R6', '10k', 86.36, 130.81); sh.power('GND', 86.36, 134.62)
    # VCAP
    sh.label('VCAP1', 101.6, 127.0, 0); sh.wire((101.6, 127.0), (111.76, 127.0))
    C(sh, 'C18', '2.2u', 111.76, 130.81); sh.power('GND', 111.76, 134.62)
    sh.label('VCAP2', 121.92, 127.0, 0); sh.wire((121.92, 127.0), (132.08, 127.0))
    C(sh, 'C19', '2.2u', 132.08, 130.81); sh.power('GND', 132.08, 134.62)
    sh.text('VCAP: one 2.2 uF per pin (DS12556 Table 13), LDO supply mode.', 50.8, 142.24)
    # status LEDs (source from GPIO, ~1.3 mA)
    for i, (y, ref_r, ref_d) in enumerate(((157.48, 'R9', 'D7'), (167.64, 'R10', 'D8'))):
        sh.label(f'LED{i+1}', 50.8, y, 0)
        R(sh, ref_r, '1k', 68.58, y, r=90)
        sh.wire((50.8, y), sh.pin(ref_r, '1'))
        sh.part('Device:LED', ref_d, 'RED', 83.82, y, r=180, fp='LED_SMD:LED_0603_1608Metric',
                lcsc=lcsc_for(ref_d, '', ''), ref_at=(0, -2.54, 'center'), val_at=(0, 2.54, 'center'))
        sh.wire(sh.pin(ref_r, '2'), sh.pin(ref_d, '2'))
        k = sh.pin(ref_d, '1'); sh.wire(k, (k[0] + 5.08, k[1])); sh.power('GND', k[0] + 5.08, k[1])
    # DCMI sync straps
    sh.label('DCMI_HSYNC', 101.6, 157.48, 0); sh.wire((101.6, 157.48), (124.46, 157.48))
    R(sh, 'R8', '10k', 124.46, 161.29); sh.power('GND', 124.46, 165.1)
    sh.text('HSYNC held low = data valid (HSPOL high).\nVSYNC: PB4 GPIO drives PB7 (frame start).', 101.6, 172.72)
    # decoupling bank
    for i, (ref, val) in enumerate((('C20', '100n'), ('C21', '100n'), ('C22', '100n'), ('C23', '100n'),
                                    ('C24', '100n'), ('C28', '100n'))):
        decoupler(sh, ref, val, 55.88 + i * 12.7, 203.2, '+3V3')
    decoupler(sh, 'C25', '4.7u', 132.08, 203.2, '+3V3', fp=FP_C06)
    decoupler(sh, 'C26', '1u', 147.32, 203.2, '+3.3VA')
    decoupler(sh, 'C27', '100n', 160.02, 203.2, '+3.3VA')
    sh.text('One 100 nF per VDD pin + VBAT (C20-C24, C28), 4.7 uF bulk (C25); VDDA/VREF+: 1 uF + 100 nF.',
            50.8, 213.36)
    notes(sh, 289.56, 40.64, 'Design notes', [
        'ULPI (USB_PHY sheet): PC2_C/PC3_C carry DIR/NXT through the internal analog switch;',
        '  firmware must clear SYSCFG_PMCR.PC2SO/PC3SO before enabling OTG_HS. All ULPI pins very-high speed.',
        'DAC (TX_Chain): PD0..PD7 = 8 consecutive GPIO bits, DMA byte-writes GPIOD->ODR[7:0].',
        '  DAC_CLK = TIM15_CH1 (PE5, AF4) via R11; DMA request = TIM15 update, CH1 compare sets the latch phase.',
        '  DAC_SLEEP = PC13 (static GPIO; VBAT-domain pin, 3 mA max, fine for a logic level).',
        'ADC (RX_Chain): MS9280 D0..D9 -> DCMI bits 5,6,7,9,4,8,3,2,1,0 (AF13; layout bit swap, host LUT);',
        '  ADC_CLK = TIM4_CH1 (PD12, AF2) via R12,',
        '  looped back into DCMI_PIXCLK (PA6). Continuous grab, 10-bit, DMA double buffer.',
        'MCO1 (PA8, AF0) = HSE 24 MHz -> USB3300 XI via R7. 33 R series on all clock outputs.',
        'PA0 = TIA DC level (aiming); PA1/PA2 = USB CC voltages (host current advert).',
        'Clocks: SYSCLK 480 MHz, timers 240 MHz -> 240/24 = 10.000 MSPS.',
    ])
    return sh


# ---------------------------------------------------------------- TX sheet
def tx_sheet():
    sh = Sheet('TX_Chain', 'tx.kicad_sch', 'A3', 'TX chain: MS9708 DAC, 7 MHz LC recon, 4x MMBT2222A LED V-to-I',
               'Sim: sim/led_driver_*.cir; FS 52.5 mA/LED (RSET 8.2k), 2 mA keep-alive (R24)')
    ux, uy = 76.2, 139.7
    sh.part('ofdm_vlc:MS9708', 'U3', 'MS9708', ux, uy, fp='Package_SO:TSSOP-28_4.4x9.7mm_P0.65mm',
            lcsc=lcsc_for('U3', '', ''), ref_at=(-12.7, -24.765, 'left'), val_at=(-2.54, -24.765, 'left'))
    for i, n in enumerate(('8', '7', '6', '5', '4', '3', '2', '1')):
        pinlab_u(sh, 'U3', n, f'DAC_D{i}', True, shape='input')
    pinlab_u(sh, 'U3', '28', 'DAC_CLK', True, shape='input')
    pinlab_u(sh, 'U3', '15', 'DAC_SLEEP', True, shape='input')
    # supplies
    e = sh.stub('U3', '27', 2.54); sh.power('+3V3', *e)
    e = sh.stub('U3', '24', 2.54); sh.power('+3.3VA', *e)
    bots = [sh.pin('U3', n) for n in ('9', '10', '11', '12', '26', '20', '13', '14', '25')]
    for p in bots:
        sh.wire(p, (p[0], p[1] + 2.54))
    yb = bots[0][1] + 2.54
    sh.wire((min(p[0] for p in bots), yb), (max(p[0] for p in bots), yb))
    sh.power('GND', ux, yb)
    sh.text('NC pins 9-14, 25 grounded (MS9708 datasheet).', ux - 15.24, yb + 5.08)
    decoupler(sh, 'C47', '100n', 55.88, 99.06, '+3V3')
    decoupler(sh, 'C45', '100n', 71.12, 99.06, '+3.3VA')
    decoupler(sh, 'C46', '1u', 86.36, 99.06, '+3.3VA')
    # reference / bias pins (right side, top to bottom)
    p = sh.pin('U3', '17'); C(sh, 'C42', '220n', p[0] + 7.62, p[1], r=90); sh.wire(p, sh.pin('C42', '1'))
    e = (sh.pin('C42', '2')[0] + 2.54, p[1]); sh.wire(sh.pin('C42', '2'), e); sh.power('GND', *e, r=90)
    e = sh.stub('U3', '16', 2.54); sh.power('GND', *e, r=90)
    p = sh.pin('U3', '18'); R(sh, 'R20', '8.2k', p[0] + 7.62, p[1], r=90, side='below'); sh.wire(p, sh.pin('R20', '1'))
    e = (sh.pin('R20', '2')[0] + 2.54, p[1]); sh.wire(sh.pin('R20', '2'), e); sh.power('GND', *e, r=90)
    p = sh.pin('U3', '23'); sh.wire(p, (99.06, p[1])); C(sh, 'C44', '100n', 99.06, p[1] + 3.81)
    sh.power('GND', 99.06, p[1] + 7.62)
    p = sh.pin('U3', '19'); sh.wire(p, (111.76, p[1])); C(sh, 'C43', '100n', 111.76, p[1] + 3.81)
    sh.power('+3.3VA', 111.76, p[1] + 7.62, r=180)
    p = sh.pin('U3', '21'); sh.wire(p, (124.46, p[1])); R(sh, 'R23', '220', 124.46, p[1] + 3.81)
    sh.power('GND', 124.46, p[1] + 7.62)
    # IOUTA -> doubly terminated 3rd-order LC filter -> U5A +IN
    p = sh.pin('U3', '22'); y = p[1]
    xs = dict(R21=134.62, C40=147.32, L1=160.02, C41=172.72, R22=187.96, TP4=195.58, R24=210.82)
    R(sh, 'R21', '220', xs['R21'], y + 3.81); sh.power('GND', xs['R21'], y + 7.62)
    C(sh, 'C40', '100p C0G', xs['C40'], y + 3.81); sh.power('GND', xs['C40'], y + 7.62)
    sh.part('Device:L', 'L1', '10u', xs['L1'], y, r=90, fp='Inductor_SMD:L_0805_2012Metric',
            lcsc=lcsc_for('L1', '', ''), ref_at=(0, -4.445, 'center'), val_at=(0, -2.54, 'center'))
    C(sh, 'C41', '100p C0G', xs['C41'], y + 3.81); sh.power('GND', xs['C41'], y + 7.62)
    R(sh, 'R22', '220', xs['R22'], y + 3.81); sh.power('GND', xs['R22'], y + 7.62)
    tp(sh, 'TP4', 'DAC_OUT', xs['TP4'], y)
    R(sh, 'R24', '18k', xs['R24'], y - 3.81); sh.power('+3.3VA', xs['R24'], y - 7.62)
    sh.wire(p, sh.pin('L1', '1'))
    sh.label('DAC_OUT', 101.6, y)
    # U5A: V-to-I driver
    ox, oy = 228.6, y + 2.54
    sh.part('Amplifier_Operational:OPA2356xxD', 'U5', 'OPA2365AIDR', ox, oy, unit=1,
            fp='Package_SO:SOIC-8_3.9x4.9mm_P1.27mm', lcsc=lcsc_for('U5', '', ''),
            ref_at=(2.54, -6.35, 'left'), val_at=(2.54, -4.445, 'left'))
    sh.wire(sh.pin('L1', '2'), sh.pin('U5', '3', 1))
    sh.label('DAC_FILT', 165.1, y)
    ninv, out = sh.pin('U5', '2', 1), sh.pin('U5', '1', 1)
    xa = ninv[0] - 2.54
    sh.wire(ninv, (xa, ninv[1]), (xa, oy + 10.16))
    C(sh, 'C48', '22p C0G', ox, oy + 10.16, r=90, side='below')
    sh.wire((xa, oy + 10.16), sh.pin('C48', '1'))
    xo = out[0] + 2.54
    sh.wire(sh.pin('C48', '2'), (xo, oy + 10.16))
    sh.wire((xa, ninv[1]), (xa - 5.08, ninv[1])); sh.label('LED_FB', xa - 5.08, ninv[1], 180)
    # LED_DRV bus: op-amp output down to the bottom bus feeding the four bases
    yb2 = 193.04
    sh.wire(out, (xo, out[1]), (xo, yb2))
    sh.label('LED_DRV', xo, 187.96, 90)
    # VLED supply rail (y = yr) above the LED anode rail (y = yr2)
    yr = 109.22
    sh.power('VBUS', 231.14, yr)
    sh.part('Device:FerriteBead_Small', 'FB2', '120R@100MHz 2A', 238.76, yr, r=90, fp=FP_FB,
            lcsc=lcsc_for('FB2', '', ''), ref_at=(0, -4.445, 'center'), val_at=(0, 3.175, 'center'))
    sh.wire((231.14, yr), sh.pin('FB2', '1'))
    sh.power('PWR_FLAG', 246.38, yr)
    sh.label('VLED', 261.62, yr)
    cap_to_rail(sh, 'C49', '22u 25V', 360.68, yr, fp=FP_C08)
    cap_to_rail(sh, 'C50', '1u', 375.92, yr)
    cap_to_rail(sh, 'C51', '100n', 388.62, yr)
    sh.wire(sh.pin('FB2', '2'), (388.62, yr))
    yr2 = 121.92
    xq0, dxq = 254.0, 30.48
    sh.wire((xq0 + 2.54, yr), (xq0 + 2.54, yr2))
    for k in range(4):
        xq = xq0 + k * dxq
        q, rb, re_, rf, rc, d = (f'Q{k+1}', f'R{25+k}', f'R{29+k}', f'R{33+k}', f'R{37+k}', f'D{k+1}')
        yq = 160.02
        sh.part('Transistor_BJT:MMBT2222A', q, 'MMBT2222A', xq, yq, fp='Package_TO_SOT_SMD:SOT-23',
                lcsc=lcsc_for(q, '', ''), ref_at=(5.08, -1.27, 'left'), val_at=(5.08, 1.27, 'left'))
        b, e_, c = sh.pin(q, '1'), sh.pin(q, '2'), sh.pin(q, '3')
        # base resistor, vertical, fed from the bottom LED_DRV bus
        R(sh, rb, '22', b[0] - 2.54, yq + 3.81, side='left')
        sh.wire(sh.pin(rb, '1'), b)
        sh.wire(sh.pin(rb, '2'), (b[0] - 2.54, yb2))
        # emitter: 10R sense to GND, 1k to LED_FB
        R(sh, re_, '10', e_[0], e_[1] + 6.35, side='left'); sh.wire(e_, sh.pin(re_, '1'))
        sh.power('GND', e_[0], e_[1] + 10.16)
        en = sh.pin(re_, '1')
        R(sh, rf, '1k', en[0] + 6.35, en[1], r=90, side='below'); sh.wire(en, sh.pin(rf, '1'))
        f2 = sh.pin(rf, '2'); fe = (f2[0] + 2.54, f2[1] + 2.54)
        sh.wire(f2, (fe[0], f2[1]), fe); sh.label('LED_FB', fe[0], fe[1], 270)
        # collector: 10R drop, LED to VLED
        R(sh, rc, '10', c[0], c[1] - 6.35); sh.wire(c, sh.pin(rc, '2'))
        sh.part('Device:LED', d, 'RED 620nm 15deg', c[0], c[1] - 16.51, r=90, fp='ofdm_vlc:LED_PLCC_2835_LargeAnode',
                lcsc=lcsc_for(d, '', ''), ref_at=(2.54, -1.27, 'left'), val_at=(2.54, 1.27, 'left'))
        sh.wire(sh.pin(rc, '1'), sh.pin(d, '1'))
        a = sh.pin(d, '2'); sh.wire(a, (a[0], yr2))
    xs_a = [sh.pin(f'D{k+1}', '2')[0] for k in range(4)]
    sh.wire((xs_a[0], yr2), (xs_a[-1], yr2))
    sh.wire((xo, yb2), (xq0 + 3 * dxq - 7.62, yb2))
    # test pad on LED_FB
    tp(sh, 'TP5', 'ISENSE', 203.2, 165.1); sh.wire((203.2, 165.1), (195.58, 165.1)); sh.label('LED_FB', 195.58, 165.1, 180)
    # U5B unused (grounded follower), U5C supply
    sh.part('Amplifier_Operational:OPA2356xxD', 'U5', 'OPA2365AIDR', 213.36, 241.3, unit=2,
            fp='Package_SO:SOIC-8_3.9x4.9mm_P1.27mm', lcsc=lcsc_for('U5', '', ''),
            ref_at=(2.54, -6.35, 'left'), val_at=(2.54, -4.445, 'left'))
    pp, pn, po = sh.pin('U5', '5', 2), sh.pin('U5', '6', 2), sh.pin('U5', '7', 2)
    sh.wire(pp, (pp[0] - 2.54, pp[1])); sh.power('GND', pp[0] - 2.54, pp[1])
    sh.wire(pn, (pn[0] - 2.54, pn[1]), (pn[0] - 2.54, pn[1] + 5.08), (po[0] + 2.54, pn[1] + 5.08),
            (po[0] + 2.54, po[1]), po)
    sh.part('Amplifier_Operational:OPA2356xxD', 'U5', 'OPA2365AIDR', 182.88, 241.3, unit=3,
            fp='Package_SO:SOIC-8_3.9x4.9mm_P1.27mm', lcsc=lcsc_for('U5', '', ''),
            ref_at=(2.54, -1.27, 'left'), val_at=(2.54, 1.27, 'left'), hide_val=True)
    v8, v4 = sh.pin('U5', '8', 3), sh.pin('U5', '4', 3)
    sh.power('+3.3VA', *v8); sh.power('GND', *v4)
    decoupler(sh, 'C52', '100n', 167.64, 241.3, '+3.3VA')
    sh.text('U5 channel B is unused: grounded unity-gain follower.', 160.02, 254.0)
    notes(sh, 25.4, 205.74, 'Design notes', [
        'DAC: MS9708, internal 1.2 V ref (REFLO = GND, REFIO 220 nF). IOUTFS = 32 x 1.2 V / RSET',
        '  = 4.68 mA with R20 8.2k -> 52.5 mA per LED at full scale (<= 55 mA with +5 % ref).',
        'Recon filter: 3rd-order Butterworth, R = 220 R both ends, 100p / 10u / 100p, fc ~7 MHz.',
        '  DAC_FILT = IOUTA x 110 R + ~20 mV keep-alive (R24 18k from 3V3A).',
        'V-to-I: U5A + 4 branches (Q1-Q4). I_LED = V(DAC_FILT) / 10 R per LED; LED_FB = average emitter',
        '  voltage through 4 x 1k. C48 22p in-loop compensation. Sim: BW 6.6 MHz, PM >= 70 deg.',
        'LED_FB is drawn with net labels (5 places): wiring it as a bus would cross the branches.',
        'Bias 29 mA/LED (DAC mid-code), keep-alive 2 mA/LED at code 0 (avoids op-amp wind-up on',
        '  0 -> full-scale steps; worst step peaks at 59.3 mA/LED). Never exceed 60 mA per LED.',
        'MMBT2222A: <= 123 mW each (5.25 V, low VF); give each collector pad some copper.',
        'VLED = VBUS through FB2 (2 A ferrite), 22u + 1u + 100n at the LED cluster.',
        'Layout: LEDs D1-D4 clustered at one end of the board, >= 25 mm from the photodiode.',
    ])
    return sh


def opamp(sh, ref, unit, x, y, ref_dx=2.54):
    sh.part('Amplifier_Operational:OPA2356xxD', ref, 'OPA2365AIDR', x, y, unit=unit,
            fp='Package_SO:SOIC-8_3.9x4.9mm_P1.27mm', lcsc=lcsc_for(ref, '', ''),
            ref_at=(ref_dx, -6.35, 'left'), val_at=(ref_dx, -4.445, 'left'))
    pins = {1: ('3', '2', '1'), 2: ('5', '6', '7')}[unit]
    return [sh.pin(ref, n, unit) for n in pins]  # +, -, out


def gain_stage(sh, ref, unit, sx, sy, rf, rg, cg, gname):
    """Non-inverting x(1+Rf/Rg) stage; Rf below the op-amp, Rg -> Cg -> GND (DC gain 1)."""
    pp, pn, po = opamp(sh, ref, unit, sx, sy)
    xn, xo = pn[0] - 2.54, po[0] + 2.54
    yf = sy + 10.16
    sh.wire(pn, (xn, pn[1]), (xn, yf))
    R(sh, rf, '3.3k', sx, yf, r=90, side='below')
    sh.wire((xn, yf), sh.pin(rf, '1')); sh.wire(sh.pin(rf, '2'), (xo, yf))
    sh.wire(po, (xo, po[1]), (xo, yf))
    R(sh, rg, '1k', xn, yf + 6.35); sh.wire((xn, yf), sh.pin(rg, '1'))
    C(sh, cg, '47n', xn, yf + 13.97, fp=FP_C06); sh.wire(sh.pin(rg, '2'), sh.pin(cg, '1'))
    sh.power('GND', xn, yf + 17.78)
    return pp, (xo, po[1])


# ---------------------------------------------------------------- RX sheet
def rx_sheet():
    sh = Sheet('RX_Chain', 'rx.kicad_sch', 'A3', 'RX chain: BPW34S, TIA, 3x gain, anti-alias, MS9280 ADC',
               'Sim: sim/rx_*.cir; 374 kohm to ADC, 7.5 kHz - 6.3 MHz; ADC 1 Vpp centred on VMID')
    # ---- photodiode bias: VBUS -> R50 1k -> VPD (10u || 100n) -> D5 cathode
    yd = 83.82
    sh.power('VBUS', 30.48, yd)
    R(sh, 'R50', '1k', 38.1, yd, r=90)
    sh.wire((30.48, yd), sh.pin('R50', '1'))
    cap_to_rail(sh, 'C60', '10u 25V', 45.72, yd, fp=FP_C08)
    cap_to_rail(sh, 'C61', '100n', 58.42, yd)
    sh.part('Sensor_Optical:BPW34-SMD', 'D5', 'BPW34S', 73.66, yd, fp='OptoDevice:Osram_BPW34S-SMD',
            lcsc=lcsc_for('D5', '', ''), ref_at=(-1.27, -6.985, 'center'), val_at=(-1.27, -5.08, 'center'))
    sh.wire(sh.pin('R50', '2'), sh.pin('D5', '1'))
    sh.label('VPD', 62.23, yd)
    # ---- TIA: U8A, Rf 4.7k || (10p + 22p in series = 6.9 pF), feedback drawn below
    pp, pn, po = opamp(sh, 'U8', 1, 96.52, 81.28)
    xn, xo = pn[0] - 2.54, po[0] + 2.54
    sh.wire(sh.pin('D5', '2'), pn)
    sh.label('TIA_IN', 77.47, yd)
    sh.wire((xn, pn[1]), (xn, 99.06))
    R(sh, 'R51', '4.7k', 96.52, 91.44, r=90)
    sh.wire((xn, 91.44), sh.pin('R51', '1')); sh.wire(sh.pin('R51', '2'), (xo, 91.44))
    C(sh, 'C62', '10p C0G', 92.71, 99.06, r=90, side='below')
    C(sh, 'C63', '22p C0G', 102.87, 99.06, r=90, side='below')
    sh.wire((xn, 99.06), sh.pin('C62', '1')); sh.wire(sh.pin('C62', '2'), sh.pin('C63', '1'))
    sh.wire(po, (xo, po[1]), (xo, 99.06))
    # + input from VREF_TIA divider (10k / 15k from 3V3A, 1 uF)
    sh.wire(pp, (83.82, pp[1]), (83.82, 63.5), (63.5, 63.5))
    R(sh, 'R52', '10k', 71.12, 59.69, side='left'); sh.power('+3.3VA', 71.12, 55.88)
    R(sh, 'R53', '15k', 71.12, 67.31); sh.power('GND', 71.12, 71.12)
    C(sh, 'C64', '1u', 63.5, 67.31, side='left'); sh.power('GND', 63.5, 71.12)
    sh.label('VREF_TIA', 72.39, 63.5)
    # ---- TIA_OUT: test pad, DC readout to PA0, AC coupling
    sh.wire((xo, po[1]), (123.19, po[1]))
    sh.label('TIA_OUT', 107.95, po[1])
    xd = 116.84
    sh.wire((xd, po[1]), (xd, 58.42))
    tp(sh, 'TP6', 'TIA_OUT', xd, 58.42)
    R(sh, 'R54', '1k', 124.46, 63.5, r=90)
    sh.wire((xd, 63.5), sh.pin('R54', '1'))
    sh.wire(sh.pin('R54', '2'), (143.51, 63.5))
    C(sh, 'C65', '100n', 133.35, 67.31); sh.power('GND', 133.35, 71.12)
    sh.hlabel('PD_DC', 143.51, 63.5, 0, 'output')
    C(sh, 'C66', '22n', 127.0, po[1], r=90, side='below')
    # G1_IN: 2.2k to VMID, into stage 1
    sh.wire(sh.pin('C66', '2'), (139.7, po[1]))
    sh.wire((134.62, po[1]), (134.62, 85.09))
    R(sh, 'R55', '2.2k', 134.62, 88.9, side='left')
    sh.wire(sh.pin('R55', '2'), (134.62, 95.25)); sh.label('VMID', 134.62, 95.25, 270)
    # ---- three x4.3 gain stages
    p1, o1 = gain_stage(sh, 'U8', 2, 147.32, 83.82, 'R56', 'R60', 'C67', 'G1')
    p2, o2 = gain_stage(sh, 'U9', 1, 190.5, 83.82, 'R57', 'R61', 'C68', 'G2')
    p3, o3 = gain_stage(sh, 'U9', 2, 233.68, 83.82, 'R58', 'R62', 'C69', 'G3')
    for (o, pnext, nm) in ((o1, p2, 'G1_OUT'), (o2, p3, 'G2_OUT')):
        xj = o[0] + 5.08
        sh.wire(o, (xj, o[1]), (xj, pnext[1]), pnext)
        sh.label(nm, xj + 1.27, pnext[1])
    # ---- anti-alias 51R + 330p, ADC input
    R(sh, 'R64', '51', o3[0] + 10.16, o3[1], r=90)
    sh.wire(o3, sh.pin('R64', '1'))
    ax = 261.62
    x4, y4 = 299.72, 104.14
    sh.part('ofdm_vlc:MS9280', 'U4', 'MS9280', x4, y4, fp='Package_SO:SSOP-28_5.3x10.2mm_P0.65mm',
            lcsc=lcsc_for('U4', '', ''), ref_at=(-12.7, -30.48, 'left'), val_at=(-12.7, 30.48, 'left'))
    ain = sh.pin('U4', '27')
    sh.wire(sh.pin('R64', '2'), ain)
    C(sh, 'C71', '330p C0G', ax, o3[1] + 3.81, fp=FP_C06, side='left'); sh.power('GND', ax, o3[1] + 7.62)
    tp(sh, 'TP7', 'ADC_IN', 269.24, o3[1])
    # ADC left pins
    e = sh.stub('U4', '20', 2.54); sh.power('GND', *e, r=270)
    for n in ('23', '21', '25'):
        pinlab_u(sh, 'U4', n, 'VMID')
    pinlab_u(sh, 'U4', '22', 'ADC_REFTF'); pinlab_u(sh, 'U4', '24', 'ADC_REFBF')
    vref, rsense = sh.pin('U4', '26'), sh.pin('U4', '18')
    sh.wire(vref, (vref[0] - 7.62, vref[1])); sh.label('ADC_VREF', vref[0] - 7.62, vref[1], 180)
    sh.wire(rsense, (rsense[0] - 2.54, rsense[1]), (rsense[0] - 2.54, vref[1]))
    # ADC right pins
    e = sh.stub('U4', '19', 2.54); sh.power('GND', *e, r=90)
    e = sh.stub('U4', '16', 2.54); sh.power('GND', *e, r=90)
    sh.nc(*sh.pin('U4', '13'))
    st = sh.pin('U4', '17')
    sh.wire(st, (st[0] + 20.32, st[1])); sh.hlabel('ADC_STBY', st[0] + 20.32, st[1], 0, 'input')
    R(sh, 'R67', '10k', st[0] + 15.24, st[1] - 3.81); sh.power('GND', st[0] + 15.24, st[1] - 7.62, r=180)
    for d in range(10):
        pinlab_u(sh, 'U4', str(3 + d), f'ADC_D{d}', True, shape='output')
    pinlab_u(sh, 'U4', '15', 'ADC_CLK', True, shape='input')
    e = sh.stub('U4', '28', 2.54); sh.power('+3.3VA', *e)
    e = sh.stub('U4', '2', 2.54); sh.power('+3V3', *e)
    gb = [sh.pin('U4', n) for n in ('1', '14')]
    for q in gb:
        sh.wire(q, (q[0], q[1] + 2.54))
    sh.wire((gb[0][0], gb[0][1] + 2.54), (gb[1][0], gb[1][1] + 2.54)); sh.power('GND', gb[0][0], gb[0][1] + 2.54)
    # ---- ADC reference decoupling (REFTF / REFBF / VREF)
    yt, yb = 177.8, 193.04
    sh.label('ADC_REFTF', 271.78, yt); sh.wire((271.78, yt), (304.8, yt))
    cap_to_rail(sh, 'C79', '100n', 281.94, yt)
    for ref, val, x, fp in (('C81', '100n', 294.64, FP_C04), ('C82', '10u', 304.8, FP_C06)):
        C(sh, ref, val, x, yt + 3.81, fp=fp); sh.wire(sh.pin(ref, '2'), (x, yb))
    sh.wire((294.64, yb), (320.04, yb)); sh.label('ADC_REFBF', 306.07, yb)
    C(sh, 'C80', '100n', 320.04, yb + 3.81); sh.power('GND', 320.04, yb + 7.62)
    sh.label('ADC_VREF', 337.82, yt); sh.wire((337.82, yt), (360.68, yt))
    cap_to_rail(sh, 'C77', '10u', 350.52, yt, fp=FP_C06)
    cap_to_rail(sh, 'C78', '100n', 360.68, yt)
    sh.text('MS9280 "middle" 1 Vpp mode: MODE = REFTS = REFBS = VMID,\nREFSENSE = VREF. Span 1.15-2.15 V.', 271.78, 210.82)
    # ---- VMID generator 1.65 V (2.2k / 2.2k, 10u + 100n)
    vx = 195.58
    R(sh, 'R65', '2.2k', vx, 173.99, side='left'); sh.power('+3.3VA', vx, 170.18)
    R(sh, 'R66', '2.2k', vx, 181.61, side='left'); sh.power('GND', vx, 185.42)
    sh.wire((vx, 177.8), (226.06, 177.8)); sh.label('VMID', 200.66, 177.8)
    cap_to_rail(sh, 'C72', '10u', 215.9, 177.8, fp=FP_C06)
    cap_to_rail(sh, 'C73', '100n', 226.06, 177.8)
    # ---- supplies: op-amp power units and decoupling
    for ref, x in (('U8', 50.8), ('U9', 76.2)):
        sh.part('Amplifier_Operational:OPA2356xxD', ref, 'OPA2365AIDR', x, 182.88, unit=3,
                fp='Package_SO:SOIC-8_3.9x4.9mm_P1.27mm', lcsc=lcsc_for(ref, '', ''),
                ref_at=(2.54, -1.27, 'left'), val_at=(2.54, 1.27, 'left'), hide_val=True)
        sh.power('+3.3VA', *sh.pin(ref, '8', 3)); sh.power('GND', *sh.pin(ref, '4', 3))
    decoupler(sh, 'C83', '100n', 99.06, 182.88, '+3.3VA')
    decoupler(sh, 'C84', '100n', 111.76, 182.88, '+3.3VA')
    decoupler(sh, 'C74', '100n', 129.54, 182.88, '+3.3VA')
    decoupler(sh, 'C75', '1u', 142.24, 182.88, '+3.3VA')
    decoupler(sh, 'C76', '100n', 154.94, 182.88, '+3V3')
    sh.text('C83/C84: U8/U9 supply. C74/C75: U4 AVDD. C76: U4 DRVDD.', 40.64, 195.58)
    notes(sh, 25.4, 220.98, 'Design notes', [
        'D5 BPW34S reverse biased ~3.0 V: cathode on VPD (VBUS filtered by R50/C60), anode on the TIA input at 1.98 V.',
        'TIA U8A: Rf 4.7k, Cf = C62 10p + C63 22p in series = 6.9 pF (no Basic C0G < 10 pF).',
        '  Sim: -3 dB 6.4-6.6 MHz, PM 58-64 deg for C_PD 25-40 pF. TIA_OUT = 1.98 V - Iph x 4.7k.',
        'Keep TIA_IN tiny: D5 anode, U8 pin 2, R51, C62 within a few mm, guarded by GND, away from LED driver/digital.',
        'PD_DC (to H750 PA0 via R54/C65): received light level for aiming, 0-400 uA range.',
        'AC path: C66 22n / R55 2.2k to VMID, then 3 x (1 + 3.3k/1k) = x4.3 stages, gain legs to GND via 47 nF.',
        '  Chain: 374 kohm photocurrent -> ADC, passband 7.5 kHz - 6.3 MHz, peaking <= 0.6 dB.',
        'Anti-alias R64 51R + C71 330p C0G (~9.5 MHz) into U4 AIN; ADC span 1 Vpp centred on VMID 1.65 V.',
        'U4 STBY = PE6 with R67 pull-down; THREE-STATE, CLAMP, CLAMPIN = GND; OTR unused.',
        'ADC D0-D9 -> DCMI D0-D9; ADC_CLK from TIM4_CH1 also clocks DCMI_PIXCLK (sheet MCU).',
    ])
    return sh


# ---------------------------------------------------------------- root sheet
USB_MCU = ['ULPI_CK', 'ULPI_D0', 'ULPI_D1', 'ULPI_D2', 'ULPI_D3', 'ULPI_D4', 'ULPI_D5', 'ULPI_D6', 'ULPI_D7',
           'ULPI_DIR', 'ULPI_NXT', 'ULPI_STP', 'USB_PHY_RST', 'MCO_24M', 'USB_CC1', 'USB_CC2']
MCU_TX = [f'DAC_D{i}' for i in range(8)] + ['DAC_CLK', 'DAC_SLEEP']
MCU_RX = [f'ADC_D{i}' for i in range(10)] + ['ADC_CLK', 'ADC_STBY', 'PD_DC']


def root_sheet(children):
    sh = Sheet('root', 'ofdm_vlc.kicad_sch', 'A3', 'OFDM VLC transceiver - top level',
               'USB 2.0 HS light SDR: host runs the DCO-OFDM modem; board streams DAC/ADC samples')
    shapes = {}
    for c in children:
        for l in c.hlabels:
            shapes[(c.name, l['name'])] = l['shape']
    flip = {'input': 'output', 'output': 'input'}
    sh.sheet_page = {c.name: i + 2 for i, c in enumerate(children)}
    y0 = 71.12
    usb = sh.sheet_symbol('USB_PHY', 'usb_phy.kicad_sch', 60.96, y0 - 10.16, 55.88, 63.5, uid('sheet', 'USB_PHY'))
    mcu = sh.sheet_symbol('MCU', 'mcu.kicad_sch', 167.64, y0 - 10.16, 60.96, 106.68, uid('sheet', 'MCU'))
    tx = sh.sheet_symbol('TX_Chain', 'tx.kicad_sch', 287.02, y0 - 10.16, 60.96, 35.56, uid('sheet', 'TX_Chain'))
    yrx = y0 + 15 * 2.54
    rx = sh.sheet_symbol('RX_Chain', 'rx.kicad_sch', 287.02, yrx - 5.08, 60.96, 40.64, uid('sheet', 'RX_Chain'))
    pw = sh.sheet_symbol('Power', 'power.kicad_sch', 60.96, 152.4, 55.88, 25.4, uid('sheet', 'Power'))
    for i, n in enumerate(USB_MCU):
        y = y0 + i * 2.54
        a = sh.sheet_pin(usb, n, 'right', y, shapes[('USB_PHY', n)])
        b = sh.sheet_pin(mcu, n, 'left', y, shapes[('MCU', n)])
        sh.wire(a, b)
    for i, n in enumerate(MCU_TX):
        y = y0 + i * 2.54
        a = sh.sheet_pin(mcu, n, 'right', y, shapes[('MCU', n)])
        b = sh.sheet_pin(tx, n, 'left', y, shapes[('TX_Chain', n)])
        sh.wire(a, b)
    for i, n in enumerate(MCU_RX):
        y = yrx + i * 2.54
        a = sh.sheet_pin(mcu, n, 'right', y, shapes[('MCU', n)])
        b = sh.sheet_pin(rx, n, 'left', y, shapes[('RX_Chain', n)])
        sh.wire(a, b)
    # sanity: every hierarchical label has a sheet pin and vice versa
    for c, symb in ((children_by(children, 'USB_PHY'), usb), (children_by(children, 'MCU'), mcu),
                    (children_by(children, 'TX_Chain'), tx), (children_by(children, 'RX_Chain'), rx),
                    (children_by(children, 'Power'), pw)):
        hl = {l['name'] for l in c.hlabels}
        sp = {p['name'] for p in symb['pins']}
        assert hl == sp, (c.name, hl ^ sp)
    notes(sh, 60.96, 200.66, 'ofdm_vlc transceiver (rev A) - block overview', [
        'Two identical boards form a one-way visible-light link; the host computer runs the whole DCO-OFDM modem',
        'and streams real samples over USB 2.0 HS (USB3300 ULPI PHY + STM32H750 OTG_HS).',
        'TX: H750 GPIO PD0-PD7 + TIM1 clock -> MS9708 8-bit DAC -> 7 MHz LC filter -> OPA2365 + 4x MMBT2222A -> 4 red LEDs.',
        'RX: BPW34S -> OPA2365 TIA (4.7k) -> 3 gain stages (x80) -> MS9280 10-bit ADC -> H750 DCMI (TIM4 pixel clock).',
        'Power: VBUS 5 V; U6 3V3 digital, U7 3V3A analog; LEDs straight from VBUS. ~565 mA average.',
        'Power rails (VBUS, +3V3, +3.3VA, GND) use power symbols on every sheet; all signals between sheets',
        'are hierarchical labels wired through the sheet pins on this page.',
        'Design notes: docs/design_notes.md. Pin map: docs/pinout.md. Simulations: sim/.',
    ])
    return sh


def children_by(children, name):
    return [c for c in children if c.name == name][0]


SHEETS = [power_sheet, usb_sheet, mcu_sheet, tx_sheet, rx_sheet]


def main():
    out = os.path.join(os.path.dirname(__file__), '..', '..')
    root_uuid = uid('root')
    built = [f() for f in SHEETS]
    order = ['Power', 'USB_PHY', 'MCU', 'TX_Chain', 'RX_Chain']
    built.sort(key=lambda s: order.index(s.name))
    root = root_sheet(built)
    root.path = 'root'
    pages = {c.name: str(i + 2) for i, c in enumerate(built)}
    open(os.path.join(out, root.file), 'w').write(root.to_text(root_uuid, root_uuid, pages))
    for sh in [root] + built:
        if sh is not root:
            sh.path = 'child'
            open(os.path.join(out, sh.file), 'w').write(sh.to_text(root_uuid, uid('sheet', sh.name)))
        probs = sh.check()
        print(f'{sh.name}: {len(sh.syms)} symbols, {len(sh.wires)} wires, {len(probs)} layout problems')
        for p in probs:
            print('   ', p)
    return built


if __name__ == '__main__':
    main()
