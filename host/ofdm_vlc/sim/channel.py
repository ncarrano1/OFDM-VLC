"""Optical link model for the simulated boards (physics from docs/design_notes.md, rev A values).

    DAC codes --TxFrontEnd--> per-LED current [A] --OpticalPath--> photocurrent [A]
              --Resampler (crystal offset)--> RxFrontEnd --> MS9280 codes (int16, inverting)

TX: per-LED current = 2.0 mA + 51.2 mA * code/255 (protocol.led_current_ma); the DAC zero-order hold, the 7 MHz
    reconstruction filter and the LED driver (LTspice: -3 dB at 6.62 MHz, -0.68 dB at 5 MHz, modelled as a
    3rd-order Butterworth at 6.62 MHz) and the LED's own optical bandwidth (15 MHz single pole, a guess: measure it).
Optical: 156 nA of DC photocurrent at 1.7 m for 29.3 mA per LED (4 LEDs), scaling as 1/d^2.
RX: 374 kOhm in band, inverting; 1st-order high-pass 7.5 kHz (AC coupling); TIA + 3 gain stages + anti-alias
    modelled as a 4th-order Butterworth at 6.35 MHz (LTspice: -3 dB 6.3 MHz, about -0.6 dB at 5 MHz);
    noise: 8.25 nA rms circuit noise in 40 kHz - 4.5 MHz (white equivalent 3.9 pA/rtHz) plus shot noise of the
    ambient and signal light, plus 1.26 mV rms MS9280 noise; ADC: 1 Vpp span centred on 1.65 V, 10 bits, clipped.

fidelity="fast" works at the sample rate fs: the analog responses are applied as short FIRs fitted to the analog
magnitude and phase on 0..fs/2 (no DAC images, aliased noise power is added back as a gain correction).
fidelity="high" runs the analog parts at 4*fs: the DAC output is a true zero-order hold, so its images and the
out-of-band noise fold back at the ADC like in the hardware. TxFrontEnd and RxFrontEnd must use the same fidelity;
everything between them (OpticalPath, Resampler) is rate-agnostic.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
from numba import njit
from scipy import signal

from ..protocol import (ADC_MID_CODE, ADC_VOLTS_PER_CODE, LED_MA_AT_CODE0, LED_MA_AT_CODE255,
                        RX_TRANSIMPEDANCE_OHM)

OVERSAMPLE_HIGH = 4
TX_BW_HZ = 6.62e6           # recon filter + LED driver, 3rd-order Butterworth equivalent
LED_BW_HZ = 15e6            # LED optical bandwidth (single pole; not characterised yet)
RX_LP_HZ = 6.35e6           # whole RX chain, 4th-order Butterworth equivalent
RX_HP_HZ = 7.5e3            # AC coupling
DC_GAIN_A_PER_A = 156e-9 / 29.3e-3    # photocurrent per LED current at 1.7 m (4 LEDs)
REF_DISTANCE_M = 1.7
CIRCUIT_NOISE_A_RTHZ = 8.25e-9 / np.sqrt(4.5e6 - 40e3)   # 3.9 pA/rtHz
ADC_NOISE_V = 1.26e-3
Q_E = 1.602e-19
TIA_RF_OHM = 4.7e3
TIA_REF_MV = 1980.0
ADC_LOW_V = 1.15            # bottom of the 1 Vpp span (middle mode, VMID 1.65 V)
PD_DC_TAU_S = 1e-3          # PD_DC readout averaging time constant


def _butter_resp(f: np.ndarray, fc: float, order: int) -> np.ndarray:
    b, a = signal.butter(order, 2 * np.pi * fc, btype="low", analog=True)
    return signal.freqs(b, a, 2 * np.pi * f)[1]


def _pole_resp(f: np.ndarray, fc: float) -> np.ndarray:
    return 1.0 / (1.0 + 1j * f / fc)


def _fir_from_response(fs: float, resp, ntaps: int = 16, delay: int = 5) -> np.ndarray:
    """Short causal FIR matching resp(f) on 0..fs/2 (plus `delay` samples), Kaiser-windowed, unit DC gain."""
    nfft = 1024
    f = np.arange(nfft // 2 + 1) * fs / nfft
    h = np.fft.irfft(resp(f) * np.exp(-2j * np.pi * f * delay / fs), nfft)[:ntaps]
    tail = ntaps // 3
    w = np.ones(ntaps)
    w[-tail:] = 0.5 * (1 + np.cos(np.pi * np.arange(1, tail + 1) / (tail + 1)))
    h = h * w
    return h / np.sum(h)


@njit(cache=True, nogil=True)
def _fir_nb(b, hist, x, out):
    nt = b.size
    m = hist.size            # nt - 1
    for i in range(x.size):
        acc = 0.0
        for k in range(nt):
            j = i - k
            acc += b[k] * (x[j] if j >= 0 else hist[m + j])
        out[i] = acc


class _Fir:
    """Streaming FIR (numba); starts in steady state for the first input value."""

    def __init__(self, taps: np.ndarray):
        self.b = np.asarray(taps, dtype=np.float64)
        self.hist = None

    def __call__(self, x: np.ndarray, x0: float = 0.0) -> np.ndarray:
        x = np.ascontiguousarray(x, dtype=np.float64)
        if self.hist is None:
            self.hist = np.full(self.b.size - 1, x0)
        out = np.empty_like(x)
        _fir_nb(self.b, self.hist, x, out)
        m = self.b.size - 1
        if x.size >= m:
            self.hist = x[-m:].copy()
        else:
            self.hist = np.concatenate([self.hist[x.size:], x])
        return out


class _Sos:
    def __init__(self, sos: np.ndarray):
        self.sos = sos
        self.zi = None

    def __call__(self, x: np.ndarray, x0: float = 0.0) -> np.ndarray:
        if self.zi is None:
            self.zi = signal.sosfilt_zi(self.sos) * x0
        y, self.zi = signal.sosfilt(self.sos, x, zi=self.zi)
        return y


class TxFrontEnd:
    """DAC codes -> per-LED current [A] at the model's internal rate (fs, or 4*fs for fidelity='high')."""

    def __init__(self, fs: float, fidelity: str = "fast", led_bw_hz: Optional[float] = LED_BW_HZ):
        if fidelity not in ("fast", "high"):
            raise ValueError("fidelity is 'fast' or 'high'")
        self.fs = float(fs)
        self.fidelity = fidelity
        self.up = OVERSAMPLE_HIGH if fidelity == "high" else 1
        self.fs_int = self.fs * self.up
        led = led_bw_hz
        if fidelity == "fast":
            def resp(f):
                r = np.sinc(f / self.fs) * _butter_resp(f, TX_BW_HZ, 3)
                return r * (_pole_resp(f, led) if led else 1.0)
            self._filt = _Fir(_fir_from_response(self.fs, resp))
        else:
            sos = signal.butter(3, TX_BW_HZ, fs=self.fs_int, output="sos")
            if led:
                sos = np.vstack([sos, signal.butter(1, led, fs=self.fs_int, output="sos")])
            self._filt = _Sos(sos)

    def process(self, codes: np.ndarray) -> np.ndarray:
        c = np.asarray(codes)
        i = (LED_MA_AT_CODE0 + (LED_MA_AT_CODE255 - LED_MA_AT_CODE0) * c.astype(np.float64) / 255.0) * 1e-3
        if self.up > 1:
            i = np.repeat(i, self.up)
        return self._filt(i, float(i[0]) if i.size else 0.0).astype(np.float32)


