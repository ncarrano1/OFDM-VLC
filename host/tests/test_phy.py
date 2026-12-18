"""DCO-OFDM PHY: modulator/demodulator round trips, streaming, clock offset, channel model, statistics."""
import numpy as np
import pytest

from ofdm_vlc.phy import (FEC_CONV12, FEC_CONV34, FEC_LDPC12, FEC_NONE, FEC_SCHEMES, FLAG_BERTEST, LOADING_BITS,
                          MOD_16QAM, MOD_64QAM, MOD_BITS, MOD_BPSK, MOD_LOADED, MOD_QPSK, MODULATIONS, PRESETS,
                          Demodulator, Modulator, PhyConfig, compute_loading, constellation, layout, prbs_payload)
from ofdm_vlc.phy.framing import Header, header_coded, header_decode
from ofdm_vlc.sim.channel import Link, Resampler

LAY = layout(PhyConfig())


def ideal(codes, rng, gain=2.0, noise=1.0, invert=True):
    """Affine stand-in for the analog chain: DAC code -> ADC code (inverting like the board)."""
    sgn = -1.0 if invert else 1.0
    y = 512 + sgn * gain * (np.asarray(codes, dtype=float) - 128) + noise * rng.randn(len(codes))
    return np.clip(np.rint(y), 0, 1023).astype(np.int16)


def frames_stream(mod, payloads, modulation, fec, gap=0, lead=2000, tail=3000, flags=0, seq0=0):
    parts = [mod.idle(lead)]
    for i, p in enumerate(payloads):
        parts.append(mod.frame(p, modulation, fec, seq=seq0 + i, flags=flags))
        if gap:
            parts.append(mod.idle(gap))
    parts.append(mod.idle(tail))
    return np.concatenate(parts)


@pytest.mark.parametrize("modulation", [MOD_BPSK, MOD_QPSK, MOD_16QAM, MOD_64QAM])
def test_every_modulation_and_fec_ideal(modulation):
    rng = np.random.RandomState(modulation)
    mod = Modulator()
    for fec in sorted(FEC_SCHEMES):
        dem = Demodulator()
        pl = rng.bytes(rng.randint(1, 400))
        codes = frames_stream(mod, [pl], modulation, fec, seq0=fec)
        assert codes.size == 5000 + mod.frame_samples(len(pl), modulation, fec)
        out = dem.feed(ideal(codes, rng))
        assert len(out) == 1, (modulation, fec)
        f = out[0]
        assert f.ok and f.header_ok and f.payload == pl, (MODULATIONS[modulation], FEC_SCHEMES[fec].name)
        assert (f.modulation, f.fec, f.seq, f.length) == (modulation, fec, fec, len(pl))
        assert f.start_index == 2000
        assert f.ber_pre == 0.0


def test_empty_and_max_payload():
    rng = np.random.RandomState(3)
    mod, dem = Modulator(), Demodulator()
    mx = mod.max_payload(MOD_QPSK, FEC_CONV12)
    assert mx == 8192
    pls = [b"", rng.bytes(mx)]
    out = dem.feed(ideal(frames_stream(mod, pls, MOD_QPSK, FEC_CONV12), rng))
    assert [f.payload for f in out] == pls
    with pytest.raises(ValueError):
        mod.frame(rng.bytes(mx + 1), MOD_QPSK, FEC_CONV12, 0)


def test_both_polarities_decode():
    rng = np.random.RandomState(4)
    mod = Modulator()
    pl = rng.bytes(500)
    for invert in (True, False):
        out = Demodulator().feed(ideal(frames_stream(mod, [pl], MOD_16QAM, FEC_CONV12), rng, invert=invert))
        assert len(out) == 1 and out[0].payload == pl


