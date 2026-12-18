"""Board construction helpers for ofdm_vlc (run with KiCad's bundled python, which provides pcbnew).
Builds the board from the schematic netlist so footprints, nets, values, LCSC fields and schematic
links always match the schematic."""
import os, sys, math
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
HW = os.path.abspath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(HW, 'tools'))
from netcheck import parse, find, val

FPDIR = '/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints/'
PRJ_FP = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'ofdm_vlc.pretty')  # project footprints
MM = pcbnew.FromMM
OX, OY = 100.0, 100.0          # board origin on the KiCad canvas (mm)
W, H = 60.0, 50.0               # board size (mm)


# footprints whose KiCad-library 3D model does not exist: use the project's dimensional STEP models (stepgen.py)
LOCAL_MODELS = {
    'LED_PLCC_2835': '${KIPRJMOD}/ofdm_vlc.3dshapes/LED_PLCC_2835.step',
    'Osram_BPW34S-SMD': '${KIPRJMOD}/ofdm_vlc.3dshapes/Osram_BPW34S-SMD.step',
    'USB_C_Receptacle_HRO_TYPE-C-31-M-12': '${KIPRJMOD}/ofdm_vlc.3dshapes/USB_C_Receptacle_HRO_TYPE-C-31-M-12.step',
}


def set_local_model(m):
    name = str(m.GetFPID().GetUniStringLibItemName())
    if name in LOCAL_MODELS:
        for mod in m.Models():
            mod.m_Filename = LOCAL_MODELS[name]


def P(x, y):
    """Board-relative mm -> KiCad VECTOR2I."""
    return pcbnew.VECTOR2I(MM(OX + x), MM(OY + y))


def load_netlist(path):
    root = parse(open(path).read())
    comps = []
    for c in find(find(root, 'components')[0], 'comp'):
        props = {val(p, 'name'): val(p, 'value') for p in find(c, 'property')}
        sp = find(c, 'sheetpath')[0]
        comps.append(dict(ref=val(c, 'ref'), value=val(c, 'value'), fp=val(c, 'footprint'),
                          lcsc=props.get('LCSC'), dnp='dnp' in props, exclude_bom='exclude_from_bom' in props,
                          tstamps=val(sp, 'tstamps'), tstamp=val(c, 'tstamps')))
    pinnet = {}
    for n in find(find(root, 'nets')[0], 'net'):
        name = val(n, 'name')
        for x in find(n, 'node'):
            pinnet[(val(x, 'ref'), val(x, 'pin'))] = name
    return comps, pinnet


def build(netlist, placement, out_path):
    comps, pinnet = load_netlist(netlist)
    board = pcbnew.BOARD()
    board.SetCopperLayerCount(4)
    board.SetLayerName(pcbnew.In1_Cu, 'In1.Cu')
    board.SetLayerName(pcbnew.In2_Cu, 'In2.Cu')
    board.SetLayerType(pcbnew.In1_Cu, pcbnew.LT_POWER)
    board.SetLayerType(pcbnew.In2_Cu, pcbnew.LT_POWER)
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(MM(1.6))
    nets = {}
    for name in sorted(set(pinnet.values())):
        ni = pcbnew.NETINFO_ITEM(board, name)
        board.Add(ni)
        nets[name] = ni
    fps = {}
    for c in comps:
        lib, name = c['fp'].split(':')
        m = pcbnew.FootprintLoad((PRJ_FP if lib == 'ofdm_vlc' else FPDIR + lib + '.pretty'), name)
        m.SetReference(c['ref'])
        m.SetValue(c['value'])
        m.SetFPID(pcbnew.LIB_ID(lib, name))
        set_local_model(m)
        if c['lcsc'] is not None:
            m.SetField('LCSC', c['lcsc'])
            f = m.GetField('LCSC')
            if f:
                f.SetVisible(False)
        m.SetPath(pcbnew.KIID_PATH(c['tstamps'] + c['tstamp']))
        if c['dnp']:
            m.SetDNP(True)
        if c['ref'].startswith(('TP', 'H')):
            m.SetExcludedFromBOM(True)
            m.SetExcludedFromPosFiles(True)
        for pad in m.Pads():
            num = pad.GetNumber()
            if not num:
                continue
            net = pinnet.get((c['ref'], num))
            if net:
                pad.SetNet(nets[net])
        board.Add(m)
        fps[c['ref']] = m
    place(board, fps, placement)
    outline(board)
    return board, fps, nets


def place(board, fps, placement):
    for ref, (x, y, rot) in placement.items():
        m = fps[ref]
        m.SetPosition(P(x, y))
        m.SetOrientationDegrees(rot)


def outline(board, r=2.0):
    """Rectangle W x H with r mm corner radius on Edge.Cuts."""
    def seg(a, b):
        s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        s.SetLayer(pcbnew.Edge_Cuts); s.SetWidth(MM(0.1))
        s.SetStart(P(*a)); s.SetEnd(P(*b)); board.Add(s)

    def arc(c, start, mid, end):
        s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_ARC)
        s.SetLayer(pcbnew.Edge_Cuts); s.SetWidth(MM(0.1))
        s.SetArcGeometry(P(*start), P(*mid), P(*end)); board.Add(s)
    k = r * (1 - 1 / math.sqrt(2))
    seg((r, 0), (W - r, 0)); seg((W, r), (W, H - r)); seg((W - r, H), (r, H)); seg((0, H - r), (0, r))
    arc((W - r, r), (W - r, 0), (W - k, k), (W, r))
    arc((W - r, H - r), (W, H - r), (W - k, H - k), (W - r, H))
    arc((r, H - r), (r, H), (k, H - k), (0, H - r))
    arc((r, r), (0, r), (k, k), (r, 0))


def pad_xy(pad):
    p = pad.GetPosition()
    return (pcbnew.ToMM(p.x) - OX, pcbnew.ToMM(p.y) - OY)


def courtyard(m):
    """Board-relative (x0, y0, x1, y1) of the front courtyard (or bbox)."""
    cy = m.GetCourtyard(pcbnew.F_CrtYd)
    bb = cy.BBox() if cy.OutlineCount() else m.GetBoundingBox(False)
    return (pcbnew.ToMM(bb.GetX()) - OX, pcbnew.ToMM(bb.GetY()) - OY,
            pcbnew.ToMM(bb.GetX() + bb.GetWidth()) - OX, pcbnew.ToMM(bb.GetY() + bb.GetHeight()) - OY)
