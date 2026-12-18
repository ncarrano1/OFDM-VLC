"""Shared geometry helpers for the pcbgen routing stages (KiCad python)."""
import math
import pcbnew

MM = pcbnew.FromMM
TO = pcbnew.ToMM
OX, OY = 100.0, 100.0
W, H = 60.0, 50.0
F_Cu, B_Cu, In1, In2 = pcbnew.F_Cu, pcbnew.B_Cu, pcbnew.In1_Cu, pcbnew.In2_Cu


def V(x, y):
    return pcbnew.VECTOR2I(MM(OX + x), MM(OY + y))


def P(v):
    return (TO(v.x) - OX, TO(v.y) - OY)


class Board:
    def __init__(self, path):
        self.fname = path
        self.b = pcbnew.LoadBoard(path)
        pass
        self.fp = {m.GetReference(): m for m in self.b.GetFootprints()}
        self.keepouts = []          # (x0, y0, x1, y1) rectangles where fan-out vias may not go

    # ------------------------------------------------------------ access
    def pad(self, ref, num):
        for p in self.fp[ref].Pads():
            if p.GetNumber() == num:
                return p
        raise KeyError(f'{ref}.{num}')

    def pxy(self, ref, num):
        return P(self.pad(ref, num).GetPosition())

    def net(self, name):
        return self.b.FindNet(name)

    # ------------------------------------------------------------ creation
    def track(self, a, b, w, layer=F_Cu, net=None, locked=True):
        t = pcbnew.PCB_TRACK(self.b)
        t.SetStart(V(*a)); t.SetEnd(V(*b)); t.SetWidth(MM(w)); t.SetLayer(layer)
        if net is not None:
            t.SetNet(net if not isinstance(net, str) else self.net(net))
        t.SetLocked(locked)
        self.b.Add(t)
        return t

    def path(self, pts, w, layer=F_Cu, net=None, locked=True):
        for a, b in zip(pts, pts[1:]):
            self.track(a, b, w, layer, net, locked)

    def via(self, xy, net, d=0.5, drill=0.3, locked=True):
        v = pcbnew.PCB_VIA(self.b)
        v.SetPosition(V(*xy)); v.SetWidth(MM(d)); v.SetDrill(MM(drill)); v.SetViaType(pcbnew.VIATYPE_THROUGH)
        v.SetLayerPair(F_Cu, B_Cu)
        v.SetNet(net if not isinstance(net, str) else self.net(net))
        v.SetLocked(locked)
        self.b.Add(v)
        return v

    def zone(self, net, layer, poly, prio=0, clearance=0.25, minw=0.25, name='', fill=True, solid=True):
        z = pcbnew.ZONE(self.b)
        z.SetLayer(layer)
        if net:
            z.SetNet(self.net(net))
        ol = z.Outline()
        ol.NewOutline()
        for x, y in poly:
            ol.Append(MM(OX + x), MM(OY + y))
        z.SetAssignedPriority(prio)
        z.SetLocalClearance(MM(clearance))
        z.SetMinThickness(MM(minw))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL if solid else pcbnew.ZONE_CONNECTION_THERMAL)
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
        if name:
            z.SetZoneName(name)
        self.b.Add(z)
        return z

    def keepout(self, poly, layers=(F_Cu,), tracks=True, vias=False, pours=False, name=''):
        z = pcbnew.ZONE(self.b)
        z.SetIsRuleArea(True)
        ls = pcbnew.LSET()
        for l in layers:
            ls.AddLayer(l)
        z.SetLayerSet(ls)
        ol = z.Outline()
        ol.NewOutline()
        for x, y in poly:
            ol.Append(MM(OX + x), MM(OY + y))
        z.SetDoNotAllowTracks(tracks)
        z.SetDoNotAllowVias(vias)
        z.SetDoNotAllowZoneFills(pours)
        z.SetDoNotAllowPads(False)
        z.SetDoNotAllowFootprints(False)
        if name:
            z.SetZoneName(name)
        self.b.Add(z)
        return z

    def fill(self):
        f = pcbnew.ZONE_FILLER(self.b)
        f.Fill(self.b.Zones())

    def save(self, path=None):
        self.b.Save(path or self.fname)

    # ------------------------------------------------------------ collision checks
    def _items(self):
        pads = [p for m in self.b.GetFootprints() for p in m.Pads()]
        tracks = [t for t in self.b.GetTracks()]
        return pads, tracks

    def via_ok(self, xy, net, d=0.5, drill=0.3, clr=0.22, edge=0.35, same_via=0.55, other_via=0.75):
        x, y = xy
        r = d / 2
        if x < r + edge or y < r + edge or x > W - r - edge or y > H - r - edge:
            return False
        for (x0, y0, x1, y1) in self.keepouts:
            if x0 - r < x < x1 + r and y0 - r < y < y1 + r:
                return False
        c = pcbnew.SHAPE_CIRCLE(V(x, y), MM(r))
        pads, tracks = self._items()
        nn = net.GetNetCode() if not isinstance(net, str) else self.net(net).GetNetCode()
        for p in pads:
            if p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH) and p.GetDrillSizeX() > 0:
                hp = P(p.GetPosition())
                if math.dist(hp, xy) < TO(p.GetDrillSizeX()) / 2 + drill / 2 + 0.3 + (1.2 if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH and p.GetDrillSizeX() > MM(2) else 0):
                    return False
            if not p.IsOnLayer(F_Cu) and not p.IsOnLayer(B_Cu):
                continue
            same = p.GetNetCode() == nn and nn > 0
            sh = p.GetEffectiveShape(F_Cu if p.IsOnLayer(F_Cu) else B_Cu)
            if sh.Collide(c, MM(0.08 if same else clr)):
                return False
        for t in tracks:
            if t.GetClass() == 'PCB_VIA':
                dd = math.dist(P(t.GetPosition()), xy)
                if dd < (same_via if t.GetNetCode() == nn else other_via):
                    return False
            else:
                if t.GetNetCode() == nn:
                    continue
                s = pcbnew.SHAPE_SEGMENT(t.GetStart(), t.GetEnd(), t.GetWidth())
                if s.Collide(c, MM(clr)):
                    return False
        return True

    def seg_ok(self, a, b, w, net, layer=F_Cu, clr=0.15, ignore_pads=()):
        s = pcbnew.SHAPE_SEGMENT(V(*a), V(*b), MM(w))
        pads, tracks = self._items()
        nn = net.GetNetCode() if not isinstance(net, str) else self.net(net).GetNetCode()
        for p in pads:
            if p.GetNetCode() == nn and nn > 0:
                continue
            if not p.IsOnLayer(layer):
                continue
            if p in ignore_pads:
                continue
            if p.GetEffectiveShape(layer).Collide(s, MM(clr)):
                return False
        for t in tracks:
            if t.GetNetCode() == nn:
                continue
            if t.GetClass() == 'PCB_VIA':
                if s.Collide(pcbnew.SHAPE_CIRCLE(t.GetPosition(), t.GetWidth(F_Cu) // 2), MM(clr)):
                    return False
            elif t.GetLayer() == layer:
                if s.Collide(pcbnew.SHAPE_SEGMENT(t.GetStart(), t.GetEnd(), t.GetWidth()), MM(clr)):
                    return False
        return True
