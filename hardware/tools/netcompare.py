"""Compare two KiCad netlists by connectivity (net names ignored) and by part attributes.
2-pin passives (R, C, L, FB) may be drawn either way round: their pin numbers are not compared.
Usage: python3 tools/netcompare.py golden.net new.net"""
import sys
sys.path.insert(0, __file__.rsplit('/', 1)[0])
from netcheck import parse, find, val
from collections import Counter
import re


def is_passive(ref):
    return re.match(r'^(R|C|L|FB)\d+$', ref) is not None


def load(path):
    root = parse(open(path).read())
    comps = {}
    for c in find(find(root, 'components')[0], 'comp'):
        ref = val(c, 'ref')
        props = {}
        for p in find(c, 'property'):
            props[val(p, 'name')] = val(p, 'value')
        fields = {}
        for f in find(find(c, 'fields')[0], 'field') if find(c, 'fields') else []:
            fields[f[1][1] if isinstance(f[1], list) else ''] = f[-1] if len(f) > 2 else ''
        comps[ref] = (val(c, 'value'), val(c, 'footprint'), props.get('LCSC', fields.get('LCSC')),
                      'dnp' in props)
    nets = set()
    named = {}
    for n in find(find(root, 'nets')[0], 'net'):
        raw = [(val(x, 'ref'), val(x, 'pin')) for x in find(n, 'node')]
        if len(raw) < 2:
            continue
        # 2-pin passives are orientation-free: replace their pin number by '*', keep multiplicity
        nodes = frozenset(Counter((r, '*' if is_passive(r) else p) for r, p in raw).items())
        nets.add(nodes)
        named[nodes] = val(n, 'name')
    return comps, nets, named


gc, gn, gnames = load(sys.argv[1])
nc, nn, nnames = load(sys.argv[2])
ok = True
for ref in sorted(set(gc) | set(nc)):
    if gc.get(ref) != nc.get(ref):
        ok = False
        print('PART', ref, 'golden', gc.get(ref), 'new', nc.get(ref))
for n in sorted(gn - nn, key=lambda s: gnames[s]):
    ok = False
    print('MISSING net', gnames[n], sorted(k for k, _ in n))
for n in sorted(nn - gn, key=lambda s: nnames[s]):
    ok = False
    print('EXTRA   net', nnames[n], sorted(k for k, _ in n))
print('IDENTICAL connectivity and parts' if ok else 'DIFFERENT')
