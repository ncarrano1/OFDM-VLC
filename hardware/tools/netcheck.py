"""Parse a KiCad netlist (kicad-cli sch export netlist) and report nets with < 2 nodes,
plus per-component pin counts. Usage: python3 tools/netcheck.py file.net"""
import re, sys
def parse(t):
    tok = re.findall(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+', t)
    stack = [[]]
    for x in tok:
        if x == '(':
            stack.append([])
        elif x == ')':
            v = stack.pop(); stack[-1].append(v)
        else:
            stack[-1].append(x.strip('"'))
    return stack[0][0]
def find(node, key):
    return [c for c in node if isinstance(c, list) and c and c[0] == key]
def val(node, key):
    r = find(node, key)
    return r[0][1] if r else None
if __name__ == '__main__':
    root = parse(open(sys.argv[1]).read())
    comps = find(find(root, 'components')[0], 'comp')
    nets = find(find(root, 'nets')[0], 'net')
    print(f'{len(comps)} components, {len(nets)} nets')
    bad = []
    for n in nets:
        nodes = [(val(x, 'ref'), val(x, 'pin')) for x in find(n, 'node')]
        if len(nodes) < 2:
            bad.append((val(n, 'name'), nodes))
    print('nets with < 2 nodes:', bad if bad else 'none')
    if len(sys.argv) > 2:
        for n in nets:
            name = val(n, 'name')
            if any(k in name for k in sys.argv[2].split(',')):
                print(name, [(val(x, 'ref'), val(x, 'pin')) for x in find(n, 'node')])
