"""Applications: chat, file/photo carousel + duplex repair, UDP tunnel, media command lines, BER/FEC-lab helpers,
GUI (offscreen) and CLI. Fake PHY over the ideal channel unless marked real_phy."""
import hashlib
import os
import shutil
import socket
import subprocess
import time

import numpy as np
import pytest

from ofdm_vlc.apps import bertest, media
from ofdm_vlc.apps.chat import ChatApp
from ofdm_vlc.apps.files import FileApp
from ofdm_vlc.apps.tunnel import UdpTunnel
from ofdm_vlc.link.node import Node
from ofdm_vlc.link.phyapi import phy_available
from ofdm_vlc.sim.medium import SimMedium
from tests.fakes import fake_phy

REAL_PHY = phy_available()


def wait_for(cond, timeout=20.0, period=0.02):
    t_end = time.monotonic() + timeout
    while time.monotonic() < t_end:
        if cond():
            return True
        time.sleep(period)
    return cond()


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def make_pair(loss_b=0.0, loss_a=0.0, seed=1, channel="ideal", real=False):
    m = SimMedium(realtime=False, channel=channel, seed=seed)
    a, b = m.add_board("A", ppm=0 if not real else 8.0), m.add_board("B", ppm=0 if not real else -8.0)
    if real:
        na, nb = Node(a, "A"), Node(b, "B")
    else:
        na = Node(a, "A", phy=fake_phy(loss=loss_a, seed=seed + 10))
        nb = Node(b, "B", phy=fake_phy(loss=loss_b, seed=seed))
    return m, na, nb


def close_all(m, *things):
    for t in things:
        t.stop() if hasattr(t, "stop") else t.close()
    m.close()


# ---------------------------------------------------------------- chat
def test_chat_repeats_are_deduplicated():
    m, na, nb = make_pair()
    try:
        nb.start(tx=False, rx=True)
        na.start(tx=True, rx=False)
        ca, cb = ChatApp(na, "alice", repeats=3, spacing_s=0.02), ChatApp(nb)
        for t in ("one", "two", "three"):
            ca.send(t)
        assert wait_for(lambda: cb.duplicates >= 6, 10)
        assert [x.text for x in cb.history] == ["one", "two", "three"]
        assert all(x.sender == "alice" and not x.local for x in cb.history)
    finally:
        close_all(m, na, nb)


# ---------------------------------------------------------------- files
def _random_file(tmp_path, n=40000, name="data.bin"):
    p = tmp_path / name
    p.write_bytes(np.random.RandomState(5).randint(0, 256, n).astype(np.uint8).tobytes())
    return p


def test_file_carousel_one_way_with_losses(tmp_path):
    m, na, nb = make_pair(loss_b=0.2, seed=4)
    try:
        nb.start(tx=False, rx=True)
        na.start(tx=True, rx=False)
        sender = FileApp(na, rounds=4)
        rx = FileApp(nb, out_dir=tmp_path / "rx")
        src = _random_file(tmp_path)
        t = sender.send_file(src)
        assert wait_for(lambda: any(f.state == "complete" for f in rx.incoming.values()), 60)
        got = [f for f in rx.incoming.values() if f.state == "complete"][0]
        assert got.path.read_bytes() == src.read_bytes() and got.name == "data.bin"
        assert wait_for(lambda: t.state == "done", 30)
        assert t.chunks_sent == 4 * t.n_chunks             # one-way: every round goes out in full
        sender.close()
        rx.close()
    finally:
        close_all(m, na, nb)


def test_file_duplex_nack_repair_is_cheaper(tmp_path):
    m, na, nb = make_pair(loss_b=0.2, loss_a=0.0, seed=9)
    try:
        na.start(tx=True, rx=True)
        nb.start(tx=True, rx=True)
        sender = FileApp(na, rounds=4)
        rx = FileApp(nb, out_dir=tmp_path / "rx2")
        assert wait_for(lambda: na.hears_peer() and nb.hears_peer(), 10)
        src = _random_file(tmp_path, name="photo.png")
        t = sender.send_file(src)
        assert wait_for(lambda: t.state == "delivered", 60), t.state
        got = [f for f in rx.incoming.values() if f.state == "complete"][0]
        assert hashlib.sha256(got.path.read_bytes()).digest() == hashlib.sha256(src.read_bytes()).digest()
        assert got.is_image
        assert t.chunks_sent < 2 * t.n_chunks               # repairs only, not 4 full rounds
        sender.close()
        rx.close()
    finally:
        close_all(m, na, nb)


