"""Convolutional code K=7, generators 133/171 (octal), IEEE 802.11a puncturing, numba soft/hard Viterbi.

Register convention: reg = (input << 6) | state, state = the previous 6 inputs with the most recent in bit 5.
Outputs A = parity(reg & 0o133), B = parity(reg & 0o171); next state = reg >> 1. Six zero tail bits
terminate the trellis in state 0. Mother code output order: A0 B0 A1 B1 ...

The decoder splits long trellises into segments of SEG steps decoded in parallel threads; each segment is padded
with OVERLAP extra steps on both sides (about 14 constraint lengths), started from equal state metrics and traced
back from its best state, so the result matches a full-length Viterbi except with negligible probability.
Short trellises (the SIGNAL header) run on the calling thread: no thread-pool wake-up.

Speed (this matters for real time: 64-QAM r=3/4 at 10 MSPS is ~16 Mb/s of Viterbi): the add-compare-select loop
lives in its own small numba function over one float32 workspace (so LLVM vectorises it with SSE: 4 butterflies
per instruction), punctured LLRs are read in place (no depunctured copy), and encode() punctures in the same pass.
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
SEG = 4096
OVERLAP = 96
LLR_CLIP = 1e3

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
# branch metric of butterfly j: SIGN_A[j] * llr_A + SIGN_B[j] * llr_B (output bit 1 -> -1)
SIGN_A = np.where((BFLY_OUT & 1) == 1, -1.0, 1.0).astype(np.float32)
SIGN_B = np.where((BFLY_OUT & 2) == 2, -1.0, 1.0).astype(np.float32)


@njit(cache=True, nogil=True)
def _encode_punct(bits, out_tab, pat, n_out):
    """Mother-code encode (with the 6 tail bits) and puncture with the periodic pattern in one pass."""
    n = bits.size
    res = np.empty(n_out, dtype=np.uint8)
    P = pat.size
    ph = 0
    c = 0
    s = 0
    for i in range(n + 6):
        b = bits[i] if i < n else 0
        o = out_tab[s, b]
        if pat[ph]:
            res[c] = o & 1
            c += 1
        ph += 1
        if ph == P:
            ph = 0
        if pat[ph]:
            res[c] = o >> 1
            c += 1
        ph += 1
        if ph == P:
            ph = 0
        s = ((b << 6) | s) >> 1
    return res


# ---------------------------------------------------------------- Viterbi
# Workspace ws (float32, 160): [0:32] metrics of the even states 2j, [32:64] odd states 2j+1 (butterfly inputs),
# [64:96] new metrics of states j, [96:128] of states j+32 (outputs), [128:160] branch metrics.
# The loops run to h = 32 passed at run time so LLVM vectorises them instead of fully unrolling first.

@njit(cache=True, nogil=True, fastmath=True)
def _bm(ws, sa, sb, la, lb, h):
    for j in range(h):
        ws[128 + j] = sa[j] * la + sb[j] * lb


@njit(cache=True, nogil=True, fastmath=True)
def _acs(ws, d, h):
    for j in range(h):
        m0 = ws[j]
        m1 = ws[32 + j]
        xj = ws[128 + j]
        p = m0 + xj
        q = m1 - xj
        r = m0 - xj
        u = m1 + xj
        ws[64 + j] = max(p, q)
        ws[96 + j] = max(r, u)
        d[j] = q > p
        d[32 + j] = u > r


@njit(cache=True, nogil=True, fastmath=True)
def _shuffle(ws, ref, q):
    """New metrics (natural state order) -> even/odd halves for the next step, minus ref (renormalisation)."""
    for t in range(q):
        ws[t] = ws[64 + 2 * t] - ref
        ws[32 + t] = ws[64 + 2 * t + 1] - ref
        ws[q + t] = ws[96 + 2 * t] - ref
        ws[32 + q + t] = ws[96 + 2 * t + 1] - ref


@njit(cache=True, nogil=True, fastmath=True)
def _segment(llr, pat, pre, ones, n_steps, a, b, ov, sa, sb, bits):
    """Decode trellis steps [a, b) into bits[a:b], running over [a - ov, b + ov] (clipped to the trellis).

    llr: punctured soft values; pat (period P), pre (prefix counts of pat), ones = pat.sum() locate mother bit m
    in it. A punctured position contributes 0. Values are clipped to +-LLR_CLIP.
    """
    h = sa.size
    a0 = max(0, a - ov)
    b0 = min(n_steps, b + ov)
    n = b0 - a0
    ws = np.empty(160, dtype=np.float32)
    if a0 == 0:
        for k in range(64):
            ws[k] = -1e30
        ws[0] = 0.0
    else:
        for k in range(64):
            ws[k] = 0.0
    dec = np.empty((n, 64), dtype=np.uint8)
    P = pat.size
    m = 2 * a0
    ph = m % P
    c = (m // P) * ones + pre[ph]
    lim = np.float32(LLR_CLIP)
    for i in range(n):
        la = np.float32(0.0)
        if pat[ph]:
            la = min(max(llr[c], -lim), lim)
            c += 1
        ph += 1
        if ph == P:
            ph = 0
        lb = np.float32(0.0)
        if pat[ph]:
            lb = min(max(llr[c], -lim), lim)
            c += 1
        ph += 1
        if ph == P:
            ph = 0
        _bm(ws, sa, sb, la, lb, h)
        _acs(ws, dec[i], h)
        if i < n - 1:
            ref = ws[64] if (i & 15) == 15 else np.float32(0.0)
            _shuffle(ws, ref, h // 2)
    t = 0
    if b0 != n_steps:
        best = np.float32(-1e38)
        for k in range(32):
            if ws[64 + k] > best:
                best = ws[64 + k]
                t = k
            if ws[96 + k] > best:
                best = ws[96 + k]
                t = k + 32
    for i in range(n - 1, -1, -1):
        g = a0 + i
        if g >= a and g < b:
            bits[g] = t >> 5
        t = ((t & 31) << 1) | dec[i, t]


@njit(cache=True, nogil=True, parallel=True)
def _viterbi_par(llr, pat, pre, ones, n_steps, seg, ov, sa, sb):
    nseg = (n_steps + seg - 1) // seg
    bits = np.empty(n_steps, dtype=np.uint8)
    for s in prange(nseg):
        a = s * seg
        b = min(n_steps, a + seg)
        _segment(llr, pat, pre, ones, n_steps, a, b, ov, sa, sb, bits)
    return bits


@njit(cache=True, nogil=True)
def _viterbi_ser(llr, pat, pre, ones, n_steps, seg, ov, sa, sb):
    nseg = (n_steps + seg - 1) // seg
    bits = np.empty(n_steps, dtype=np.uint8)
    for s in range(nseg):
        a = s * seg
        b = min(n_steps, a + seg)
        _segment(llr, pat, pre, ones, n_steps, a, b, ov, sa, sb, bits)
    return bits


@lru_cache(maxsize=None)
def _pattern(rate):
    pat = PUNCTURE[rate]
    pre = np.concatenate([[0], np.cumsum(pat)]).astype(np.int64)
    return pat.astype(np.uint8), pre, int(pat.sum())


def coded_length(n_info: int, rate=(1, 2)) -> int:
    pat, pre, ones = _pattern(rate)
    n_mother = 2 * (int(n_info) + TAIL)
    return int((n_mother // pat.size) * ones + pre[n_mother % pat.size])


def encode(bits: np.ndarray, rate=(1, 2)) -> np.ndarray:
    bits = np.ascontiguousarray(bits, dtype=np.uint8)
    pat, _, _ = _pattern(rate)
    return _encode_punct(bits, OUT_TAB, pat, coded_length(bits.size, rate))


def decode(llr: np.ndarray, n_info: int, rate=(1, 2), hard: bool = False) -> np.ndarray:
    """Soft (or hard-decision) Viterbi. llr: coded_length(n_info, rate) values, llr > 0 means bit 0."""
    llr = np.asarray(llr, dtype=np.float32)
    if hard:
        llr = np.sign(llr).astype(np.float32)
    n = coded_length(n_info, rate)
    if llr.size < n:
        raise ValueError(f"need {n} LLRs, got {llr.size}")
    llr = np.ascontiguousarray(llr[:n])
    pat, pre, ones = _pattern(rate)
    n_steps = int(n_info) + TAIL
    seg = int(SEG)
    if n_steps > seg:
        with PARALLEL_LOCK:
            bits = _viterbi_par(llr, pat, pre, ones, n_steps, seg, OVERLAP, SIGN_A, SIGN_B)
    else:
        bits = _viterbi_ser(llr, pat, pre, ones, n_steps, seg, OVERLAP, SIGN_A, SIGN_B)
    return bits[:n_info]
