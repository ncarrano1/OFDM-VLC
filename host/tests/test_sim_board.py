"""SimBoard / SimMedium: firmware emulation details."""
import time

import numpy as np
import pytest

from ofdm_vlc import protocol as P
from ofdm_vlc.sim.medium import SimDeviceError, SimMedium, _StreamResampler


def read_n(board, n, timeout=20.0):
    parts, got, t_end = [], 0, time.monotonic() + timeout
    while got < n and time.monotonic() < t_end:
        ch = board.read(0.5)
        if ch is not None:
            parts.append(ch)
            got += len(ch.samples)
    assert got >= n, f"only {got} samples"
    return parts


@pytest.fixture
def ideal():
    m = SimMedium(realtime=False, channel="ideal")
    a, b = m.add_board("A"), m.add_board("B")
    yield m, a, b
    m.close()


def test_info_and_status_defaults(ideal):
    m, a, b = ideal
    assert a.serial == "SIM-A"
    assert a.info.magic == P.INFO_MAGIC and a.info.usb_speed == 2
    assert a.sample_rate == pytest.approx(10e6)
    st = a.status()
    assert st.power_class == P.PWR_1A5
    assert st.rate_div == 24 and st.rate_hz == 10_000_000
    assert st.flags & P.ST_HIGH_SPEED and not st.tx_on and not st.rx_on
    assert 1900 < st.pd_dc_mv < 1990                     # 1980 mV minus ambient 4 uA x 4.7 k
    assert a.status().dac_phase == 2                      # auto phase at divider 24


def test_set_rate_rounding_and_errors(ideal):
    m, a, b = ideal
    assert a.set_rate(12.5e6) == pytest.approx(240e6 / 19)
    assert a.set_rate(20e6) == pytest.approx(20e6)
    with pytest.raises(SimDeviceError) as e:
        a.set_rate(25e6)
    assert e.value.code == P.ERR_RANGE and a.status().last_error == P.ERR_RANGE
    a.rx_start()
    with pytest.raises(SimDeviceError) as e:
        a.set_rate(10e6)
    assert e.value.code == P.ERR_BUSY
    a.rx_stop()
    a.set_rate(10e6)


def _received_after_wake(b, n=40000):
    x = np.concatenate([c.samples for c in read_n(b, n + 200000)])
    return x[-n:]


@pytest.mark.parametrize("source,param,check", [
    (P.TX_SRC_CONST, 77, lambda x: np.all(x == 4 * 77)),
    (P.TX_SRC_RAMP, 0, lambda x: set(np.unique(np.diff(x.astype(int)) % 1024)) <= {4, 4 + 1024 - 1024 * 0, 1024 - 1020}),
    (P.TX_SRC_SQUARE, 0, lambda x: set(np.unique(x)) == {0, 1020} and np.all(x[1:] != x[:-1])),
])
def test_test_sources_bit_exact(ideal, source, param, check):
    m, a, b = ideal
    b.rx_start()
    a.tx_start(source, param)
    x = _received_after_wake(b)
    assert check(x)
    st = a.status()
    assert st.flags & P.ST_TX_ON and st.flags & P.ST_TX_DMA and st.tx_source == source


def test_tone_period_rounds_down_to_power_of_two(ideal):
    m, a, b = ideal
    b.rx_start()
    a.tx_start(P.TX_SRC_TONE, 20)                          # -> period 16
    x = _received_after_wake(b, 4096) // 4
    ref = np.rint(128 + 100 * np.sin(2 * np.pi * np.arange(16) / 16)).astype(int)
    k0 = int(np.argmax(x[:16] == ref.max()))
    phase = (k0 - int(np.argmax(ref))) % 16
    assert np.array_equal(x[:256], np.tile(np.roll(ref, phase), 16))


def test_usb_stream_prefill_underrun_and_idle(ideal):
    m, a, b = ideal
    b.rx_start()
    a.set_tx_idle(50)
    a.tx_start(P.TX_SRC_USB)
    data = (np.arange(4 * P.TX_BLOCK_BYTES) % 251).astype(np.uint8)
    a.write(data)
    x = np.concatenate([c.samples for c in read_n(b, 600000)]) // 4
    # the stream appears exactly once, surrounded by the idle code
    start = int(np.argmax(x != 50))
    assert np.array_equal(x[start:start + len(data)], data)
    assert np.all(x[start + len(data):start + len(data) + 10000] == 50)
    st = a.status()
    assert st.tx_blocks_in == 4 and st.tx_blocks_played == 4 and st.tx_underruns > 0
    a.tx_stop()
    assert not a.status().tx_on


def test_tx_off_ignores_writes(ideal):
    m, a, b = ideal
    a.write(np.zeros(1000, np.uint8))
    assert a.tx_queued_s() == 0.0


def test_rx_drop_sets_gap_and_seq(ideal):
    m = SimMedium(realtime=True, speed=1.0, channel="ideal")
    m.add_board("A")
    b = m.add_board("B")
    try:
        b.rx_queue_s = 0.0        # board ring only (16 blocks)
        b.rx_start()
        time.sleep(0.25)          # 2.5 M samples = 305 blocks: the 16-block ring overflows
        chunks = read_n(b, 64 * 8192, timeout=10)
        st = b.status()
        assert st.rx_blocks_dropped > 0
        gaps = [c for c in chunks if c.gap_before]
        assert gaps, "a dropped block must flag the next chunk"
        idx = [c.first_index for c in chunks]
        assert all(i % 8192 == 0 for i in idx)
        assert idx == sorted(idx)
        # after a gap, first_index skips the lost samples: never overlapping, and at least once a real jump
        skips = [idx[k + 1] - idx[k] - chunks[k].samples.size for k in range(len(chunks) - 1) if chunks[k + 1].gap_before]
        assert all(s >= 0 for s in skips) and any(s > 0 for s in skips)
    finally:
        m.close()


def test_resampler_applies_clock_offset():
    ratio = 1 + 1e-3
    r = _StreamResampler(ratio)
    f0 = 0.05
    n = 200000
    x = np.sin(2 * np.pi * f0 * np.arange(n))
    y = np.concatenate([r.process(x[i:i + 4096]) for i in range(0, n, 4096)])
    assert abs(len(y) - n * ratio) < 50
    seg = y[20000:120000]
    t = np.arange(len(seg))
    best = max(np.linspace(f0 / ratio * 0.999, f0 / ratio * 1.001, 401),
               key=lambda f: abs(np.sum(seg * np.exp(-2j * np.pi * f * t))))
    assert best == pytest.approx(f0 / ratio, rel=2e-5)


def test_pd_dc_tracks_distance():
    m = SimMedium(realtime=False, channel="fallback", seed=1)
    a, b = m.add_board("A"), m.add_board("B")
    try:
        b.rx_start()
        a.tx_start(P.TX_SRC_CONST, 255)
        vals = {}
        for d in (3.0, 0.3):
            m.set_distance(a, b, d)
            read_n(b, 400000)
            vals[d] = b.status().pd_dc_mv
        assert vals[0.3] < vals[3.0] - 10       # much more light up close
        assert b.status().photocurrent_ua > 4.5
    finally:
        m.close()


def test_capture_and_tx_drain(ideal):
    m, a, b = ideal
    a.tx_start(P.TX_SRC_CONST, 10)
    x = b.capture(20000)
    assert len(x) == 20000 and not b.status().rx_on
    a.tx_stop()
    a.tx_start(P.TX_SRC_USB)
    a.write(np.full(P.TX_BLOCK_BYTES, 3, np.uint8))
    assert a.tx_drain(5.0)