# ---------------------------------------------------------------- UDP tunnel
def test_udp_tunnel_forwards_datagrams():
    m, na, nb = make_pair()
    try:
        nb.start(tx=False, rx=True)
        na.start(tx=True, rx=False)
        pin, pout = free_port(), free_port()
        ta = UdpTunnel(na, listen_port=pin, forward_port=None).start()
        tb = UdpTunnel(nb, listen_port=None, forward_port=pout).start()
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", pout))
        rx.settimeout(5)
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sent = [bytes([i]) * (100 + 10 * i) for i in range(50)]
        for d in sent:
            tx.sendto(d, ("127.0.0.1", pin))
            time.sleep(0.002)
        got = [rx.recvfrom(65535)[0] for _ in sent]
        assert got == sent
        assert tb.rx_datagrams == 50 and ta.tx_datagrams == 50
        for s in (rx, tx):
            s.close()
        ta.stop()
        tb.stop()
    finally:
        close_all(m, na, nb)


@pytest.mark.skipif(shutil.which("ffmpeg") is None and not os.path.exists("/opt/homebrew/bin/ffmpeg"),
                    reason="ffmpeg not installed")
def test_ffmpeg_test_pattern_through_the_link():
    """ffmpeg -> UDP -> tunnel -> light (simulated) -> tunnel -> UDP: MPEG-TS packets arrive intact."""
    m, na, nb = make_pair()
    try:
        nb.start(tx=False, rx=True)
        na.start(tx=True, rx=False)
        pin, pout = free_port(), free_port()
        UdpTunnel(na, pin, None).start()
        UdpTunnel(nb, None, pout).start()
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", pout))
        rx.settimeout(5)
        cmd = media.test_pattern_cmd(pin)
        cmd = cmd[:-1] + ["-t", "1.0", cmd[-1]]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        assert p.returncode == 0, p.stderr
        data = b""
        try:
            while True:
                data += rx.recvfrom(65535)[0]
        except socket.timeout:
            pass
        rx.close()
        assert len(data) > 20000 and len(data) % 188 == 0
        assert all(data[i] == 0x47 for i in range(0, len(data), 188))     # MPEG-TS sync bytes
    finally:
        close_all(m, na, nb)


# ---------------------------------------------------------------- media command lines
def test_media_command_lines():
    v = media.camera_cmd(5600, device="0")
    s = " ".join(v)
    for token in ("avfoundation", "0:none", "libx264", "zerolatency", "-g 30", "mpegts", "udp://127.0.0.1:5600"):
        assert token in s
    a = " ".join(media.mic_cmd(5602, device="1"))
    assert "none:1" in a and "libopus" in a and "pkt_size=376" in a
    f = " ".join(media.file_cmd("clip.mp4", 5600))
    assert "-re" in f and "clip.mp4" in f
    pv = " ".join(media.video_player_cmd(5601))
    assert "nobuffer" in pv and "low_delay" in pv and "udp://127.0.0.1:5601" in pv
    assert "-nodisp" in media.audio_player_cmd(5603)
    text = ("[AVFoundation indev @ 0x1] AVFoundation video devices:\n[AVFoundation indev @ 0x1] [0] FaceTime HD "
            "Camera  [uid:X]\n[AVFoundation indev @ 0x1] AVFoundation audio devices:\n"
            "[AVFoundation indev @ 0x1] [0] MacBook Pro Microphone\n")
    assert media.parse_avfoundation_devices(text) == ([(0, "FaceTime HD Camera")], [(0, "MacBook Pro Microphone")])


def test_scheme_parsing():
    phy = fake_phy()
    assert bertest.parse_scheme("QPSK,conv r=1/2", phy) == (1, 3)
    assert bertest.parse_scheme("1,3", phy) == (1, 3)
    assert bertest.parse_scheme("16-qam:none", phy) == (2, 0)
    with pytest.raises(ValueError):
        bertest.parse_scheme("QPSK", phy)
    assert len(bertest.default_lab_schemes(phy)) == len(phy.FEC_SCHEMES)


