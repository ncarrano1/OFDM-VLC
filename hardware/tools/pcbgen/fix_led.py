"""One-off (Phase 5): replace D1..D4 LED_SMD:LED_PLCC_2835 with ofdm_vlc:LED_PLCC_2835_LargeAnode in the routed board.
The JLCPCB part (C7500163) has its large pad as the anode; KiCad's footprint has the large pad as the cathode.
The new footprint keeps the cathode on the same side, so the existing copper still lands on the right pads.
Run:  $KPY tools/pcbgen/fix_led.py   (then setup_project.py, DRC)"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import pcbnew
from geom import Board

NAME = 'LED_PLCC_2835_LargeAnode'
LIB = os.path.join(HERE, '..', '..', 'ofdm_vlc.pretty')


def copy_text(src, dst):
    dst.SetPosition(src.GetPosition()); dst.SetTextAngle(src.GetTextAngle()); dst.SetLayer(src.GetLayer())
    dst.SetTextSize(src.GetTextSize()); dst.SetTextThickness(src.GetTextThickness()); dst.SetVisible(src.IsVisible())
    dst.SetHorizJustify(src.GetHorizJustify()); dst.SetVertJustify(src.GetVertJustify())


def main(path):
    B = Board(path); b = B.b
    for ref in ('D1', 'D2', 'D3', 'D4'):
        old = b.FindFootprintByReference(ref)
        if str(old.GetFPID().GetUniStringLibItemName()) == NAME:
            continue
        new = pcbnew.FootprintLoad(LIB, NAME)
        new.SetFPID(pcbnew.LIB_ID('ofdm_vlc', NAME))
        new.SetReference(ref); new.SetValue(old.GetValue()); new.SetPath(old.GetPath())
        new.SetAttributes(old.GetAttributes())
        for f in old.GetFields():
            n = f.GetName()
            if n in ('Reference', 'Value', 'Footprint'):
                continue
            new.SetField(n, f.GetText())
            nf = new.GetField(n); nf.SetVisible(f.IsVisible()); nf.SetLayer(f.GetLayer())
        b.Add(new)
        new.SetPosition(old.GetPosition()); new.SetOrientation(old.GetOrientation())
        copy_text(old.Reference(), new.Reference()); copy_text(old.Value(), new.Value())
        for p in new.Pads():
            p.SetNet(old.FindPadByNumber(p.GetNumber()).GetNet())
        b.Remove(old)
        print(ref, 'replaced:', ', '.join(f'{p.GetNumber()}={p.GetNetname()}' for p in new.Pads()))
    B.fill(); B.save()


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', '..', 'ofdm_vlc.kicad_pcb'))
