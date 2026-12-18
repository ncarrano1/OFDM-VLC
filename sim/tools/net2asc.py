"""Turn a flat SPICE netlist (R, C, L, D, Q, V, I, X-opamp) into an LTspice .asc schematic.
Parts are placed on a grid and joined by net labels (FLAG) on every pin, so the schematic is
electrically identical to the netlist. Directives (.model/.include/.ac/...) become SPICE text.
Usage: python3 tools/net2asc.py in.cir out.asc"""
import sys, re

# symbol name -> (pin offsets in R0 orientation, in SPICE node order)
SYM = {
    'R': ('res', [(16, 16), (16, 96)]),
    'C': ('cap', [(16, 0), (16, 64)]),
    'L': ('ind', [(16, 16), (16, 96)]),
    'D': ('diode', [(16, 0), (16, 64)]),
    'Q': ('npn', [(64, 0), (0, 48), (64, 96)]),
    'V': ('voltage', [(0, 16), (0, 96)]),
    'I': ('current', [(0, 0), (0, 80)]),
    'X': ('OpAmps\\opamp2', [(-32, 80), (-32, 48), (0, 32), (0, 96), (32, 64)]),
}
NPIN = {k: len(v[1]) for k, v in SYM.items()}

def main(src, dst):
    lines = [l.rstrip() for l in open(src)]
    # join continuation lines
    joined = []
    for l in lines:
        if l.startswith('+') and joined:
            joined[-1] += ' ' + l[1:].strip()
        else:
            joined.append(l)
    title = joined[0].lstrip('* ').strip() if joined and joined[0].startswith('*') else ''
    parts, directives, comments = [], [], []
    for l in joined[1:]:
        if not l.strip():
            continue
        if l.startswith('*'):
            comments.append(l[1:].strip()); continue
        if l.startswith('.'):
            if l.lower().startswith('.end') and l.lower().strip() == '.end':
                continue
            directives.append(l); continue
        tok = l.split()
        kind = tok[0][0].upper()
        if kind not in SYM:
            raise SystemExit(f'unsupported element: {l}')
        n = NPIN[kind]
        nodes = tok[1:1 + n]
        rest = tok[1 + n:]
        if kind == 'X':
            value, extra = rest[0], ' '.join(rest[1:])
        elif kind in 'VI':
            value, extra = ' '.join(rest), ''
        else:
            value = rest[0] if rest else ''
            extra = ' '.join(rest[1:])
        parts.append((tok[0], kind, nodes, value, extra))

    out = ['Version 4', 'SHEET 1 2400 1600']
    cols, dx, dy, x0, y0 = 8, 224, 224, 96, 160
    for i, (name, kind, nodes, value, extra) in enumerate(parts):
        cx = x0 + (i % cols) * dx + (48 if kind == 'X' else 0)
        cy = y0 + (i // cols) * dy
        sym, pins = SYM[kind]
        for (px, py), net in zip(pins, nodes):
            out.append(f'FLAG {cx + px} {cy + py} {net}')
        out.append(f'SYMBOL {sym} {cx} {cy} R0')
        out.append(f'SYMATTR InstName {name}')
        out.append(f'SYMATTR Value {value}')
        if extra:
            out.append(f'SYMATTR SpiceLine {extra}')
    ytext = y0 + ((len(parts) + cols - 1) // cols) * dy + 32
    if title:
        out.append(f'TEXT {x0} {y0 - 96} Left 2 ;{title}')
    for j, c in enumerate(comments):
        out.append(f'TEXT {x0} {ytext + 32 * j} Left 1 ;{c}')
    ytext += 32 * len(comments) + 32
    for j, d in enumerate(directives):
        out.append(f'TEXT {x0} {ytext + 40 * j} Left 2 !{d}')
    open(dst, 'w').write('\n'.join(out) + '\n')
    print(f'{dst}: {len(parts)} parts, {len(directives)} directives')

if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
