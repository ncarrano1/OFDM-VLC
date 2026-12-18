"""Build hardware/ofdm_vlc.kicad_sym: project symbols derived from KiCad stock symbols.
- MS9708 (Ruimeng, 8-bit TxDAC, TSSOP-28): AD9708AR body + NC pins 9-14, 25 (datasheet: tie NC to GND).
- MS9280 (Ruimeng, 10-bit 35 MSPS ADC, SSOP-28): AD9280ARS body with D0..D9 on pins 3..12.
Run: python3 hardware/tools/make_symlib.py"""
import re, os
LIB = '/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols/'

def block(text, start):
    depth = 0
    for k in range(start, len(text)):
        if text[k] == '(':
            depth += 1
        elif text[k] == ')':
            depth -= 1
            if depth == 0:
                return text[start:k + 1]
    raise ValueError

def get_symbol(lib, name):
    s = open(LIB + lib).read()
    i = s.find(f'\n\t(symbol "{name}"') + 2
    return block(s, i)

def pins_of(sym):
    out = []
    for m in re.finditer(r'\(pin ', sym):
        b = block(sym, m.start())
        num = re.search(r'\(number "([^"]+)"', b).group(1)
        out.append((m.start(), b, num))
    return out

def pin_text(ptype, x, y, ang, name, num):
    return f'''(pin {ptype} line
				(at {x} {y} {ang})
				(length 3.81)
				(name "{name}"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
				(number "{num}"
					(effects
						(font
							(size 1.27 1.27)
						)
					)
				)
			)'''

def set_prop(sym, prop, value):
    return re.sub(r'(\(property "' + prop + r'" )"[^"]*"', lambda m: m.group(1) + '"' + value + '"', sym, count=1)

# ---------------- MS9708 ----------------
s = get_symbol('Video.kicad_sym', 'AD9708AR').replace('"AD9708AR', '"MS9708')
s = set_prop(s, 'Value', 'MS9708')
s = set_prop(s, 'Footprint', 'Package_SO:TSSOP-28_4.4x9.7mm_P0.65mm')
s = set_prop(s, 'Datasheet', 'https://www.lcsc.com/datasheet/C1509022.pdf')
s = set_prop(s, 'Description', 'Ruimeng MS9708 8-bit 125 MSPS current-output DAC, TSSOP-28 (AD9708 pin-compatible). NC pins must be grounded.')
used = {(round(float(m.group(1)), 2), round(float(m.group(2)), 2)) for m in re.finditer(r'\(pin \w+ \w+\s*\(at ([-\d.]+) ([-\d.]+)', s)}
# NC pins along the bottom edge, pointing up (angle 90), skipping occupied x positions
xs = [x for x in (-12.7, -10.16, -7.62, -5.08, 7.62, 10.16, 12.7) if (x, -22.86) not in used]
new = '\n\t\t\t'.join(pin_text('passive', x, -22.86, 90, 'NC', n) for x, n in zip(xs, ['9', '10', '11', '12', '13', '14', '25']))
assert len(xs) >= 7, xs
u = s.find('(symbol "MS9708_1_1"')
ub = block(s, u)
k = u + len(ub) - 1  # closing paren of the _1_1 unit block
s = s[:k] + '\t' + new + '\n\t\t' + s[k:]
ms9708 = s

# ---------------- MS9280 ----------------
s = get_symbol('Analog_ADC.kicad_sym', 'AD9280ARS').replace('"AD9280ARS', '"MS9280')
s = set_prop(s, 'Value', 'MS9280')
s = set_prop(s, 'Datasheet', 'https://www.lcsc.com/datasheet/C1509021.pdf')
s = set_prop(s, 'Description', 'Ruimeng MS9280 10-bit 35 MSPS ADC, SSOP-28 (AD9280 pin-compatible, D0..D9 on pins 3..12)')
for start, b, num in sorted(pins_of(s), key=lambda t: -t[0]):
    n = int(num)
    if 3 <= n <= 12:
        y = round(-17.78 + (n - 3) * 2.54, 2)
        s = s[:start] + pin_text('output', 17.78, y, 180, f'D{n-3}', num) + s[start + len(b):]
ms9280 = s


# ---------------- USB3300-EZK (pin-type fix) ----------------
# Stock symbol marks VDD1.8 pins 15 and 26 both power_out; the datasheet requires them tied together,
# which ERC flags as output-to-output. Pin 15 becomes power_in. REG_EN (31) is a strap input tied to 3V3.
# VBUS (4) is an analog sense input (via R5), not a supply: passive.
s = get_symbol('Interface_USB.kicad_sym', 'USB3300-EZK')
for start, b, num in sorted(pins_of(s), key=lambda t: -t[0]):
    if num == '15':
        s = s[:start] + b.replace('(pin power_out', '(pin power_in', 1) + s[start + len(b):]
    if num == '31':
        s = s[:start] + b.replace('(pin bidirectional', '(pin input', 1) + s[start + len(b):]
    if num == '4':
        s = s[:start] + b.replace('(pin power_in', '(pin passive', 1) + s[start + len(b):]
usb3300 = s

hdr = '(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "ofdm_vlc_make_symlib")\n\t(generator_version "10.0")\n'
out = hdr + '\t' + ms9708 + '\n\t' + ms9280 + '\n\t' + usb3300 + '\n)\n'
path = os.path.join(os.path.dirname(__file__), '..', 'ofdm_vlc.kicad_sym')
open(path, 'w').write(out)
for name, sym in (('MS9708', ms9708), ('MS9280', ms9280), ('USB3300-EZK', usb3300)):
    print(name, sorted(((int(n), re.search(r'\(name "([^"]*)"', b).group(1)) for _, b, n in pins_of(sym))))
