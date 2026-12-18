"""LDPC codes: irregular repeat-accumulate (IRA) structure, n = 1944, rates 1/2, 2/3, 3/4, 5/6.

Construction (deterministic, identical at TX and RX):
  H = [H_s | H_p], m = n - k parity checks.
  H_p is the dual-diagonal "accumulator" (row i has ones in parity columns i and i-1), so encoding is linear time:
      t = H_s s (mod 2),  p_i = p_{i-1} xor t_i  (a running XOR / cumulative sum mod 2).
  H_s: 20 % of the info columns have weight 8, the rest weight 3 (an irregular profile in the spirit of DVB-S2's
  IRA codes; about 1.5 dB better than all-weight-3 at FER 1e-2). Columns are built greedily with numpy
  RandomState(seed): each takes its least-used rows (random tie-break) such that (a) no two rows of the column are
  adjacent (that pair would close a 4-cycle with a parity column) and (b) no row pair is shared with an earlier
  column (no 4-cycles in H_s). So the Tanner graph has girth >= 6.
Decoding: normalised min-sum (alpha 0.8), flooding schedule, early stop on a zero syndrome, numba, all codewords of a
message in parallel. Messages longer than k bits are split into ceil(K/k) codewords; the last one is shortened (its
unused info bits are known zeros: not sent, decoded with a large positive LLR).
"""
from __future__ import annotations

import threading
from functools import lru_cache
from typing import List, Tuple

import numpy as np
from numba import njit, prange

try:
    from . import PARALLEL_LOCK
except ImportError:  # imported standalone
    PARALLEL_LOCK = threading.Lock()

N = 1944
SEED = 0x1D9C
ALPHA = 0.8
KNOWN_LLR = 1000.0
HIGH_FRACTION = 0.2
HIGH_WEIGHT = 8
LOW_WEIGHT = 3


class LdpcCode:
    def __init__(self, n: int, k: int, seed: int = SEED):
        self.n, self.k, self.m = n, k, n - k
        m = self.m
        weights = np.full(k, LOW_WEIGHT, dtype=np.int64)
        weights[: int(HIGH_FRACTION * k)] = HIGH_WEIGHT
        cols = _construct(m, weights, seed)
        self.cols: List[np.ndarray] = cols
        self.col_ptr = np.concatenate([[0], np.cumsum(weights)]).astype(np.int64)
        self.col_rows = np.concatenate(cols).astype(np.int64)            # info edges, column by column
        self.edge_col = np.repeat(np.arange(k), weights)
        # edge lists, grouped by check row: info edges then parity edges
        r = np.concatenate([self.col_rows, np.arange(m), np.arange(1, m)])
        v = np.concatenate([self.edge_col, k + np.arange(m), k + np.arange(m - 1)])
        order = np.lexsort((v, r))
        r, v = r[order], v[order]
        self.chk_var = v.astype(np.int32)
        self.chk_ptr = np.searchsorted(r, np.arange(m + 1)).astype(np.int32)
        eorder = np.argsort(v, kind="stable")
        self.var_edge = eorder.astype(np.int32)
        self.var_ptr = np.searchsorted(v[eorder], np.arange(n + 1)).astype(np.int32)

    def _hs(self, s: np.ndarray) -> np.ndarray:
        sel = s.astype(bool)[self.edge_col]
        return np.bincount(self.col_rows[sel], minlength=self.m) & 1

    def encode_block(self, s: np.ndarray) -> np.ndarray:
        """s: k info bits -> m parity bits."""
        return (np.cumsum(self._hs(s)) & 1).astype(np.uint8)

    def syndrome_ok(self, c: np.ndarray) -> bool:
        t = self._hs(c[: self.k])
        p = c[self.k:].astype(np.int64)
        acc = p.copy()
        acc[1:] ^= p[:-1]
        return bool(np.all((t ^ acc) == 0))


def _construct(m: int, weights: np.ndarray, seed: int) -> List[np.ndarray]:
    rng = np.random.RandomState(seed)
    deg = np.zeros(m, dtype=np.int64)
    used = set()
    cols: List[np.ndarray] = []
    for cw in weights:
        cw = int(cw)
        for _attempt in range(200):
            perm = rng.permutation(m)
            order = perm[np.argsort(deg[perm], kind="stable")]
            chosen: List[int] = []
            for r in order:
                r = int(r)
                ok = True
                for c in chosen:
                    if abs(r - c) <= 1 or (min(r, c), max(r, c)) in used:
                        ok = False
                        break
                if ok:
                    chosen.append(r)
                    if len(chosen) == cw:
                        break
            if len(chosen) == cw:
                break
        else:
            raise RuntimeError("LDPC construction failed")
        chosen.sort()
        for a in range(cw):
            deg[chosen[a]] += 1
            for b in range(a + 1, cw):
                used.add((chosen[a], chosen[b]))
        cols.append(np.array(chosen, dtype=np.int64))
    return cols


