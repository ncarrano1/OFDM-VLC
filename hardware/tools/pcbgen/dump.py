"""Dump board geometry to JSON for render.py (run with KiCad's python).  dump.py board.kicad_pcb out.json"""
import sys, json
import pcbnew

OX, OY = 100.0, 100.0
mm = pcbnew.ToMM


def xy(v):
    return (mm(v.x) - OX, mm(v.y) - OY)


def poly(shape_poly_set):
    out = []
    for i in range(shape_poly_set.OutlineCount()):
        o = shape_poly_set.Outline(i)
        out.append([xy(o.CPoint(k)) for k in range(o.PointCount())])
    return out


def main(src, dst):
    b = pcbnew.LoadBoard(src)
    d = {'fps': [], 'tracks': [], 'vias': [], 'zones': []}
    for m in b.GetFootprints():
        cy = m.GetCourtyard(pcbnew.F_CrtYd)
        pads = []
        for p in m.Pads():
            sp = pcbnew.SHAPE_POLY_SET()
            p.TransformShapeToPolygon(sp, pcbnew.F_Cu, 0, 5000, pcbnew.ERROR_INSIDE)
            pads.append({'num': p.GetNumber(), 'net': p.GetNetname(), 'poly': poly(sp),
                         'pos': xy(p.GetPosition()), 'pth': p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH,
                         'npth': p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH,
                         'drill': mm(p.GetDrillSizeX()) if p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH) else 0.0})
        d['fps'].append({'ref': m.GetReference(), 'val': m.GetValue(), 'pos': xy(m.GetPosition()),
                         'rot': m.GetOrientationDegrees(), 'court': poly(cy), 'pads': pads})
    for t in b.GetTracks():
        if t.GetClass() == 'PCB_VIA':
            d['vias'].append({'pos': xy(t.GetPosition()), 'd': mm(t.GetWidth(pcbnew.F_Cu)), 'net': t.GetNetname(),
                              'locked': t.IsLocked()})
        else:
            d['tracks'].append({'a': xy(t.GetStart()), 'b': xy(t.GetEnd()), 'w': mm(t.GetWidth()),
                                'layer': b.GetLayerName(t.GetLayer()), 'net': t.GetNetname(), 'locked': t.IsLocked()})
    for z in b.Zones():
        for lay in z.GetLayerSet().Seq():
            fp = z.GetFilledPolysList(lay)
            d['zones'].append({'net': z.GetNetname(), 'layer': b.GetLayerName(lay), 'fill': poly(fp),
                               'outline': poly(z.Outline())})
    json.dump(d, open(dst, 'w'))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
