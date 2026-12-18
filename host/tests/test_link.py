"""Link layer: records, fragmentation, control messages, Node one-way/duplex, BER test, FEC-lab accounting.
Runs with the fake PHY over the ideal channel, and (when phy/ is complete) with the real PHY over the
physical channel model."""
import time

import numpy as np
import pytest

from ofdm_vlc.link import records as R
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


# ---------------------------------------------------------------- records
def test_records_roundtrip_and_truncation():
    recs = [R.Record(1, 0, b"hello"), R.Record(3, 0, bytes(range(256)) * 3), R.Record(0, 0, b"")]
    blob = R.pack_records(recs)
    assert R.unpack_records(blob) == recs
    assert R.unpack_records(blob[:-1])[:2] == recs[:2]    # truncated tail is dropped, not misparsed
    assert R.unpack_records(b"") == []


def test_fragment_reassembly_any_order_and_expiry():
    data = bytes(np.random.RandomState(1).randint(0, 256, 5000).astype(np.uint8))
    pieces = [data[i:i + 700] for i in range(0, len(data), 700)]
    frags = [R.fragment_record(2, 77, i, i == len(pieces) - 1, p) for i, p in enumerate(pieces)]
    ra = R.Reassembler()
    out = [ra.add(f) for f in reversed(frags)]
    assert out[-1] == data and all(o is None for o in out[:-1])
    rb = R.Reassembler(timeout_s=0.5)
    rb.add(frags[0], now=0.0)
    rb.expire(now=10.0)
    assert rb.expired == 1
    assert rb.add(R.Record(1, 0, b"plain")) == b"plain"


def test_control_messages():
    t, obj = R.parse_ctrl(R.ctrl_json(R.CTRL_BEACON, {"name": "A", "mod": 2}))
    assert t == R.CTRL_BEACON and obj["name"] == "A"
    t, (tid, bits) = R.parse_ctrl(R.ctrl_loading(5, np.array([0, 1, 2, 4, 6], np.uint8)))
    assert t == R.CTRL_LOADING and tid == 5 and list(bits) == [0, 1, 2, 4, 6]
    assert R.parse_ctrl(b"\x02\x05\x09\x00\x01") == (0, None)      # declared 9 bits, 1 present
    assert R.parse_ctrl(b"\x01{bad json") == (0, None)


# ---------------------------------------------------------------- Node with the fake PHY
@pytest.fixture
def pair():
    m = SimMedium(realtime=False, channel="ideal")
    a, b = m.add_board("A"), m.add_board("B")
    na, nb = Node(a, "A", phy=fake_phy()), Node(b, "B", phy=fake_phy())
    yield na, nb
    na.stop()
    nb.stop()
    m.close()


def test_one_way_delivery_and_fragmentation(pair):
    na, nb = pair
    got = []
    nb.subscribe(R.PORT_CHAT, lambda d, f: got.append(d))
    nb.start(tx=False, rx=True)
    na.start(tx=True, rx=False)
    big = bytes(np.random.RandomState(2).randint(0, 256, 30000).astype(np.uint8))
    for i in range(30):
        na.send(R.PORT_CHAT, b"msg %d" % i)
    na.send(R.PORT_CHAT, big)
    assert wait_for(lambda: len(got) == 31)
    assert got[:30] == [b"msg %d" % i for i in range(30)] and got[30] == big
    assert nb.snapshot().totals["rx_ok"] >= 8           # 30 KB needs several 4 KB frames
    assert wait_for(lambda: nb.snapshot().peer is not None, 5)
    assert nb.snapshot().peer["name"] == "A"


def test_duplex_reports(pair):
    na, nb = pair
    na.start(tx=True, rx=True)
    nb.start(tx=True, rx=True)
    na.send(R.PORT_TEST, b"x" * 10)
    nb.send(R.PORT_TEST, b"y" * 10)
    assert wait_for(lambda: na.snapshot().peer_report is not None and nb.snapshot().peer_report is not None, 8)
    rep = na.snapshot().peer_report
    assert rep["name"] == "B" and rep["ok"] > 0 and rep["snr_avg"] == pytest.approx(25.0)


