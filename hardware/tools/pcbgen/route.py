"""Stage 3: autoroute the remaining nets with Freerouting on F.Cu/B.Cu (In1/In2 are planes).
  route.py export <board> <dsn>     (KiCad python)  export DSN, ULPI routed at 0.25 mm (widened later)
  route.py import <board> <ses>     (KiCad python)  import the Freerouting session
The Freerouting run itself is:  java -jar freerouting.jar -de x.dsn -do x.ses -mp N"""
import sys, re
import pcbnew

ROUTE_WIDTH = {'ULPI50': 250}


def export(board, dsn):
    b = pcbnew.LoadBoard(board)
    assert pcbnew.ExportSpecctraDSN(b, dsn)
    s = open(dsn).read()
    # router-only keepout: no top-layer tracks inside the U1 pin ring (keeps the core GND pour whole)
    m = b.FindFootprintByReference('U1')
    cx, cy = pcbnew.ToMM(m.GetPosition().x) * 1000, pcbnew.ToMM(m.GetPosition().y) * 1000
    k = 6300
    poly = ' '.join(f'{x:.0f} {-y:.0f}' for x, y in ((cx - k, cy - k), (cx + k, cy - k), (cx + k, cy + k), (cx - k, cy + k), (cx - k, cy - k)))
    s = s.replace('    (via ', f'    (wire_keepout "U1core" (polygon F.Cu 0  {poly}))\n    (via ', 1)
    # strip top/bottom pours: Freerouting would treat a full-board GND pour as a copper obstacle
    s = re.sub(r'\(plane \S+ \(polygon (?:F|B)\.Cu [^()]*\)\)\s*', '', s, flags=re.S)
    for cls, w in ROUTE_WIDTH.items():
        s = re.sub(r'(\(class %s .*?\(width )\d+' % cls, lambda m: m.group(1) + str(w), s, flags=re.S)
    open(dsn, 'w').write(s)


def imp(board, ses):
    b = pcbnew.LoadBoard(board)
    assert pcbnew.ImportSpecctraSES(b, ses)
    b.Save(board)


if __name__ == '__main__':
    {'export': export, 'import': imp}[sys.argv[1]](sys.argv[2], sys.argv[3])