@lru_cache(maxsize=8)
def code_for_rate(num: int, den: int) -> LdpcCode:
    k = N * num // den
    return LdpcCode(N, k)


@njit(cache=True, nogil=True)
def _minsum(llr, chk_ptr, chk_var, var_ptr, var_edge, max_iter, alpha):
    n = llr.size
    m = chk_ptr.size - 1
    ne = chk_var.size
    c2v = np.zeros(ne, dtype=np.float32)
    v2c = np.empty(ne, dtype=np.float32)
    for e in range(ne):
        v2c[e] = llr[chk_var[e]]
    post = llr.copy()
    iters = 0
    for it in range(max_iter):
        iters = it + 1
        for c in range(m):
            a = chk_ptr[c]
            b = chk_ptr[c + 1]
            min1 = np.float32(1e30)
            min2 = np.float32(1e30)
            imin = -1
            sgn = 1
            for e in range(a, b):
                x = v2c[e]
                ax = abs(x)
                if x < 0:
                    sgn = -sgn
                if ax < min1:
                    min2 = min1
                    min1 = ax
                    imin = e
                elif ax < min2:
                    min2 = ax
            for e in range(a, b):
                s = sgn if v2c[e] >= 0 else -sgn
                mag = min2 if e == imin else min1
                c2v[e] = alpha * s * mag
        for v in range(n):
            tot = llr[v]
            for t in range(var_ptr[v], var_ptr[v + 1]):
                tot += c2v[var_edge[t]]
            post[v] = tot
            for t in range(var_ptr[v], var_ptr[v + 1]):
                e = var_edge[t]
                v2c[e] = tot - c2v[e]
        ok = True
        for c in range(m):
            par = 0
            for e in range(chk_ptr[c], chk_ptr[c + 1]):
                if post[chk_var[e]] < 0:
                    par ^= 1
            if par:
                ok = False
                break
        if ok:
            break
    return post, iters


@njit(cache=True, nogil=True, parallel=True)
def _minsum_batch(llr2, chk_ptr, chk_var, var_ptr, var_edge, max_iter, alpha):
    nb = llr2.shape[0]
    post2 = np.empty_like(llr2)
    iters = np.zeros(nb, dtype=np.int64)
    for b in prange(nb):
        post, it = _minsum(llr2[b], chk_ptr, chk_var, var_ptr, var_edge, max_iter, alpha)
        post2[b] = post
        iters[b] = it
    return post2, iters


def n_blocks(code: LdpcCode, n_info: int) -> int:
    return max(1, -(-n_info // code.k))


def coded_length(code: LdpcCode, n_info: int) -> int:
    return n_info + n_blocks(code, n_info) * code.m


def encode(code: LdpcCode, bits: np.ndarray) -> np.ndarray:
    bits = np.asarray(bits, dtype=np.uint8)
    out = []
    nb = n_blocks(code, bits.size)
    for b in range(nb):
        s = bits[b * code.k:(b + 1) * code.k]
        full = np.zeros(code.k, dtype=np.uint8)
        full[: s.size] = s
        out.append(s)
        out.append(code.encode_block(full))
    return np.concatenate(out)


def decode(code: LdpcCode, llr: np.ndarray, n_info: int, iterations: int = 50,
           hard: bool = False) -> Tuple[np.ndarray, int]:
    """Returns (info bits, total iterations used). All codewords of a message are decoded in parallel."""
    llr = np.clip(np.asarray(llr, dtype=np.float32), -50.0, 50.0)
    if hard:
        llr = np.sign(llr).astype(np.float32) * 2.0
    nb = n_blocks(code, n_info)
    full = np.empty((nb, code.n), dtype=np.float32)
    kbs = []
    pos = 0
    for b in range(nb):
        kb = min(code.k, n_info - b * code.k)
        kbs.append(kb)
        full[b, :kb] = llr[pos:pos + kb]
        full[b, kb:code.k] = KNOWN_LLR
        full[b, code.k:] = llr[pos + kb:pos + kb + code.m]
        pos += kb + code.m
    with PARALLEL_LOCK:
        post, its = _minsum_batch(full, code.chk_ptr, code.chk_var, code.var_ptr, code.var_edge, int(iterations),
                                  np.float32(ALPHA))
    out = np.concatenate([(post[b, :kbs[b]] < 0) for b in range(nb)]).astype(np.uint8)
    return out, int(its.sum())