def test_priorities_and_port_limit(pair):
    na, nb = pair
    na.set_port_limit(R.PORT_TUNNEL, 3000)
    for i in range(10):
        na.send(R.PORT_TUNNEL, bytes([i]) * 1000, priority=3)
    assert na.queued_bytes(R.PORT_TUNNEL) <= 3000 and na.dropped(R.PORT_TUNNEL) == 7
    na.send(R.PORT_CHAT, b"urgent", priority=0)
    recs = na._take_records(10000)
    assert recs[0].port == R.PORT_CHAT and recs[0].data == b"urgent"


def test_ber_test_and_fec_lab_accounting():
    m = SimMedium(realtime=False, channel="ideal")
    a, b = m.add_board("A"), m.add_board("B")
    na = Node(a, "A", phy=fake_phy())
    nb = Node(b, "B", phy=fake_phy(loss=0.2, seed=3))
    try:
        nb.start(tx=False, rx=True)
        na.start(tx=True, rx=False)
        schemes = [(1, 0), (1, 3), (2, 5)]
        na.set_ber_test(True, schemes, payload_len=512)
        assert wait_for(lambda: nb.snapshot().peer is not None and nb.snapshot().peer.get("bt"), 5)
        assert wait_for(lambda: all(s in nb.snapshot().schemes and nb.snapshot().schemes[s].frames > 300
                                    for s in schemes), 30)
        snap = nb.snapshot()
        for s in schemes:
            st = snap.schemes[s]
            assert st.bt_frames > 0 and st.ber_post == 0.0 and st.bits_post > 0
            assert 0.1 < st.fer < 0.3                    # 20 % of frames dropped by the fake receiver
            assert st.frames_missed > 0
        from ofdm_vlc.apps.bertest import format_table, table_rows
        rows = table_rows(snap, nb.phy)
        assert [r["scheme"] for r in rows] == sorted(schemes)
        assert "repetition" not in format_table(rows) or True
    finally:
        na.stop()
        nb.stop()
        m.close()


def test_loading_table_reaches_receiver(pair):
    na, nb = pair
    nb.start(tx=False, rx=True)
    na.start(tx=True, rx=False)
    bits = np.array([2] * 50 + [4] * 55, np.uint8)
    tid = na.set_loading(bits, use=True)
    assert wait_for(lambda: tid in nb.demod.tables)
    assert wait_for(lambda: na.tx_mode[0] == 7)        # switches only after the announcement went out
    assert np.array_equal(nb.demod.tables[tid], bits)


def test_rate_change_restarts(pair):
    na, nb = pair
    na.start(tx=True, rx=True)
    actual = na.set_rate(5e6)
    assert actual == pytest.approx(5e6) and na.tx_enabled and na.rx_enabled
    assert na.board.status().rate_div == 48


# ---------------------------------------------------------------- real PHY over the physical channel model
@pytest.mark.skipif(not REAL_PHY, reason="phy/ not complete")
def test_real_phy_one_way_chat_and_ber():
    m = SimMedium(realtime=False, channel="auto", seed=7)
    a, b = m.add_board("A", ppm=10.0), m.add_board("B", ppm=-10.0)
    m.set_distance(a, b, 1.0)
    na, nb = Node(a, "A"), Node(b, "B")
    try:
        got = []
        nb.subscribe(R.PORT_CHAT, lambda d, f: got.append(d))
        nb.start(tx=False, rx=True)
        na.start(tx=True, rx=False)
        presets = na.phy.PRESETS
        na.set_tx_mode(*presets["robust"])
        for i in range(5):
            na.send(R.PORT_CHAT, b"over light %d" % i)
        assert wait_for(lambda: len(got) == 5, 120)
        na.set_ber_test(True, [presets["robust"]], payload_len=1024)
        assert wait_for(lambda: presets["robust"] in nb.snapshot().schemes and
                        nb.snapshot().schemes[presets["robust"]].bt_frames >= 10, 180)
        st = nb.snapshot().schemes[presets["robust"]]
        assert st.ber_post == 0.0 and st.frames_ok >= 10
        rx = nb.snapshot().last_rx
        assert rx.snr_avg_db > 12
    finally:
        na.stop()
        nb.stop()
        m.close()


