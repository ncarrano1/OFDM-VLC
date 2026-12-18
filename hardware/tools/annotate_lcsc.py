"""Add/refresh the "LCSC" property on every schematic symbol from a value+footprint map,
mark DNP parts, and keep test points / mounting holes out of the BOM.
Run from hardware/: python3 tools/annotate_lcsc.py"""
import re, glob

BY_REF = {  # parts identified by reference
    'U1': 'C404010', 'U2': 'C108383', 'U3': 'C1509022', 'U4': 'C1509021',
    'U5': 'C130011', 'U8': 'C130011', 'U9': 'C130011', 'U6': 'C6186', 'U7': 'C6186',
    'Y1': 'C164058', 'J1': 'C165948', 'J2': 'C2935458', 'L1': 'C1046',
    'FB1': 'C14709', 'FB2': 'C14709', 'D1': 'C7500163', 'D2': 'C7500163', 'D3': 'C7500163', 'D4': 'C7500163',
    'D5': 'C2900590', 'D7': 'C2286', 'D8': 'C2286',
    'Q1': 'C8512', 'Q2': 'C8512', 'Q3': 'C8512', 'Q4': 'C8512',
}
DNP = {'D6'}  # USBLC6-2SC6 footprint only
BY_VALUE = {  # (value, footprint suffix) -> LCSC (all JLCPCB Basic)
    ('1k', 'R_0603'): 'C21190', ('10k', 'R_0603'): 'C25804', ('2.2k', 'R_0603'): 'C4190',
    ('3.3k', 'R_0603'): 'C22978', ('4.7k', 'R_0603'): 'C23162', ('5.1k', 'R_0603'): 'C23186',
    ('8.2k', 'R_0603'): 'C25981', ('12k 1%', 'R_0603'): 'C22790', ('15k', 'R_0603'): 'C22809',
    ('18k', 'R_0603'): 'C25810', ('22', 'R_0603'): 'C23345', ('33', 'R_0603'): 'C23140',
    ('10', 'R_0603'): 'C22859', ('51', 'R_0603'): 'C23197', ('220', 'R_0603'): 'C22962',
    ('820', 'R_0603'): 'C23253', ('1M', 'R_0603'): 'C22935',
    ('100n', 'C_0402'): 'C1525', ('1u', 'C_0402'): 'C52923', ('2.2u', 'C_0402'): 'C12530',
    ('4.7n', 'C_0402'): 'C1538', ('22n', 'C_0402'): 'C1532', ('220n', 'C_0402'): 'C16772',
    ('18p', 'C_0402'): 'C1549', ('22p C0G', 'C_0402'): 'C1555', ('10p C0G', 'C_0402'): 'C32949',
    ('100p C0G', 'C_0402'): 'C1546',
    ('22u', 'C_0603'): 'C59461', ('4.7u', 'C_0603'): 'C19666', ('10u', 'C_0603'): 'C19702',
    ('47n', 'C_0603'): 'C1622', ('330p C0G', 'C_0603'): 'C1664',
    ('10u', 'C_0805'): 'C15850', ('10u 25V', 'C_0805'): 'C15850', ('22u 25V', 'C_0805'): 'C45783',
}

def block(t, i):
    d = 0
    for k in range(i, len(t)):
        if t[k] == '(':
            d += 1
        elif t[k] == ')':
            d -= 1
            if d == 0:
                return t[i:k + 1]

def prop(sym, name):
    m = re.search(r'\(property "' + re.escape(name) + r'" "([^"]*)"', sym)
    return m.group(1) if m else None

missing, done = [], 0
for path in sorted(glob.glob('*.kicad_sch')):
    s = open(path).read()
    out, pos = [], 0
    for m in re.finditer(r'\(symbol\s*\(lib_id "([^"]+)"', s):
        i = m.start()
        sym = block(s, i)
        ref, val, fp = prop(sym, 'Reference'), prop(sym, 'Value'), prop(sym, 'Footprint') or ''
        new = sym
        if ref.startswith('#'):
            continue
        if ref.startswith(('TP', 'H')):
            new = re.sub(r'\(in_bom yes\)', '(in_bom no)', new, count=1)
            new = re.sub(r'\(in_pos_files yes\)', '(in_pos_files no)', new, count=1)
        else:
            lcsc = BY_REF.get(ref)
            if lcsc is None:
                for (v, f), c in BY_VALUE.items():
                    if v == val and f in fp:
                        lcsc = c
            if ref in DNP:
                lcsc = ''
                new = re.sub(r'\(dnp no\)', '(dnp yes)', new, count=1)
            if lcsc is None:
                missing.append((path, ref, val, fp))
            else:
                new = re.sub(r'\(property "LCSC" "[^"]*"', '(property "LCSC" "' + lcsc + '"', new)
                if prop(new, 'LCSC') is None:
                    ds = re.search(r'\n[ \t]*\(property "Datasheet" "[^"]*".*?\n[ \t]*\)', new, re.S)
                    lp = ds.group(0).replace('(property "Datasheet" "' + (prop(new, 'Datasheet') or '') + '"',
                                             '(property "LCSC" "' + lcsc + '"', 1)
                    if '(hide yes)' not in lp:
                        lp = lp.replace('(effects', '(hide yes)\n\t\t\t(effects', 1)
                    new = new.replace(ds.group(0), ds.group(0) + lp, 1)
                done += 1
        if new != sym:
            out.append(s[pos:i]); out.append(new); pos = i + len(sym)
    out.append(s[pos:])
    open(path, 'w').write(''.join(out))
print(f'LCSC set on {done} symbol instances')
print('missing:', missing if missing else 'none')
