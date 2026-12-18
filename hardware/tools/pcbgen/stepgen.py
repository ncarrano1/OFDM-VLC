"""Write simple dimensional STEP (AP214) models built from coloured box solids, for parts whose vendor/KiCad
3D models are not available offline: 2835 LED, Osram BPW 34 S, HRO TYPE-C-31-M-12.
Model axes follow KiCad: x right, y up (= -footprint y), z up from the board; origin = footprint origin; mm.
Run:  python3 tools/pcbgen/stepgen.py   (writes hardware/ofdm_vlc.3dshapes/*.step)"""
import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'ofdm_vlc.3dshapes')


def r(v):
    s = f'{v:.6f}'.rstrip('0')
    return s if not s.endswith('.') else s + '0' if s == '-.' else s


class Step:
    def __init__(self, name):
        self.name = name
        self.ents = []

    def add(self, s):
        self.ents.append(s)
        return f'#{len(self.ents)}'

    def pt(self, p):
        return self.add("CARTESIAN_POINT('',(%s,%s,%s))" % tuple(r(c) for c in p))

    def dirn(self, d):
        return self.add("DIRECTION('',(%s,%s,%s))" % tuple(r(c) for c in d))

    def box(self, x0, x1, y0, y1, z0, z1, label):
        X, Y, Z = (x0, x1), (y0, y1), (z0, z1)
        V = {}
        for i in (0, 1):
            for j in (0, 1):
                for k in (0, 1):
                    V[(i, j, k)] = self.add(f"VERTEX_POINT('',{self.pt((X[i], Y[j], Z[k]))})")
        coord = lambda key: (X[key[0]], Y[key[1]], Z[key[2]])
        E = {}

        def edge(a, b):
            if (a, b) in E:
                return E[(a, b)], '.T.'
            if (b, a) in E:
                return E[(b, a)], '.F.'
            pa, pb = coord(a), coord(b)
            d = [pb[n] - pa[n] for n in range(3)]
            length = max(abs(c) for c in d)
            u = [c / length for c in d]
            line = self.add(f"LINE('',{self.pt(pa)},{self.add(f'VECTOR({chr(39)}{chr(39)},{self.dirn(u)},{r(length)})')})")
            E[(a, b)] = self.add(f"EDGE_CURVE('',{V[a]},{V[b]},{line},.T.)")
            return E[(a, b)], '.T.'

        faces = [  # (loop of vertex keys, outward normal, in-plane reference direction)
            ([(0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)], (0, 0, -1), (0, 1, 0)),
            ([(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)], (0, 0, 1), (1, 0, 0)),
            ([(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)], (0, -1, 0), (1, 0, 0)),
            ([(0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)], (0, 1, 0), (0, 0, 1)),
            ([(0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)], (-1, 0, 0), (0, 0, 1)),
            ([(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)], (1, 0, 0), (0, 1, 0)),
        ]
        F = []
        for loop, nrm, ref in faces:
            oes = []
            for a, b in zip(loop, loop[1:] + loop[:1]):
                e, sense = edge(a, b)
                oes.append(self.add(f"ORIENTED_EDGE('',*,*,{e},{sense})"))
            el = self.add("EDGE_LOOP('',(%s))" % ','.join(oes))
            fb = self.add(f"FACE_OUTER_BOUND('',{el},.T.)")
            ax = self.add(f"AXIS2_PLACEMENT_3D('',{self.pt(coord(loop[0]))},{self.dirn(nrm)},{self.dirn(ref)})")
            pl = self.add(f"PLANE('',{ax})")
            F.append(self.add(f"ADVANCED_FACE('',({fb}),{pl},.T.)"))
        sh = self.add("CLOSED_SHELL('',(%s))" % ','.join(F))
        return self.add(f"MANIFOLD_SOLID_BREP('{label}',{sh})")

    def write(self, solids, path):
        """solids: list of (brep_ref, (r, g, b))"""
        app = self.add("APPLICATION_CONTEXT('automotive design')")
        self.add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,{app})")
        pctx = self.add(f"PRODUCT_CONTEXT('',{app},'mechanical')")
        prod = self.add(f"PRODUCT('{self.name}','{self.name}','',({pctx}))")
        self.add(f"PRODUCT_RELATED_PRODUCT_CATEGORY('part',$,({prod}))")
        pdf = self.add(f"PRODUCT_DEFINITION_FORMATION('','',{prod})")
        pdc = self.add(f"PRODUCT_DEFINITION_CONTEXT('part definition',{app},'design')")
        pd = self.add(f"PRODUCT_DEFINITION('design','',{pdf},{pdc})")
        pds = self.add(f"PRODUCT_DEFINITION_SHAPE('','',{pd})")
        lu = self.add("(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.))")
        au = self.add("(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.))")
        su = self.add("(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT())")
        unc = self.add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-07),{lu},'distance_accuracy_value','confusion accuracy')")
        ctx = self.add(f"(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT(({unc})) "
                       f"GLOBAL_UNIT_ASSIGNED_CONTEXT(({lu},{au},{su})) REPRESENTATION_CONTEXT('Context #1','3D Context with UNIT and UNCERTAINTY'))")
        ax = self.add(f"AXIS2_PLACEMENT_3D('',{self.pt((0, 0, 0))},{self.dirn((0, 0, 1))},{self.dirn((1, 0, 0))})")
        absr = self.add("ADVANCED_BREP_SHAPE_REPRESENTATION('',(%s),%s)" % (','.join([ax] + [s for s, _ in solids]), ctx))
        self.add(f"SHAPE_DEFINITION_REPRESENTATION({pds},{absr})")
        styled = []
        for s, (cr, cg, cb) in solids:
            col = self.add(f"COLOUR_RGB('',{r(cr)},{r(cg)},{r(cb)})")
            fac = self.add(f"FILL_AREA_STYLE_COLOUR('',{col})")
            fas = self.add(f"FILL_AREA_STYLE('',({fac}))")
            ssfa = self.add(f"SURFACE_STYLE_FILL_AREA({fas})")
            sss = self.add(f"SURFACE_SIDE_STYLE('',({ssfa}))")
            ssu = self.add(f"SURFACE_STYLE_USAGE(.BOTH.,{sss})")
            psa = self.add(f"PRESENTATION_STYLE_ASSIGNMENT(({ssu}))")
            styled.append(self.add(f"STYLED_ITEM('color',({psa}),{s})"))
        self.add("MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(%s),%s)" % (','.join(styled), ctx))
        with open(path, 'w') as f:
            f.write("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('ofdm_vlc dimensional model'),'2;1');\n")
            f.write(f"FILE_NAME('{os.path.basename(path)}','2026-12-18T00:00:00',('ofdm_vlc'),(''),'ofdm_vlc stepgen','','');\n")
            f.write("FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n")
            for n, e in enumerate(self.ents, 1):
                f.write(f"#{n}={e};\n")
            f.write("ENDSEC;\nEND-ISO-10303-21;\n")