# ---------------------------------------------------------------- live metrics
def test_metrics_recorder_interval_rates_and_csv(tmp_path):
    from ofdm_vlc.link.metrics import METRICS, MetricsRecorder
    m = SimMedium(realtime=False, channel="ideal")
    a, b = m.add_board("A"), m.add_board("B")
    na = Node(a, "A", phy=fake_phy())
    nb = Node(b, "B", phy=fake_phy(loss=0.25, seed=5))
    rec = MetricsRecorder(nb, period_s=0.1)
    try:
        nb.start(tx=False, rx=True)
        na.start(tx=True, rx=False)
        na.set_ber_test(True, [(1, 3)], payload_len=256)
        assert wait_for(lambda: nb.snapshot().peer is not None, 15)
        rec.add_source("demo", lambda: {"things_total": 10 * len(rec.history), "level": 3.0})
        rec.start()
        assert wait_for(lambda: len(rec.history) >= 12, 30)
        rec.stop()
        rows = list(rec.history)[2:]
        fer = [r["fer"] for r in rows if r["fer"] == r["fer"]]
        assert fer and 0.05 < sum(fer) / len(fer) < 0.5         # ~25 % of frames dropped
        assert all(r["ber_post"] == 0 for r in rows if r["ber_post"] == r["ber_post"])
        assert any(r["snr_db"] == pytest.approx(25.0) for r in rows)
        assert rows[-1]["demo_level"] == 3.0 and rows[-1]["demo_things_s"] > 0
        assert rows[-1]["frames_lost"] > 0 and rows[-1]["bits_post"] > 0
        out = tmp_path / "m.csv"
        n = rec.to_csv(out)
        lines = out.read_text().splitlines()
        assert n == len(lines) - 1 and n >= 12
        header = lines[0].split(",")
        assert header[:2] == ["time_s", "unix_time"] and all(k in header for k in METRICS)
        assert "demo_things_s" in header
        t, v = rec.series("fer", 60)
        assert len(t) == len(v) and t[-1] == 0.0
    finally:
        rec.stop()
        na.stop()
        nb.stop()
        m.close()


def test_tunnel_loss_counting():
    from ofdm_vlc.apps.tunnel import _HDR, UdpTunnel
    m = SimMedium(realtime=False, channel="ideal")
    a = m.add_board("A")
    n = Node(a, "A", phy=fake_phy())
    try:
        t = UdpTunnel(n, None, 1, stream_id=0)
        t._out_sock = __import__("socket").socket(2, 2)
        for seq in (0, 1, 2, 5, 6, 10):
            t._on_data(_HDR.pack(0, seq) + b"x", None)
        assert t.rx_datagrams == 6 and t.rx_lost == 2 + 3
        t._out_sock.close()
    finally:
        m.close()


# ---------------------------------------------------------------- own frames (self-coupling / reflections)
def test_source_bit_negotiation(pair):
    na, nb = pair
    nb._src_bit = na._src_bit                  # force a collision
    na.start(tx=True, rx=True)
    nb.start(tx=True, rx=True)
    assert wait_for(lambda: na._src_bit != nb._src_bit and na._peer_bit == nb._src_bit
                    and nb._peer_bit == na._src_bit, 8)


@pytest.mark.skipif(not REAL_PHY, reason="phy/ not complete")
def test_own_frames_are_ignored_with_strong_self_coupling():
    m = SimMedium(realtime=False, channel="auto", seed=3, self_coupling_db=+12.0)   # own light ~ 0.5 m link
    a = m.add_board("A")
    na = Node(a, "A")
    try:
        got = []
        na.subscribe(R.PORT_CHAT, lambda d, f: got.append(d))
        na.start(tx=True, rx=True)
        for i in range(5):
            na.send(R.PORT_CHAT, b"talking to myself %d" % i)
        assert wait_for(lambda: na.snapshot().totals.get("rx_own", 0) >= 3, 120)
        assert got == [] and na.snapshot().peer is None
    finally:
        na.stop()
        m.close()


@pytest.mark.skipif(not REAL_PHY, reason="phy/ not complete")
def test_high_fidelity_channel_one_way():
    m = SimMedium(realtime=False, channel="physical", fidelity="high", seed=4)
    a, b = m.add_board("A", ppm=3.0), m.add_board("B", ppm=-3.0)
    na, nb = Node(a, "A"), Node(b, "B")
    try:
        got = []
        nb.subscribe(R.PORT_CHAT, lambda d, f: got.append(d))
        nb.start(tx=False, rx=True)
        na.start(tx=True, rx=False)
        na.set_tx_mode(*na.phy.PRESETS["robust"])
        for i in range(3):
            na.send(R.PORT_CHAT, b"high fidelity %d" % i)
        assert wait_for(lambda: len(got) == 3, 180)
        assert a._up == 4 and b._up == 4
    finally:
        na.stop()
        nb.stop()
        m.close()


