"""Starting the GUI: real boards, one simulated node with a simulated peer, or the two-window sim demo."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Callable, Optional, Sequence


def ensure_offscreen(enable: bool) -> None:
    """Headless rendering for screenshots: must run before PyQt5 creates the QApplication."""
    if enable and "QT_QPA_PLATFORM" not in os.environ:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"


SIM_DEMO_RATE = 5e6     # a rate the Python receiver keeps up with on a laptop (DSP load < 100 %)
SIM_DEMO_SPEED = 0.25   # two nodes + the channel model share one Python process (GIL-bound)


def make_sim_nodes(names: Sequence[str] = ("A", "B"), fs: float = SIM_DEMO_RATE, distance_m: float = 1.0,
                   speed: float = SIM_DEMO_SPEED, realtime: bool = True, channel: str = "auto",
                   ppm: Sequence[float] = (5.0, -5.0),
                   phy=None, seed: Optional[int] = None):
    """A SimMedium with one board + Node per name, all `distance_m` apart."""
    from ..link.node import Node
    from ..sim.medium import SimMedium
    medium = SimMedium(fs=fs, realtime=realtime, speed=speed, channel=channel, seed=seed)
    boards = [medium.add_board(n, ppm=ppm[i % len(ppm)]) for i, n in enumerate(names)]
    for i in range(len(boards)):
        for j in range(i + 1, len(boards)):
            medium.set_distance(boards[i], boards[j], distance_m)
    nodes = [Node(b, n, phy=phy) for b, n in zip(boards, names)]
    return medium, nodes


def demo_image(path: Path, text: str = "ofdm_vlc test photo") -> Path:
    """A colourful 480x320 PNG to send in demos and tests."""
    from PIL import Image, ImageDraw
    w, h = 480, 320
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = (int(255 * x / w), int(255 * y / h), int(255 * (1 - x / w)))
    d = ImageDraw.Draw(img)
    d.rectangle([20, 130, 460, 190], fill=(0, 0, 0))
    d.text((40, 152), text, fill=(255, 64, 64))
    img.save(path)
    return path


def _schedule(app, delay_s: float, fn: Callable) -> None:
    from PyQt5 import QtCore
    QtCore.QTimer.singleShot(int(delay_s * 1000), fn)


def run_windows(windows, screenshot: Optional[str] = None, after: float = 5.0, all_tabs: bool = False,
                on_exit: Optional[Callable] = None) -> int:
    """Show the windows; with `screenshot`, save PNGs after `after` seconds and quit."""
    from PyQt5 import QtWidgets
    from .main_window import TAB_NAMES
    app = QtWidgets.QApplication.instance()
    for w in windows:
        w.show()
    if screenshot:
        def shoot():
            base = Path(screenshot)
            for w in windows:
                suffix = f"_{w.node.name}" if len(windows) > 1 else ""
                stem = base.with_suffix("")
                w.save_screenshot(f"{stem}{suffix}{base.suffix or '.png'}", "link")
                if all_tabs:
                    for tab in TAB_NAMES + ["metrics-values"]:
                        w.save_screenshot(f"{stem}{suffix}_{tab}{base.suffix or '.png'}", tab)
                    w.save_screenshot(f"{stem}{suffix}{base.suffix or '.png'}", "link")
                print(f"screenshot(s) of {w.node.name} saved next to {base}")
            app.quit()
        _schedule(app, after, shoot)
    rc = app.exec_()
    for w in windows:
        w.shutdown()
    if on_exit:
        on_exit()
    return rc


def qapp():
    from PyQt5 import QtWidgets
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(sys.argv[:1])
        from . import theme
        theme.apply_qt(app)
    return app


def gui_main(board_factory: Optional[Callable] = None, sim: bool = False, screenshot: Optional[str] = None,
             after: float = 5.0, all_tabs: bool = False, speed: float = SIM_DEMO_SPEED, distance_m: float = 1.0,
             channel: str = "auto", out_dir: Optional[str] = None, name: Optional[str] = None,
             start_tx: bool = True, start_rx: bool = True, fs: float = SIM_DEMO_RATE,
             node_setup: Optional[Callable] = None) -> int:
    """One window. sim=True: a simulated board with a simulated peer that transmits BER-test frames
    (16-QAM, conv r=1/2), echoes chat messages and receives files."""
    ensure_offscreen(bool(screenshot))
    app = qapp()  # keep this reference: an unreferenced QApplication is destroyed at once, and the window aborts
    from ..apps.chat import ChatApp
    from ..apps.files import FileApp
    from .main_window import NodeWindow
    peer_apps = []
    medium = None
    if sim:
        medium, (node, peer) = make_sim_nodes((name or "A", "PEER"), fs=fs, distance_m=distance_m, speed=speed,
                                              channel=channel)
        peer.start(tx=True, rx=True)
        presets = getattr(peer.phy, "PRESETS", {}) or {}
        peer.set_ber_test(True, [tuple(presets.get("balanced", peer.tx_mode))])
        bot = ChatApp(peer, "PEER")
        bot.on_message(lambda m: (not m.local) and bot.send(f"echo: {m.text}"))
        peer_apps = [bot, FileApp(peer, out_dir=tempfile.mkdtemp(prefix="ofdm_vlc_peer_"))]
    else:
        from ..link.node import Node
        board = board_factory()
        node = Node(board, name or "node")
    if node_setup is not None:
        node_setup(node)
    node.start(tx=start_tx, rx=start_rx)
    win = NodeWindow(node, out_dir=out_dir, sim_medium=medium,
                     title=f"OFDM-VLC {node.name}" + (" (simulated board)" if sim else ""))

    def cleanup():
        node.stop()
        for a in peer_apps:
            if hasattr(a, "close"):
                a.close()
        if medium is not None:
            for n in getattr(medium, "_nodes", []):
                n.stop()
            medium.close()
    if sim:
        medium._nodes = [peer]
    return run_windows([win], screenshot, after, all_tabs, on_exit=cleanup)


def sim_demo_main(screenshot: Optional[str] = None, after: float = 5.0, all_tabs: bool = False,
                  speed: float = SIM_DEMO_SPEED, distance_m: float = 1.0, channel: str = "auto", script: bool = False,
                  fs: float = SIM_DEMO_RATE) -> int:
    """Two windows, A and B, joined by the simulated light channel, both directions on."""
    ensure_offscreen(bool(screenshot))
    app = qapp()
    from .main_window import NodeWindow
    medium, (a, b) = make_sim_nodes(("A", "B"), fs=fs, distance_m=distance_m, speed=speed, channel=channel)
    for n in (a, b):
        n.start(tx=True, rx=True)
    tmp = Path(tempfile.mkdtemp(prefix="ofdm_vlc_demo_"))
    wa = NodeWindow(a, "OFDM-VLC node A (simulated)", port_base=5600, out_dir=str(tmp / "A"), sim_medium=medium)
    wb = NodeWindow(b, "OFDM-VLC node B (simulated)", port_base=5610, out_dir=str(tmp / "B"), sim_medium=medium)
    wb.move(wa.x() + 60, wa.y() + 60)
    if script:
        presets = getattr(a.phy, "PRESETS", {}) or {}
        photo = demo_image(tmp / "test_photo.png")

        def lab():
            mods = [1]
            fecs = sorted(b.phy.FEC_SCHEMES)
            for k, c in wb.chk_lab_mod.items():
                c.setChecked(k in mods)
            for k, c in wb.chk_lab_fec.items():
                c.setChecked(k in fecs)
            wb._on_lab_start()
        _schedule(app, 0.5, lambda: wa.chat.send("Hello B, this is A over red light!"))
        _schedule(app, 1.0, lambda: a.set_ber_test(True, [tuple(presets.get("balanced", a.tx_mode))]))
        _schedule(app, 1.5, lambda: wb.chat.send("Hi A, receiving you loud and clear."))
        _schedule(app, 2.0, lambda: wa.files.send_file(photo, rounds=2))
        _schedule(app, 2.5, lab)
    return run_windows([wa, wb], screenshot, after, all_tabs,
                       on_exit=lambda: (a.stop(), b.stop(), medium.close()))
