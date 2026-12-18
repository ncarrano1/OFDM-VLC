"""Convolutional code K=7, generators 133/171 (octal), IEEE 802.11a puncturing, numba soft/hard Viterbi.

Register convention: reg = (input << 6) | state, state = the previous 6 inputs with the most recent in bit 5.
Outputs A = parity(reg & 0o133), B = parity(reg & 0o171); next state = reg >> 1. Six zero tail bits
terminate the trellis in state 0. Mother code output order: A0 B0 A1 B1 ...

The decoder splits long trellises into segments of SEG steps decoded in parallel threads; each segment is padded
with OVERLAP extra steps on both sides (about 14 constraint lengths), started from equal state metrics and traced
back from its best state, so the result matches a full-length Viterbi except with negligible probability.
"""
from __future__ import annotations

import threading
from functools import lru_cache

import numpy as np
from numba import njit, prange

try:
    from . import PARALLEL_LOCK
except ImportError:  # imported standalone
    PARALLEL_LOCK = threading.Lock()

G0 = 0o133
G1 = 0o171
TAIL = 6
SEG = 8192
OVERLAP = 96

# puncturing patterns over the mother sequence A0 B0 A1 B1 ... (1 = sent)
PUNCTURE = {
    (1, 2): np.array([1, 1], dtype=bool),
    (2, 3): np.array([1, 1, 1, 0], dtype=bool),           # A0 B0 A1   (B1 stolen)
    (3, 4): np.array([1, 1, 1, 0, 0, 1], dtype=bool),     # A0 B0 A1 B2 (B1, A2 stolen)
}


def _parity(x: int) -> int:
    return bin(x).count("1") & 1


def _tables():
    out = np.zeros((64, 2), dtype=np.uint8)
    for s in range(64):
        for b in range(2):
            reg = (b << 6) | s
            out[s, b] = _parity(reg & G0) | (_parity(reg & G1) << 1)
    return out


OUT_TAB = _tables()
# Butterfly symmetry of this code (both generators have their first and last taps set): from the pair of
# predecessors (2j, 2j+1) the four branch outputs are o, o^3, o^3, o with o = OUT_TAB[2j, 0], and flipping both
# output bits negates the branch metric, so one metric value per butterfly is enough.
BFLY_OUT = OUT_TAB[0::2, 0].copy()
assert all(OUT_TAB[2 * j + 1, 0] == OUT_TAB[2 * j, 0] ^ 3 and OUT_TAB[2 * j, 1] == OUT_TAB[2 * j, 0] ^ 3
           and OUT_TAB[2 * j + 1, 1] == OUT_TAB[2 * j, 0] for j in range(32))


@njit(cache=True, nogil=True)
def _encode(bits, out_tab):
    n = bits.size
    res = np.empty(2 * (n + 6), dtype=np.uint8)
    s = 0
    for i in range(n + 6):
        b = bits[i] if i < n else 0
        o = out_tab[s, b]
        res[2 * i] = o & 1
        res[2 * i + 1] = o >> 1
        s = ((b << 6) | s) >> 1
    return res


@njit(cache=True, nogil=True, parallel=True, fastmath=True)
def _viterbi(llr, n_steps, bfly_out, seg, ov):
    """llr: 2*n_steps mother-code LLRs (0 for punctured). Returns n_steps decoded bits (incl. tail)."""
    nseg = (n_steps + seg - 1) // seg
    bits = np.empty(n_steps, dtype=np.uint8)
    for s in prange(nseg):  # noqa: E741
        a = s * seg
        b = min(n_steps, a + seg)
        a0 = max(0, a - ov)
        b0 = min(n_steps, b + ov)
        n = b0 - a0
        me = np.empty(32, dtype=np.float32)
        mo = np.empty(32, dtype=np.float32)
        if a0 == 0:
            me[:] = -1e30
            mo[:] = -1e30
            me[0] = 0.0
        else:
            me[:] = 0.0
            mo[:] = 0.0
        lo = np.empty(32, dtype=np.float32)
        hi = np.empty(32, dtype=np.float32)
        x = np.empty(32, dtype=np.float32)
        dec = np.empty((n, 64), dtype=np.uint8)
        for i in range(n):
            la = llr[2 * (a0 + i)]
            lb = llr[2 * (a0 + i) + 1]
            v0 = la + lb
            v1 = -la + lb
            v2 = la - lb
            v3 = -la - lb
            for j in range(32):
                o = bfly_out[j]
                x[j] = v0 if o == 0 else (v1 if o == 1 else (v2 if o == 2 else v3))
            for j in range(32):
                p = me[j] + x[j]
                q = mo[j] - x[j]
                r = me[j] - x[j]
                u = mo[j] + x[j]
                d0 = q > p
                d1 = u > r
                lo[j] = q if d0 else p
                hi[j] = u if d1 else r
                dec[i, j] = d0
                dec[i, j + 32] = d1
            ref = lo[0] if (i & 15) == 15 else np.float32(0.0)
            for t in range(16):
                me[t] = lo[2 * t] - ref
                mo[t] = lo[2 * t + 1] - ref
                me[t + 16] = hi[2 * t] - ref
                mo[t + 16] = hi[2 * t + 1] - ref
        t = 0
        if b0 != n_steps:
            best = np.float32(-1e38)
            for k in range(32):
                if lo[k] > best:
                    best = lo[k]
                    t = k
                if hi[k] > best:
                    best = hi[k]
                    t = k + 32
        for i in range(n - 1, -1, -1):
            g = a0 + i
            if g >= a and g < b:
                bits[g] = t >> 5
            t = ((t & 31) << 1) | dec[i, t]
    return bits


@lru_cache(maxsize=64)
def _mask(rate, n_info: int) -> np.ndarray:
    pat = PUNCTURE[rate]
    n_mother = 2 * (n_info + TAIL)
    reps = -(-n_mother // pat.size)
    return np.tile(pat, reps)[:n_mother]


def coded_length(n_info: int, rate=(1, 2)) -> int:
    return int(_mask(rate, n_info).sum())


def encode(bits: np.ndarray, rate=(1, 2)) -> np.ndarray:
    bits = np.ascontiguousarray(bits, dtype=np.uint8)
    mother = _encode(bits, OUT_TAB)
    if rate == (1, 2):
        return mother
    return mother[_mask(rate, bits.size)]


def decode(llr: np.ndarray, n_info: int, rate=(1, 2), hard: bool = False) -> np.ndarray:
    """Soft (or hard-decision) Viterbi. llr: coded_length(n_info, rate) values, llr > 0 means bit 0."""
    llr = np.asarray(llr, dtype=np.float32)
    if hard:
        llr = np.sign(llr).astype(np.float32)
    mask = _mask(rate, n_info)
    n = int(mask.sum())
    if llr.size < n:
        raise ValueError(f"need {n} LLRs, got {llr.size}")
    if rate == (1, 2):
        mother = np.clip(llr[:n], -1e3, 1e3)
    else:
        mother = np.zeros(mask.size, dtype=np.float32)
        mother[mask] = np.clip(llr[:n], -1e3, 1e3)
    mother = np.ascontiguousarray(mother, dtype=np.float32)
    with PARALLEL_LOCK:
        bits = _viterbi(mother, n_info + TAIL, BFLY_OUT, SEG, OVERLAP)
    return bits[:n_info]
