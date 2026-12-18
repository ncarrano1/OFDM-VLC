"""Training sequences: STF (detection), LTF (channel estimate), pilots. Deterministic at both ends.

STF: QPSK on every 4th used subcarrier, so the waveform repeats every n_fft/4 = 64 samples; 5 periods = 320 samples.
     A Schmidl-Cox autocorrelation at lag 64 finds it; the metric is a product of two samples, so the RX
     inversion (more light = lower ADC code) does not matter.
LTF: BPSK on all used subcarriers, 64-sample cyclic prefix + 2 identical symbols: channel estimate from their mean,
     per-subcarrier noise from their difference, and fine timing by cross-correlation.
Pilots: fixed BPSK values times a per-symbol polarity sequence (avoids spectral lines).
Sequences are picked from 64 pseudo-random candidates for the lowest PAPR (matters for DCO-OFDM clipping).
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from .params import Layout, layout_for


def _papr(x: np.ndarray) -> float:
    return float(np.max(x * x) / np.mean(x * x))


class Preamble:
    def __init__(self, lay: Layout):
        n = lay.n_fft
        nb = n // 2 + 1
        # STF
        best = None
        for seed in range(64):
            rng = np.random.RandomState(0x57F000 + seed)
            v = ((2 * rng.randint(0, 2, lay.stf_k.size) - 1) + 1j * (2 * rng.randint(0, 2, lay.stf_k.size) - 1))
            v = v / np.sqrt(2.0) * np.sqrt(lay.n_used / lay.stf_k.size)
            X = np.zeros(nb, complex)
            X[lay.stf_k] = v
            x = np.fft.irfft(X, n) / lay.sigma_ref
            p = _papr(x)
            if best is None or p < best[0]:
                best = (p, v, x)
        self.stf_papr_db = 10 * np.log10(best[0])
        self.stf_freq = best[1]
        period = best[2][: lay.stf_period]
        self.stf_time = np.tile(period, lay.stf_len // lay.stf_period).astype(np.float32)
        # LTF
        best = None
        for seed in range(64):
            rng = np.random.RandomState(0x17F000 + seed)
            v = (2 * rng.randint(0, 2, lay.n_used) - 1).astype(float)
            X = np.zeros(nb, complex)
            X[lay.used] = v
            x = np.fft.irfft(X, n) / lay.sigma_ref
            p = _papr(x)
            if best is None or p < best[0]:
                best = (p, v, x)
        self.ltf_papr_db = 10 * np.log10(best[0])
        self.ltf_freq = best[1]                       # +-1 on used subcarriers
        self.ltf_sym = best[2].astype(np.float32)     # one symbol, time domain, unit-RMS scale
        self.ltf_time = np.concatenate([self.ltf_sym[-lay.ltf_cp:], self.ltf_sym, self.ltf_sym]).astype(np.float32)
        self.ltf_ref2 = np.concatenate([self.ltf_sym, self.ltf_sym]).astype(np.float64)
        # pilots
        rng = np.random.RandomState(0x91107)
        self.pilot_base = (2 * rng.randint(0, 2, lay.pilots.size) - 1).astype(float)
        self.pilot_pol = (2 * rng.randint(0, 2, 4096) - 1).astype(float)

    def pilots(self, sym_index: np.ndarray) -> np.ndarray:
        """Pilot values (n_sym, n_pilots) for OFDM symbol numbers (0, 1 = SIGNAL, 2.. = data)."""
        pol = self.pilot_pol[np.asarray(sym_index) % self.pilot_pol.size]
        return pol[:, None] * self.pilot_base[None, :]


@lru_cache(maxsize=8)
def preamble_for(key) -> Preamble:
    return Preamble(layout_for(key))