def test_chunked_back_to_back_and_gaps():
    rng = np.random.RandomState(5)
    mod = Modulator()
    pls = [rng.bytes(rng.randint(1, 3000)) for _ in range(8)]
    stream = np.concatenate([frames_stream(mod, pls[:4], MOD_16QAM, FEC_CONV34),            # back to back
                             frames_stream(mod, pls[4:], MOD_QPSK, FEC_LDPC12, gap=1234, seq0=4)])
    rx = ideal(stream, rng)
    dem = Demodulator()
    got, pos = [], 0
    while pos < rx.size:                                  # odd chunk sizes, down to a single sample
        n = int(rng.choice([1, 7, 333, 4097, 20000]))
        got += dem.feed(rx[pos:pos + n])
        pos += n
    assert [f.seq for f in got] == list(range(8))
    assert all(f.ok and f.payload == pls[f.seq] for f in got)
    assert dem.stats["ok"] == 8 and dem.stats["crc_fail"] == 0


def test_gap_drops_partial_frame_then_recovers():
    rng = np.random.RandomState(6)
    mod, dem = Modulator(), Demodulator()
    a = ideal(frames_stream(mod, [rng.bytes(2000)], MOD_QPSK, FEC_CONV12), rng)
    pl = rng.bytes(700)
    b = ideal(frames_stream(mod, [pl], MOD_QPSK, FEC_CONV12, seq0=9), rng)
    assert dem.feed(a[: a.size // 2]) == []              # mid-frame
    out = dem.feed(b, gap_before=True, first_index=10_000_000)
    assert dem.stats["lost"] == 1
    assert len(out) == 1 and out[0].payload == pl and out[0].seq == 9
    assert out[0].start_index == 10_000_000 + 2000


def test_header_crc_rejects_corruption():
    h = Header(modulation=MOD_16QAM, fec=FEC_CONV12, loading_table=0, flags=0, length=1234, seq=777)
    bits = h.pack()
    assert Header.unpack(bits) == h
    for i in range(64):
        b2 = bits.copy()
        b2[i] ^= 1
        assert Header.unpack(b2) is None
    llr = (1.0 - 2.0 * header_coded(h, 2 * LAY.n_data)).astype(np.float32)
    assert header_decode(llr) == h
    # a frame whose SIGNAL symbols are destroyed is not delivered
    rng = np.random.RandomState(7)
    mod, dem = Modulator(), Demodulator()
    codes = frames_stream(mod, [rng.bytes(300)], MOD_QPSK, FEC_CONV12)
    s0 = 2000 + LAY.stf_len + LAY.ltf_len
    codes[s0:s0 + LAY.sig_len] = rng.randint(0, 256, LAY.sig_len)
    out = dem.feed(ideal(codes, rng))
    assert not any(f.ok for f in out)
    assert dem.stats["header_fail"] >= 1
    assert all(not f.header_ok and f.payload is None for f in out)


@pytest.mark.parametrize("ppm", [40.0, -40.0])
def test_sampling_clock_offset(ppm):
    rng = np.random.RandomState(8)
    mod, dem = Modulator(), Demodulator()
    pls = [rng.bytes(4000) for _ in range(2)] + [rng.bytes(300)]
    stream = frames_stream(mod, pls, MOD_QPSK, FEC_CONV12)
    rx = ideal(Resampler(ppm).process(stream.astype(float)), rng)
    out = dem.feed(rx)
    assert [f.payload for f in out] == pls
    assert abs(out[0].sfo_ppm + ppm) < 2.0                 # reported as TX relative to RX
    assert out[0].timing_drift > 3.0                       # windows really had to be re-placed
    assert all(f.evm_db < -20 for f in out)


def test_through_channel_model():
    rng = np.random.RandomState(9)
    mod = Modulator()
    for d, modulation, fec in ((1.0, MOD_16QAM, FEC_CONV12), (1.7, MOD_QPSK, FEC_CONV12)):
        link, dem = Link(10e6, distance_m=d, ppm=10.0, seed=1), Demodulator()
        pls = [rng.bytes(1500) for _ in range(3)]
        out = dem.feed(link.process(frames_stream(mod, pls, modulation, fec, lead=6000)))
        assert [f.payload for f in out] == pls, d
        snr = np.mean([f.snr_avg_db for f in out])
        assert (17 < snr < 23) if d == 1.0 else (8 < snr < 13)
        assert all(-40 < f.rx_level_dbfs < -15 and f.clip_fraction == 0 for f in out)


def test_ber_test_frames_count_errors():
    rng = np.random.RandomState(10)
    mod, dem = Modulator(), Demodulator()
    pls = [prbs_payload(s, 2000) for s in range(4)]
    stream = frames_stream(mod, pls, MOD_16QAM, FEC_CONV12, flags=FLAG_BERTEST)
    out = dem.feed(ideal(stream, rng, noise=9.0))          # noisy: raw errors that the code removes
    assert len(out) == 4
    for f in out:
        assert f.flags & FLAG_BERTEST
        assert f.bits_pre == FEC_SCHEMES[FEC_CONV12].n_coded(8 * (2000 + 4))
        assert f.errors_pre > 0 and 0 < f.ber_pre < 0.05
        assert f.bits_post == 8 * 2000 and f.errors_post == 0 and f.ber_post == 0.0
    # uncoded BER-test frames: post-FEC BER equals the raw errors in the payload
    out = Demodulator().feed(ideal(frames_stream(mod, [prbs_payload(77, 3000)], MOD_16QAM, FEC_NONE, seq0=77,
                                                 flags=FLAG_BERTEST), rng, noise=9.0))
    assert out[0].errors_post > 0 and not out[0].ok


def test_bit_loading_and_unknown_table():
    rng = np.random.RandomState(11)
    snr = np.linspace(32, 4, LAY.n_data)
    table = compute_loading(snr)
    assert set(np.unique(table)) <= set(LOADING_BITS) and table[0] == 6 and table[-1] == 0
    assert np.all(np.diff(table) <= 0)                     # monotone in SNR
    assert np.array_equal(compute_loading(np.interp(LAY.used, LAY.data, snr)), table)   # n_used input
    mod = Modulator()
    mod.set_loading(5, table)
    pl = rng.bytes(1200)
    stream = frames_stream(mod, [pl], MOD_LOADED, FEC_CONV12)
    dem = Demodulator()
    out = dem.feed(ideal(stream, rng))                     # table not known yet
    assert len(out) == 1 and out[0].header_ok and not out[0].ok and out[0].loading_table == 5
    assert dem.stats["unknown_table"] == 1
    dem = Demodulator()
    dem.set_loading(5, table)
    out = dem.feed(ideal(stream, rng))
    assert len(out) == 1 and out[0].ok and out[0].payload == pl
    assert set(np.unique(out[0].bits_per_point)) == set(np.unique(table[table > 0]))
    with pytest.raises(ValueError):
        mod.set_loading(1, np.full(LAY.n_data, 3))


def test_tx_snapshot_is_ideal_constellation():
    rng = np.random.RandomState(12)
    mod = Modulator()
    for modulation in (MOD_BPSK, MOD_QPSK, MOD_16QAM, MOD_64QAM):
        codes = mod.frame(rng.bytes(3000), modulation, FEC_CONV12, seq=3)
        s = mod.last_tx
        assert (s.modulation, s.fec, s.seq, s.n_samples) == (modulation, FEC_CONV12, 3, codes.size)
        assert 0 < s.points.size <= 4000 and s.points.size == s.bits_per_point.size
        grid = constellation(MOD_BITS[modulation])
        dist = np.min(np.abs(s.points[:, None] - grid[None, :]), axis=1)
        assert np.max(dist) < 1e-6                         # perfect points
        assert abs(np.mean(np.abs(s.points) ** 2) - 1.0) < 0.1
        assert s.clip_fraction < 0.005 and 8 < s.papr_db < 16
        assert s.spectrum_db.shape == (LAY.n_used,) and np.max(np.abs(s.spectrum_db)) < 3


def test_rx_frame_fields():
    rng = np.random.RandomState(13)
    mod, dem = Modulator(), Demodulator()
    out = dem.feed(ideal(frames_stream(mod, [rng.bytes(8000)], MOD_64QAM, FEC_CONV34), rng, noise=2.0))
    f = out[0]
    assert f.ok and f.n_symbols > 100
    assert np.array_equal(f.subcarriers, LAY.used) and f.snr_db.shape == (LAY.n_used,)
    assert f.points.size == 4000 and f.bits_per_point.size == 4000 and set(f.bits_per_point) == {6}
    assert 20 < f.snr_avg_db < 40 and f.evm_db < -20
    assert f.ber_pre is not None and f.ber_post is None and f.bits_pre > 0


def test_soft_vs_hard_option_and_presets():
    rng = np.random.RandomState(14)
    mod = Modulator()
    pl = rng.bytes(800)
    out = Demodulator(soft_decisions=False).feed(ideal(frames_stream(mod, [pl], MOD_QPSK, FEC_CONV12), rng))
    assert out[0].payload == pl
    for name, (modulation, fec) in PRESETS.items():
        assert modulation in MODULATIONS and fec in FEC_SCHEMES, name


def test_set_level_changes_codes():
    rng = np.random.RandomState(15)
    mod = Modulator()
    mod.set_level(100, 20.0)
    codes = mod.frame(rng.bytes(2000), MOD_QPSK, FEC_CONV12, 1)
    body = codes[LAY.preamble_len:].astype(float)
    assert abs(body.mean() - 100) < 2 and abs(body.std() - 20) < 2
    assert np.all(mod.idle(10) == 100)
    out = Demodulator().feed(ideal(np.concatenate([mod.idle(2000), codes, mod.idle(3000)]), rng))
    assert out[0].ok


def test_prbs_payload_deterministic():
    assert prbs_payload(5, 100) == prbs_payload(5, 100)
    assert prbs_payload(5, 100) != prbs_payload(6, 100)
    assert len(prbs_payload(65535, 16383)) == 16383


def test_live_metrics_fields():
    rng = np.random.RandomState(16)
    mod, dem = Modulator(), Demodulator()
    mod.set_sample_rate(10e6)
    pls = [rng.bytes(3000), rng.bytes(500)]
    rx = ideal(frames_stream(mod, pls, MOD_16QAM, FEC_CONV12), rng, noise=12.0)   # ~16 dB: raw errors
    out = dem.feed(rx)
    s = mod.last_tx
    assert s.bits_per_symbol == 4 * LAY.n_data and s.code_rate == 0.5 and s.bias_code == 128 and s.rms_codes == 36
    assert abs(s.phy_rate_bps - 4 * LAY.n_data * 10e6 / 288) < 1 and 0 < s.net_rate_bps < s.phy_rate_bps / 2
    for f in out:
        assert f.ok
        for name in ("channel_db", "channel_phase", "noise_db", "evm_per_sc_db"):
            assert getattr(f, name).shape == (LAY.n_used,), name
        assert abs(np.median(f.channel_db - f.noise_db) - np.median(f.snr_db)) < 3   # LTF vs data-aided SNR
        assert 0.6 < f.sync_metric < 1.2 and abs(f.timing_offset) < 20
        assert abs(f.rx_dc_offset) < 2 and 6 < f.peak_to_rms_db < 16
        assert f.fec_corrected_bits == f.errors_pre > 0
        assert 0 < f.decode_time_s < 5 and f.header_snr_db > 8
        assert np.max(np.abs(f.channel_phase)) < 0.5        # flat test channel: no phase distortion
    st = dem.stats
    assert st["preambles"] == st["detected"] == 2 and st["ok"] == 2 and st["samples"] == rx.size
    assert st["processing_time_s"] > 0
