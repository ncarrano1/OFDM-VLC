"""Stage 1: build hardware/ofdm_vlc.kicad_pcb from the schematic netlist and placement.py.
Run with KiCad's python:  $KPY tools/pcbgen/make_board.py [out.kicad_pcb]"""
import os, sys, importlib
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pcbnew
import board as B
import placement

NETLIST = os.path.join(HERE, 'ofdm_vlc.net')


def main(out):
    importlib.reload(placement)
    brd, fps, nets = B.build(NETLIST, placement.P, out)
    missing = [r for r in fps if r not in placement.P]
    if missing:
        print('NOT PLACED:', ' '.join(sorted(missing)))
    brd.Save(out)
    print('saved', out, len(fps), 'footprints', len(nets), 'nets')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(B.HW, 'ofdm_vlc.kicad_pcb'))
