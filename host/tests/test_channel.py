"""Optical channel model: physics checks against docs/design_notes.md."""
import numpy as np
import pytest

from ofdm_vlc.phy import FEC_CONV12, MOD_QPSK, Demodulator, Modulator
from ofdm_vlc.sim.channel import (DC_GAIN_A_PER_A, Link, OpticalPath, Resampler, RxFrontEnd, TxFrontEnd)

FS = 10e6


def _inband_power(x, fs, lo=40e3, hi=4.5e6):
    X = np.fft.rfft(x - np.mean(x))
    f = np.fft.rfftfreq(x.size, 1 / fs)
    m = (f >= lo) & (f <= hi)
    return np.sum(np.abs(X[m]) ** 2)


def test_snr_at_1p7m_matches_design_notes():
    """OFDM-like signal with rms photocurrent = DC/3 at 1.7 m: design notes give ~15 dB (15.3 dB, without
    noise aliasing). The model also folds the 5..6.5 MHz noise into the band like the real 10 MSPS ADC (~ -1.2 dB)."""
    rng = np.random.RandomState(0)
    n = 1 << 20
    i_dc = 156e-9                                         # DC photocurrent at 1.7 m, 29.3 mA per LED
    X = np.zeros(n // 2 + 1, complex)
    f = np.fft.rfftfreq(n, 1 / FS)
    band = (f >= 40e3) & (f <= 4.5e6)
    X[band] = rng.randn(band.sum()) + 1j * rng.randn(band.sum())
    ac = np.fft.irfft(X, n)
    ac *= (i_dc / 3) / np.std(ac)
    i_ph = i_dc + ac
    clean = RxFrontEnd(FS, ambient_ua=4.0, noise=False).process(i_ph).astype(float)
    noisy = RxFrontEnd(FS, ambient_ua=4.0, seed=3).process(i_ph).astype(float)
    snr = 10 * np.log10(_inband_power(clean, FS) / _inband_power(noisy - clean, FS))
    assert 13.5 < snr < 16.5, snr


def test_rx_is_inverting_and_ac_coupled():
    rx = RxFrontEnd(FS, noise=False)
    i = np.full(200000, 300e-9)
    i[100000:100100] += 1e-6                              # 100-sample light pulse
    c = rx.process(i)
    assert abs(int(c[50000]) - 512) <= 1                  # DC removed
    assert c[100050] < 512 - 300                          # more light -> lower code (1 uA * 374 k = 374 mV)
    assert abs(int(c[199999]) - 512) <= 2


def test_pd_dc_readout():
    rx = RxFrontEnd(FS, ambient_ua=4.0, noise=False)
    rx.process(np.zeros(10000))
    assert abs(rx.pd_dc_mv - (1980 - 4.0 * 4.7)) < 0.1
    for _ in range(40):
        rx.process(np.full(10000, 100e-6))
    assert abs(rx.pd_dc_mv - (1980 - 104.0 * 4.7)) < 1.0


def test_tx_led_current_mapping():
    tx = TxFrontEnd(FS)
    for code, ma in ((0, 2.0), (128, 27.7), (255, 53.2)):
        i = tx.process(np.full(4000, code, dtype=np.uint8))
        assert abs(i[-1] * 1e3 - ma) < 0.1, code


def test_optical_path_inverse_square():
    p = OpticalPath(1.7)
    assert abs(p.gain - DC_GAIN_A_PER_A) < 1e-15
    p.set_distance(0.85)
    assert abs(p.gain / DC_GAIN_A_PER_A - 4.0) < 1e-9
    y = p.process(np.full(10, 29.3e-3))
    assert abs(y[0] - 4 * 156e-9) < 1e-12
    with pytest.raises(ValueError):
        p.set_distance(0)


@pytest.mark.parametrize("ppm", [40.0, -25.0])
def test_resampler_rate_and_accuracy(ppm):
    n = 300000
    t = np.arange(n)
    x = np.cos(2 * np.pi * 0.3 * t)
    r = Resampler(ppm)
    y = np.concatenate([r.process(x[i:i + 50000]) for i in range(0, n, 50000)])
    assert abs(y.size / n - (1 + ppm * 1e-6)) < 1e-4
    m = np.arange(y.size)
    seg = slice(3000, y.size - 3000)
    ph = 2 * np.pi * 0.3 * m[seg] / (1 + ppm * 1e-6)
    A = np.vstack([np.cos(ph), np.sin(ph)]).T
    c = np.linalg.lstsq(A, y[seg], rcond=None)[0]
    err = 10 * np.log10(np.mean((y[seg] - A @ c) ** 2) / 0.5)
    assert err < -50


@pytest.mark.parametrize("fidelity", ["fast", "high"])
def test_frames_cross_the_link(fidelity):
    rng = np.random.RandomState(1)
    mod, dem = Modulator(), Demodulator()
    pls = [rng.bytes(4000), rng.bytes(300)]
    stream = np.concatenate([mod.idle(8000)] + [mod.frame(p, MOD_QPSK, FEC_CONV12, i) for i, p in enumerate(pls)]
                            + [mod.idle(4000)])
    link = Link(FS, distance_m=1.2, ppm=-12.0, fidelity=fidelity, seed=5)
    rx = link.process(stream)
    assert abs(rx.size - stream.size * (1 - 12e-6)) < 64
    out = dem.feed(rx)
    assert [f.payload for f in out] == pls
    assert abs(out[0].sfo_ppm - 12.0) < 3            # one long frame locks the clock-offset estimate