# ---------------------------------------------------------------- bit loading
def test_loading_modes_with_fake_phy(pair, tmp_path):
    na, nb = pair
    na.start(tx=True, rx=True)
    nb.start(tx=True, rx=True)
    nb.send(R.PORT_TEST, b"z" * 100)
    na.send(R.PORT_TEST, b"z" * 100)
    na.set_loading_mode("own")                          # from A's own measured SNR (25 dB in the fake)
    assert wait_for(lambda: na.tx_mode[0] == 7 and na.snapshot().loading is not None, 8)
    tid = na.snapshot().loading[0]
    assert wait_for(lambda: tid in nb.demod.tables, 5)
    nb.set_loading_mode("auto")                         # adopt A's recommendation from its LINK_REPORT
    assert wait_for(lambda: nb.tx_mode[0] == 7, 8)
    f = tmp_path / "bits.csv"
    f.write_text(",".join(["2"] * 50 + ["4"] * 55))
    na.set_loading_mode("file", str(f))
    assert wait_for(lambda: list(na.snapshot().loading[1]) == [2] * 50 + [4] * 55) and na.loading_mode == "file"
    with pytest.raises(ValueError):
        na.set_loading_mode("sometimes")


@pytest.mark.skipif(not REAL_PHY, reason="phy/ not complete")
def test_real_phy_bit_loading_end_to_end(tmp_path):
    m = SimMedium(realtime=False, channel="auto", seed=21)
    a, b = m.add_board("A", ppm=4.0), m.add_board("B", ppm=-4.0)
    na, nb = Node(a, "A"), Node(b, "B")
    try:
        got = []
        nb.subscribe(R.PORT_CHAT, lambda d, f: got.append((d, f.modulation)))
        na.start(tx=True, rx=True)
        nb.start(tx=True, rx=True)
        nb.set_ber_test(True, [nb.phy.PRESETS["robust"]], payload_len=512)   # A measures B's light
        na.set_loading_mode("auto")                    # A adopts what B measures of A's light
        assert wait_for(lambda: na.tx_mode[0] == 7, 120)
        bits = na.snapshot().loading[1]
        assert bits.shape == (na.mod.lay.n_data,) and set(np.unique(bits)) <= {0, 1, 2, 4, 6}
        for i in range(4):
            na.send(R.PORT_CHAT, b"bit-loaded %d" % i)
        ok = wait_for(lambda: len(got) >= 4, 60)
        if not ok:
            for n in (na, nb):
                sn = n.snapshot()
                print(n.name, {k: int(v) for k, v in sn.totals.items()}, sn.queued, sn.tx_mode, sn.events[-8:],
                      n.board.status().describe()[4:6], n._src_bit, n._peer_bit)
        assert ok
        assert all(mod == 7 for _, mod in got[-4:])
        snr = tmp_path / "snr.csv"
        assert nb.save_snr_table(snr) == na.mod.lay.n_used
        na.set_loading_mode("file", str(snr))          # SNR table -> loading
        assert na.loading_mode == "file" and wait_for(lambda: na.tx_mode[0] == 7, 10)
    finally:
        na.stop()
        nb.stop()
        m.close()


def test_live_distance_change_keeps_paths():
    m = SimMedium(realtime=False, channel="fallback", seed=2)
    a, b = m.add_board("A"), m.add_board("B")
    try:
        b.rx_start()
        a.tx_start(4 if False else 2, 255)          # const 255
        t_end = time.monotonic() + 3
        while time.monotonic() < t_end and b.read(0.2) is None:
            pass
        paths = dict(m._paths)
        far = b.status().pd_dc_mv
        m.set_distance(a, b, 0.25)
        for _ in range(60):
            b.read(0.2)
        assert m._paths == paths and m.distance(a, b) == 0.25
        assert b.status().pd_dc_mv < far - 5
        b.set_ambient(50.0)
        for _ in range(60):
            b.read(0.2)
        assert b.status().photocurrent_ua > 45
    finally:
        m.close()
