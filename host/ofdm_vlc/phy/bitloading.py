"""Bit loading: choose bits per subcarrier from the measured per-subcarrier SNR."""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

import numpy as np
from scipy.special import erfc

from .params import PhyConfig, layout


def _q(x):
    return 0.5 * erfc(x / np.sqrt(2.0))


def uncoded_ber(bits: int, snr_lin) -> np.ndarray:
    """Approximate Gray-coded bit error rate of BPSK/QPSK/16-QAM/64-QAM at SNR = Es/N0 (linear)."""
    s = np.asarray(snr_lin, dtype=float)
    if bits == 1:
        return _q(np.sqrt(2 * s))
    m = 2 ** bits
    return (4.0 / bits) * (1 - 1 / np.sqrt(m)) * _q(np.sqrt(3 * s / (m - 1)))


@lru_cache(maxsize=32)
def required_snr_db(bits: int, target_ber: float) -> float:
    lo, hi = -10.0, 60.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if uncoded_ber(bits, 10 ** (mid / 10)) > target_ber:
            lo = mid
        else:
            hi = mid
    return hi


def compute_loading(snr_db: np.ndarray, target_ber: float = 1e-5, margin_db: float = 3.0,
                    cfg: Optional[PhyConfig] = None) -> np.ndarray:
    """Bits per data subcarrier (0, 1, 2, 4 or 6) so each subcarrier meets target_ber (uncoded) with margin.

    snr_db: per data subcarrier (n_data values), or per used subcarrier (n_used values, e.g. RxFrame.snr_db),
    in which case the pilot positions are dropped.
    """
    lay = layout(cfg or PhyConfig())
    s = np.asarray(snr_db, dtype=float)
    if s.size == lay.n_used:
        s = s[lay.data_pos]
    if s.size != lay.n_data:
        raise ValueError(f"need {lay.n_data} (data) or {lay.n_used} (used) SNR values, got {s.size}")
    s = np.where(np.isfinite(s), s, -99.0) - margin_db
    out = np.zeros(s.size, dtype=np.int64)
    for b in (1, 2, 4, 6):
        out[s >= required_snr_db(b, target_ber)] = b
    return out


def loading_throughput(bits: np.ndarray, fec_rate: float, fs: float, cfg: Optional[PhyConfig] = None) -> float:
    """Info bit rate (b/s) of a loading table at sample rate fs, ignoring preamble overhead."""
    lay = layout(cfg or PhyConfig())
    return float(np.sum(bits)) * fec_rate * fs / lay.sym_len
