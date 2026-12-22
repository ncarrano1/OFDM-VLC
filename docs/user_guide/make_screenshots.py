#!/usr/bin/env python3
"""GUI screenshots for the guide, taken headless on the simulator at Retina resolution.

  /opt/anaconda3/bin/python3 docs/user_guide/make_screenshots.py          # all scenes in parallel, about a minute
  /opt/anaconda3/bin/python3 docs/user_guide/make_screenshots.py link     # one scene: link | files | feclab

Writes docs/user_guide/img/gui_{link,metrics,media,files,feclab}.png"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
IMG = HERE / "img"
SCENES = ("link", "files", "feclab")


def scene(which: str) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_SCALE_FACTOR"] = "2"
    sys.path.insert(0, str(HERE.parents[1] / "host"))
    from PyQt5 import QtCore
    from ofdm_vlc.gui.app import demo_image, make_sim_nodes, qapp
    from ofdm_vlc.gui.main_window import NodeWindow
    tmp = Path(tempfile.mkdtemp(prefix="ofdm_vlc_guide_"))
    os.environ["HOME"] = str(tmp)                      # received files go to ~/Downloads/ofdm_vlc of a scratch home
    app = qapp()
    medium, (a, b) = make_sim_nodes(("A", "B"), distance_m=2.2 if which == "feclab" else 1.0, speed=0.2)
    for n in (a, b):
        n.start(tx=True, rx=True)
    wa = NodeWindow(a, "Node A", port_base=5600, out_dir=str(tmp / "A"), sim_medium=medium)
    wb = NodeWindow(b, "Node B", port_base=5610, out_dir=str(tmp / "Downloads" / "ofdm_vlc"), sim_medium=medium)
    balanced = tuple((a.phy.PRESETS or {}).get("balanced", a.tx_mode))

    def at(seconds, fn):
        QtCore.QTimer.singleShot(int(seconds * 1000), fn)

    def shot(name, tab):
        wb.save_screenshot(str(IMG / f"gui_{name}.png"), tab)
        print("wrote", f"gui_{name}.png", flush=True)

    if which == "link":
        for n in (a, b):
            n.set_ber_test(True, [balanced])
        # one after the other: a capture processes events, so a second timer could fire inside the first
        at(8, lambda: (shot("link", "link"), shot("media", "media"), wb.tabs.setCurrentIndex(0)))
        at(18, lambda: wb.spn_dist.setValue(1.4))      # give the metrics charts something to show
        at(34, lambda: wb.spn_dist.setValue(1.0))
        at(52, lambda: shot("metrics", "metrics"))
        end = 53
    elif which == "files":
        photo = demo_image(tmp / "test_photo.png")
        at(1.5, lambda: wa.files.send_file(photo, rounds=2))
        at(14, lambda: shot("files", "files"))
        end = 15
    else:
        wb.resize(1380, 1120)                          # room for the whole chart
        for w in (wa,):
            for k, c in w.chk_lab_mod.items():
                c.setChecked(k == 1)
            for c in w.chk_lab_fec.values():
                c.setChecked(True)
            at(1.0, w._on_lab_start)
        at(52, lambda: shot("feclab", "feclab"))
        end = 53
    at(end, app.quit)
    wb.show()
    app.exec_()
    wa.shutdown(), wb.shutdown(), a.stop(), b.stop(), medium.close()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        scene(sys.argv[1])
    else:
        ps = [subprocess.Popen([sys.executable, __file__, s]) for s in SCENES]
        sys.exit(max(p.wait() for p in ps))
