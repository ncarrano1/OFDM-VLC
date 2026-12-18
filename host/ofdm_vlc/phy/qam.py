"""Gray-mapped BPSK / QPSK / 16-QAM / 64-QAM (IEEE 802.11a mapping) and max-log LLR demapping.

Bits are 0/1 uint8. LLR convention everywhere in the PHY: llr = log P(bit=0) / P(bit=1), so llr > 0 means 0.
All constellations have unit average power.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Tuple

import numpy as np
from numba import njit

# PAM levels for 1, 2 and 3 bits per dimension, indexed by the bit pattern (first bit = MSB of the index).
_PAM = {
    1: np.array([-1.0, 1.0]),
    2: np.array([-3.0, -1.0, 3.0, 1.0]),                     # 00 -3, 01 -1, 10 +3, 11 +1
    3: np.array([-7.0, -5.0, -1.0, -3.0, 7.0, 5.0, 1.0, 3.0]),  # 000 -7 001 -5 010 -1 011 -3 100 7 101 5 110 1 111 3
}
_SCALE = {1: 1.0, 2: 1.0 / np.sqrt(2.0), 4: 1.0 / np.sqrt(10.0), 6: 1.0 / np.sqrt(42.0)}


def _pam_index(bits: np.ndarray) -> np.ndarray:
    """(n, m) bits -> integer index with the first bit as MSB."""
    idx = bits[:, 0].astype(np.intp)
    for j in range(1, bits.shape[1]):
        idx = (idx << 1) | bits[:, j]
    return idx


def map_bits(bits: np.ndarray, bps: int) -> np.ndarray:
    """bits: (n, bps) or flat n*bps array of 0/1 -> n complex64 points (unit average power)."""
    b = np.asarray(bits, dtype=np.uint8).reshape(-1, bps)
    if bps == 1:
        return (2.0 * b[:, 0] - 1.0).astype(np.complex64)
    half = bps // 2
    pam = _PAM[half]
    i = pam[_pam_index(b[:, :half])]
    q = pam[_pam_index(b[:, half:])]
    return ((i + 1j * q) * _SCALE[bps]).astype(np.complex64)


@lru_cache(maxsize=None)
def _pam_labels(half: int) -> Tuple[np.ndarray, np.ndarray]:
    """Scaled PAM levels and their bit labels (levels, labels[level, bit])."""
    pam = _PAM[half]
    labels = ((np.arange(pam.size)[:, None] >> np.arange(half - 1, -1, -1)[None, :]) & 1).astype(np.uint8)
    return pam, labels


def _pam_llr(y: np.ndarray, half: int, scale: float) -> np.ndarray:
    """Max-log distances for one real dimension: returns (n, half) of (D1 - D0) in normalised units."""
    pam, labels = _pam_labels(half)
    lv = (pam * scale).astype(np.float32)
    d2 = (y[:, None] - lv[None, :]) ** 2                       # (n, L)
    out = np.empty((y.size, half), dtype=np.float32)
    for j in range(half):
        m0 = labels[:, j] == 0
        out[:, j] = d2[:, ~m0].min(axis=1) - d2[:, m0].min(axis=1)
    return out


def _dim_llr(y: np.ndarray, half: int, scale: float) -> np.ndarray:
    """Exact max-log (D1 - D0) for one real dimension of the 802.11 Gray PAM, closed form on |y|.

    Levels (unscaled) are odd integers; the first bit is the sign (1 = positive), the other bits depend on |level|
    only, so every distance is a square of |y| minus a level.
    """
    u = np.abs(y) / scale
    out = np.empty((y.size, half), dtype=np.float32)
    sgn = np.where(y >= 0, 1.0, -1.0).astype(np.float32)
    if half == 1:
        out[:, 0] = -4.0 * u * sgn
    elif half == 2:
        s1, s3 = (u - 1) ** 2, (u - 3) ** 2
        out[:, 0] = -sgn * ((u + 1) ** 2 - np.minimum(s1, s3))
        out[:, 1] = s1 - s3                                       # inner (+-1) = 1, outer (+-3) = 0
    else:
        s1, s3, s5, s7 = (u - 1) ** 2, (u - 3) ** 2, (u - 5) ** 2, (u - 7) ** 2
        m13, m57 = np.minimum(s1, s3), np.minimum(s5, s7)
        out[:, 0] = -sgn * ((u + 1) ** 2 - np.minimum(m13, m57))
        out[:, 1] = m13 - m57                                     # inner (1,3) = 1, outer (5,7) = 0
        out[:, 2] = np.minimum(s3, s5) - np.minimum(s1, s7)       # (3,5) = 1, (1,7) = 0
    return out * np.float32(scale * scale)


@njit(cache=True, nogil=True, fastmath=True)
def _demap_qam_nb(zr, zi, w, half, scale, out):
    """Closed-form exact max-log LLRs (same formulas as _dim_llr) for 16-QAM (half=2) and 64-QAM (half=3)."""
    inv_s = 1.0 / scale
    s2 = scale * scale
    for i in range(zr.size):
        wi = w[i] * s2
        for dim in range(2):
            y = zr[i] if dim == 0 else zi[i]
            u = abs(y) * inv_s
            sg = 1.0 if y >= 0 else -1.0
            up = (u + 1.0) * (u + 1.0)
            s1 = (u - 1.0) * (u - 1.0)
            s3 = (u - 3.0) * (u - 3.0)
            o = dim * half
            if half == 2:
                out[i, o] = -sg * (up - min(s1, s3)) * wi
                out[i, o + 1] = (s1 - s3) * wi
            else:
                s5 = (u - 5.0) * (u - 5.0)
                s7 = (u - 7.0) * (u - 7.0)
                m13 = min(s1, s3)
                m57 = min(s5, s7)
                out[i, o] = -sg * (up - min(m13, m57)) * wi
                out[i, o + 1] = (m13 - m57) * wi
                out[i, o + 2] = (min(s3, s5) - min(s1, s7)) * wi


def demap(z: np.ndarray, bps: int, inv_noise: np.ndarray) -> np.ndarray:
    """Max-log LLRs. z: n equalised points; inv_noise: n values of 1/sigma^2 (complex noise variance on z).

    Returns (n, bps) float32 LLRs, bit order as in map_bits.
    """
    z = np.asarray(z)
    w = np.ascontiguousarray(np.broadcast_to(np.asarray(inv_noise, dtype=np.float32), z.shape))
    if bps == 1:
        return (-4.0 * z.real.astype(np.float32) * w)[:, None]
    half = bps // 2
    sc = float(_SCALE[bps])
    if half == 1:
        li = _dim_llr(z.real.astype(np.float32), 1, sc)
        lq = _dim_llr(z.imag.astype(np.float32), 1, sc)
        return np.concatenate([li, lq], axis=1) * w[:, None]
    out = np.empty((z.size, bps), dtype=np.float32)
    _demap_qam_nb(np.ascontiguousarray(z.real, dtype=np.float32), np.ascontiguousarray(z.imag, dtype=np.float32),
                  w, half, np.float32(sc), out)
    return out


def demap_reference(z: np.ndarray, bps: int, inv_noise: np.ndarray) -> np.ndarray:
    """Brute-force max-log demapper (distances to every level); used by the tests to check demap()."""
    z = np.asarray(z)
    w = np.asarray(inv_noise, dtype=np.float32)
    if bps == 1:
        return (-4.0 * z.real.astype(np.float32) * w)[:, None]
    half = bps // 2
    s = _SCALE[bps]
    li = _pam_llr(z.real.astype(np.float32), half, s)
    lq = _pam_llr(z.imag.astype(np.float32), half, s)
    return np.concatenate([li, lq], axis=1) * w[:, None]


def hard_decision(z: np.ndarray, bps: int) -> np.ndarray:
    """Nearest constellation point for each z (complex64)."""
    z = np.asarray(z)
    if bps == 1:
        return np.where(z.real >= 0, 1.0, -1.0).astype(np.complex64)
    half = bps // 2
    s = _SCALE[bps]
    top = (1 << half) - 1

    def nearest(v):
        return np.clip(2.0 * np.floor(v / (2.0 * s)) + 1.0, -top, top) * s

    return (nearest(z.real) + 1j * nearest(z.imag)).astype(np.complex64)


def constellation(bps: int) -> np.ndarray:
    """All ideal points of a constellation (for display grids)."""
    n = 1 << bps
    bits = ((np.arange(n)[:, None] >> np.arange(bps - 1, -1, -1)[None, :]) & 1).astype(np.uint8)
    return map_bits(bits, bps)
