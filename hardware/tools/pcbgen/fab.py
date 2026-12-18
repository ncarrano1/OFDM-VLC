"""Phase 5 (KiCad python): JLCPCB fabrication and assembly outputs.
  - gerbers (Protel names, no X2/netlist, soldermask subtracted from silk) + Excellon drill (PTH/NPTH separate)
    -> <out>/gerbers/, zipped to <out>/ofdm_vlc_gerbers.zip
  - <out>/ofdm_vlc_bom.csv  JLCPCB BOM: Comment, Designator, Footprint, LCSC (DNP and no-BOM parts left out)
  - <out>/ofdm_vlc_cpl.csv  JLCPCB CPL: Designator, Mid X, Mid Y, Layer, Rotation (same origin and y-up as the gerbers)
CPL rotation = KiCad orientation + ROT_FIX[footprint] (mod 360). ROT_FIX maps KiCad's footprint zero orientation onto
the zero orientation of the LCSC part's footprint in JLCPCB's library; it was checked part by part in JLCPCB's placement
preview (docs/design_notes.md, Phase 5).
Run:  $KPY tools/pcbgen/fab.py [board] [out_dir]"""
import csv, os, re, subprocess, sys, zipfile
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = '/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli'
LAYERS = 'F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts'

ROT_FIX = [  # (footprint-name regex, degrees added to the KiCad orientation)
    (r'^LQFP-', 270),
    (r'^QFN-', 270),
    (r'^TSSOP-', 270),
    (r'^SSOP-', 270),
    (r'^SOIC-', 270),
    (r'^SOT-223', 180),
    (r'^SOT-23', 180),
    (r'^Osram_BPW34S', 180),   # JLCPCB footprint has the anode on the left; KiCad's has the cathode there
]


def rot_fix(fp_name):
    for pat, d in ROT_FIX:
        if re.search(pat, fp_name):
            return d
    return 0


def plots(board, out):
    g = os.path.join(out, 'gerbers')
    os.makedirs(g, exist_ok=True)
    for f in os.listdir(g):
        os.remove(os.path.join(g, f))
    run = lambda *a: subprocess.run([CLI, 'pcb', 'export', *a], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    run('gerbers', '-o', g, '--layers', LAYERS, '--subtract-soldermask', '--no-x2', '--no-netlist', '--check-zones', board)
    run('drill', '-o', g + '/', '--format', 'excellon', '--drill-origin', 'absolute', '--excellon-units', 'mm',
        '--excellon-zeros-format', 'decimal', '--excellon-oval-format', 'alternate', '--excellon-separate-th',
        '--generate-map', '--map-format', 'gerberx2', board)
    z = os.path.join(out, 'ofdm_vlc_gerbers.zip')
    with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(os.listdir(g)):
            zf.write(os.path.join(g, f), f)
    return z, sorted(os.listdir(g))


def assembly(board, out):
    b = pcbnew.LoadBoard(board)
    groups, cpl, offsets = {}, [], []
    for m in b.GetFootprints():
        f = m.GetField('LCSC')
        lcsc = f.GetText().strip() if f else ''
        if m.IsDNP() or m.IsExcludedFromBOM() or not lcsc:
            continue
        name = str(m.GetFPID().GetUniStringLibItemName())
        ref = m.GetReference()
        groups.setdefault((lcsc, name), []).append((ref, m.GetValue()))
        x = pcbnew.ToMM(m.GetPosition().x); y = pcbnew.ToMM(m.GetPosition().y)
        rot = (m.GetOrientationDegrees() + rot_fix(name)) % 360
        cpl.append((ref, x, -y, 'Top' if m.GetLayer() == pcbnew.F_Cu else 'Bottom', rot))
        pads = [p.GetBoundingBox() for p in m.Pads() if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD]
        if pads:
            x0 = min(pcbnew.ToMM(p.GetLeft()) for p in pads); x1 = max(pcbnew.ToMM(p.GetRight()) for p in pads)
            y0 = min(pcbnew.ToMM(p.GetTop()) for p in pads); y1 = max(pcbnew.ToMM(p.GetBottom()) for p in pads)
            d = ((x0 + x1) / 2 - x, (y0 + y1) / 2 - y)
            if max(abs(d[0]), abs(d[1])) > 0.25:
                offsets.append((ref, name, round(d[0], 2), round(d[1], 2)))
    nat = lambda r: (re.sub(r'\d+', '', r), int(re.sub(r'\D+', '', r) or 0))
    bom = os.path.join(out, 'ofdm_vlc_bom.csv')
    with open(bom, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['Comment', 'Designator', 'Footprint', 'LCSC'])
        for (lcsc, name), refs in sorted(groups.items(), key=lambda kv: nat(sorted(kv[1], key=lambda r: nat(r[0]))[0][0])):
            refs.sort(key=lambda r: nat(r[0]))
            w.writerow([refs[0][1], ','.join(r for r, _ in refs), name, lcsc])
    pos = os.path.join(out, 'ofdm_vlc_cpl.csv')
    with open(pos, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['Designator', 'Mid X', 'Mid Y', 'Layer', 'Rotation'])
        for ref, x, y, layer, rot in sorted(cpl, key=lambda c: nat(c[0])):
            w.writerow([ref, f'{x:.4f}mm', f'{y:.4f}mm', layer, f'{rot:g}'])
    return bom, pos, len(groups), len(cpl), offsets


if __name__ == '__main__':
    board = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', '..', 'ofdm_vlc.kicad_pcb'))
    out = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, '..', '..', 'jlcpcb'))
    os.makedirs(out, exist_ok=True)
    z, files = plots(board, out)
    print('gerbers:', z, files)
    bom, pos, ng, nc, offs = assembly(board, out)
    print(f'BOM: {ng} lines -> {bom}\nCPL: {nc} parts -> {pos}')
    for o in offs:
        print('  origin vs pad-centre offset (mm):', o)