WHITE, CLEAR, RED, SILVER, BLACK, DARK, BEIGE, CHIP = ((0.95, 0.95, 0.92), (0.86, 0.86, 0.80), (0.85, 0.08, 0.06),
                                                       (0.60, 0.61, 0.64), (0.04, 0.04, 0.04), (0.22, 0.22, 0.22),
                                                       (0.84, 0.82, 0.70), (0.10, 0.12, 0.20))


def led_2835():
    """PLCC 2835: 3.5 x 2.8 x 0.7 mm white body, clear lens with a red die."""
    s = Step('LED_PLCC_2835')
    solids = [(s.box(-1.75, 1.75, -1.4, 1.4, 0.0, 0.62, 'body'), WHITE),
              (s.box(-1.45, 1.45, -1.1, 1.1, 0.62, 0.70, 'lens'), CLEAR),
              (s.box(-0.30, 0.30, -0.30, 0.30, 0.70, 0.72, 'die'), RED),
              (s.box(-1.75, -1.55, -1.4, 1.4, 0.0, 0.12, 'cathode tab'), SILVER),
              (s.box(1.55, 1.75, -1.4, 1.4, 0.0, 0.12, 'anode tab'), SILVER)]
    s.write(solids, os.path.join(OUT, 'LED_PLCC_2835.step'))


def bpw34s():
    """Osram BPW 34 S: 4.5 x 4.0 x 1.1 mm clear-epoxy SMD DIL, 2.65 x 2.65 mm die, gull-wing leads to +/-3.05 mm."""
    s = Step('Osram_BPW34S-SMD')
    solids = [(s.box(-2.25, 2.25, -2.0, 2.0, 0.0, 1.1, 'body'), BEIGE),
              (s.box(-1.325, 1.325, -1.325, 1.325, 1.1, 1.12, 'die'), CHIP),
              (s.box(-3.6, -2.25, -0.5, 0.5, 0.0, 0.25, 'cathode lead'), SILVER),
              (s.box(2.25, 3.6, -0.35, 0.35, 0.0, 0.25, 'anode lead'), SILVER)]
    s.write(solids, os.path.join(OUT, 'Osram_BPW34S-SMD.step'))


def usb_c_hro():
    """HRO TYPE-C-31-M-12: 8.94 x 7.30 x 3.16 mm shell, mating face toward footprint +y (model -y)."""
    s = Step('USB_C_Receptacle_HRO_TYPE-C-31-M-12')
    solids = [(s.box(-4.47, 4.47, -3.65, 3.65, 0.0, 3.16, 'shell'), SILVER),
              (s.box(-4.10, 4.10, -3.66, -3.40, 0.35, 2.81, 'opening'), BLACK),
              (s.box(-3.30, 3.30, -3.67, -3.40, 1.30, 1.86, 'tongue'), DARK),
              (s.box(-4.47, 4.47, 3.30, 3.65, 0.0, 0.25, 'pin row'), SILVER)]
    s.write(solids, os.path.join(OUT, 'USB_C_Receptacle_HRO_TYPE-C-31-M-12.step'))


if __name__ == '__main__':
    os.makedirs(OUT, exist_ok=True)
    led_2835(); bpw34s(); usb_c_hro()
    print('written to', os.path.abspath(OUT), sorted(os.listdir(OUT)))