# ---------------------------------------------------------------- GUI and CLI
def test_gui_offscreen(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from ofdm_vlc.gui.app import qapp
    from ofdm_vlc.gui.main_window import TAB_NAMES, NodeWindow
    app = qapp()
    m, na, nb = make_pair()
    try:
        na.start(tx=True, rx=True)
        nb.start(tx=True, rx=True)
        wa = NodeWindow(na, out_dir=str(tmp_path / "a"), sim_medium=m, port_base=free_port())
        nb.set_ber_test(True, [(1, 0), (1, 3)])
        na.set_ber_test(True, [(2, 3)])
        wa.chat.send("hi")
        t_end = time.monotonic() + 2.0
        while time.monotonic() < t_end:
            app.processEvents()
            time.sleep(0.02)
        for tab in TAB_NAMES + ["metrics-channel", "metrics-values"]:
            out = tmp_path / f"{tab}.png"
            wa.save_screenshot(str(out), tab)
            assert out.stat().st_size > 10000
        assert wa.tbl_counters.rowCount() > 40 and len(wa.metrics.history) > 3
        wa.spn_dist.setValue(2.5)                       # sim-only controls
        assert m.distance(na.board, nb.board) == 2.5 and wa.sld_dist.value() == 250
        wa.spn_amb.setValue(20.0)
        assert na.board.ambient_ua == 20.0
        wa.cmb_loading.setCurrentIndex(wa.cmb_loading.findData("own"))
        wa._on_loading_mode(0)
        assert na.loading_mode == "own"
        assert wa.tbl_fec.rowCount() == 2
        assert wa.link_canvas._rx_key is not None and wa.link_canvas._tx_key is not None
        wa.shutdown()
    finally:
        close_all(m, na, nb)


def test_cli_parser_and_sim_commands(capsys):
    from ofdm_vlc.cli import build_parser, main
    p = build_parser()
    for argv in (["list"], ["tx", "const", "--param", "100"], ["fec-lab", "--role", "rx", "--mods", "QPSK"],
                 ["video-send", "--test", "--sim"], ["gui", "--sim", "--screenshot", "x.png"],
                 ["send-file", "a.jpg", "--rounds", "2", "--preset", "robust"], ["sim-demo", "--script"]):
        assert p.parse_args(argv).func
    assert main(["list", "--sim"]) == 0
    assert main(["rate", "12", "--sim", "--sim-channel", "ideal"]) == 0
    assert "MSPS" in capsys.readouterr().out


@pytest.mark.skipif(not REAL_PHY, reason="phy/ not complete")
def test_cli_metrics_csv_and_ber_live(tmp_path, capsys):
    from ofdm_vlc.cli import main
    out = tmp_path / "metrics.csv"
    assert main(["metrics", "--sim", "--sim-fast", "--seconds", "3", "--interval", "1", "--csv", str(out)]) == 0
    text = capsys.readouterr().out
    assert "snr_db=" in text and "ber_post=" in text and out.exists()
    assert len(out.read_text().splitlines()) > 5
    assert main(["ber", "--sim", "--sim-fast", "--seconds", "3", "--interval", "1.5", "--preset", "robust"]) == 0
    text = capsys.readouterr().out
    assert "last 1 s: BER before FEC" in text and "BER post" in text


@pytest.mark.skipif(not REAL_PHY, reason="phy/ not complete")
def test_real_phy_photo_transfer(tmp_path):
    from ofdm_vlc.gui.app import demo_image
    m, na, nb = make_pair(channel="auto", real=True, seed=11)
    try:
        nb.start(tx=False, rx=True)
        na.start(tx=True, rx=False)
        presets = na.phy.PRESETS
        na.set_tx_mode(*presets["balanced"])
        img = demo_image(tmp_path / "photo.png")
        sender = FileApp(na, rounds=2)
        rx = FileApp(nb, out_dir=tmp_path / "rx")
        sender.send_file(img)
        assert wait_for(lambda: any(f.state == "complete" for f in rx.incoming.values()), 240)
        got = [f for f in rx.incoming.values() if f.state == "complete"][0]
        assert got.path.read_bytes() == img.read_bytes()
        sender.close()
        rx.close()
    finally:
        close_all(m, na, nb)


def test_incoming_progress_is_full_after_completion():
    from ofdm_vlc.apps.files import IncomingFile
    inc = IncomingFile(file_id=1, n_chunks=4)
    inc.chunks = {0: b"a", 1: b"b"}
    assert inc.progress == 0.5
    inc.state, inc.chunks = "complete", {}      # what FileApp does after saving the file
    assert inc.progress == 1.0