class OpticalPath:
    """Per-LED current [A] -> photocurrent [A]: 1/d^2 path gain, optional extra loss.

    led_bw_hz is applied only when fs (the rate of the samples passed in) is given; SimMedium leaves fs out because
    TxFrontEnd already models the LED bandwidth.
    """

    def __init__(self, distance_m: float = 1.0, led_bw_hz: float = LED_BW_HZ, misalign_db: float = 0.0,
                 fs: Optional[float] = None):
        self.led_bw_hz = led_bw_hz
        self.misalign_db = float(misalign_db)
        self._filt = _Sos(signal.butter(1, led_bw_hz, fs=fs, output="sos")) if fs else None
        self.set_distance(distance_m)

    def set_distance(self, distance_m: float) -> None:
        if distance_m <= 0:
            raise ValueError("distance must be > 0")
        self.distance_m = float(distance_m)
        self.gain = DC_GAIN_A_PER_A * (REF_DISTANCE_M / self.distance_m) ** 2 * 10 ** (-self.misalign_db / 10)

    def process(self, i_led: np.ndarray) -> np.ndarray:
        x = np.asarray(i_led, dtype=np.float64) * self.gain
        if self._filt is not None:
            x = self._filt(x, float(x[0]) if x.size else 0.0)
        return x.astype(np.float32)


_TAPS = 48
_PHASES = 512


def _kernel_table() -> np.ndarray:
    half = _TAPS // 2
    tab = np.empty((_PHASES + 1, _TAPS), dtype=np.float64)
    win = np.kaiser(_TAPS + 1, 6.0)
    for p in range(_PHASES + 1):
        frac = p / _PHASES
        n = np.arange(-half + 1, half + 1) - frac        # tap offsets relative to the output instant
        w = np.interp(n, np.linspace(-half, half, _TAPS + 1), win)
        h = np.sinc(n) * w
        tab[p] = h / np.sum(h)
    return tab


_KTAB = _kernel_table()


@njit(cache=True, nogil=True)
def _resample(buf, t0, step, ktab, n_out_max):
    taps = ktab.shape[1]
    half = taps // 2
    phases = ktab.shape[0] - 1
    out = np.empty(n_out_max, dtype=np.float64)
    t = t0
    m = 0
    while m < n_out_max:
        i = int(np.floor(t))
        if i + half >= buf.size:
            break
        frac = t - i
        p = int(frac * phases + 0.5)
        acc = 0.0
        base = i - half + 1
        for k in range(taps):
            acc += buf[base + k] * ktab[p, k]
        out[m] = acc
        m += 1
        t += step
    return out[:m], t


class Resampler:
    """Sampling-clock offset between two crystals.

    ppm > 0 means the receiver's clock runs faster than the transmitter's: the output has (1 + ppm*1e-6) times as
    many samples. The demodulator then reports sfo_ppm close to -ppm (TX relative to RX). 48-tap windowed-sinc
    interpolation (error < -58 dB up to 0.46 fs), streaming, constant delay of 25 samples.
    """

    def __init__(self, ppm: float):
        self.ppm = float(ppm)
        self.step = 1.0 / (1.0 + self.ppm * 1e-6)
        self._hist = np.zeros(_TAPS, dtype=np.float64)
        self._t = float(_TAPS // 2 - 1)

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if self.ppm == 0.0:
            return x.astype(np.float32)
        if not hasattr(self, "_primed"):
            self._hist[:] = x[0] if x.size else 0.0
            self._primed = True
        buf = np.concatenate([self._hist, x])
        nmax = int(np.ceil((buf.size - self._t) / self.step)) + 2
        y, t = _resample(buf, self._t, self.step, _KTAB, nmax)
        keep = _TAPS
        shift = buf.size - keep
        self._hist = buf[shift:].copy()
        self._t = t - shift
        return y.astype(np.float32)


class RxFrontEnd:
    """Photocurrent [A] (at the model's internal rate) -> MS9280 codes (int16), with noise.

    pd_dc_mv: the TIA DC output (PD_DC readout) = 1980 mV - (signal DC + ambient) * 4.7 kOhm.
    """

    def __init__(self, fs: float, ambient_ua: float = 4.0, seed: Optional[int] = None, fidelity: str = "fast",
                 noise: bool = True):
        if fidelity not in ("fast", "high"):
            raise ValueError("fidelity is 'fast' or 'high'")
        self.fs = float(fs)
        self.fidelity = fidelity
        self.up = OVERSAMPLE_HIGH if fidelity == "high" else 1
        self.fs_int = self.fs * self.up
        self.ambient_a = ambient_ua * 1e-6
        self.noise = noise
        self.rng = np.random.default_rng(seed)
        self._phase = 0
        self._dc = None
        self.pd_dc_mv = TIA_REF_MV - self.ambient_a * TIA_RF_OHM * 1e3
        self._hp = _Sos(signal.butter(1, RX_HP_HZ, btype="high", fs=self.fs_int, output="sos"))
        # equivalent noise bandwidth of the real (analog) RX response
        f = np.linspace(0, 20 * RX_LP_HZ, 200001)
        enbw_true = np.trapz(np.abs(_butter_resp(f, RX_LP_HZ, 4)) ** 2, f)
        if fidelity == "fast":
            taps = _fir_from_response(self.fs, lambda ff: _butter_resp(ff, RX_LP_HZ, 4))
            self._lp = _Fir(taps)
            w, h = signal.freqz(taps, worN=4096, fs=self.fs)
            enbw_fir = np.trapz(np.abs(h) ** 2, w)
            self._noise_gain = np.sqrt(enbw_true / enbw_fir)    # puts the aliased noise power back
        else:
            self._lp = _Sos(signal.butter(4, RX_LP_HZ, fs=self.fs_int, output="sos"))
            self._noise_gain = 1.0
        self.enbw_hz = enbw_true

    def process(self, i_ph: np.ndarray) -> np.ndarray:
        i = np.asarray(i_ph, dtype=np.float64)
        if i.size == 0:
            return np.zeros(0, dtype=np.int16)
        m = float(np.mean(i))
        a = 1.0 - np.exp(-i.size / (self.fs_int * PD_DC_TAU_S))     # 1 k + 100 nF filter plus firmware averaging
        self._dc = m if self._dc is None else self._dc + a * (m - self._dc)
        self.pd_dc_mv = max(0.0, TIA_REF_MV - (max(self._dc, 0.0) + self.ambient_a) * TIA_RF_OHM * 1e3)
        x = i.copy()
        if self.noise:
            dens = np.sqrt(CIRCUIT_NOISE_A_RTHZ ** 2 + 2 * Q_E * (self.ambient_a + max(self._dc, 0.0)))
            x += self.rng.standard_normal(x.size) * (dens * np.sqrt(self.fs_int / 2) * self._noise_gain)
        v = -RX_TRANSIMPEDANCE_OHM * self._lp(self._hp(x, float(x[0])), 0.0)
        if self.up > 1:
            start = (-self._phase) % self.up
            v_s = v[start::self.up]
            self._phase = (self._phase + x.size) % self.up
            v = v_s
        if self.noise:
            v = v + self.rng.standard_normal(v.size) * ADC_NOISE_V
        code = np.rint((ADC_MID_CODE * ADC_VOLTS_PER_CODE + v) / ADC_VOLTS_PER_CODE)
        return np.clip(code, 0, 1023).astype(np.int16)


class Link:
    """Convenience: one directed TX -> RX path (TxFrontEnd + OpticalPath + optional Resampler + RxFrontEnd)."""

    def __init__(self, fs: float, distance_m: float = 1.0, ppm: float = 0.0, ambient_ua: float = 4.0,
                 fidelity: str = "fast", seed: Optional[int] = None, noise: bool = True):
        self.tx = TxFrontEnd(fs, fidelity)
        self.path = OpticalPath(distance_m)
        self.res = Resampler(ppm)
        self.rx = RxFrontEnd(fs, ambient_ua, seed, fidelity, noise=noise)

    def process(self, codes: np.ndarray) -> np.ndarray:
        return self.rx.process(self.res.process(self.path.process(self.tx.process(codes))))
