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
message in parallel. The flooding update is written in APP form (one pass over the edges per iteration). Messages longer than k bits are split into ceil(K/k) codewords; the last one is shortened (its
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
        self.max_deg = int(np.max(np.diff(self.chk_ptr)))
        # info part of H_s by rows (for the encoder): row r has info columns row_cols[row_ptr[r]:row_ptr[r + 1]]
        o = np.lexsort((self.edge_col, self.col_rows))
        self.row_cols = self.edge_col[o].astype(np.int64)
        self.row_ptr = np.searchsorted(self.col_rows[o], np.arange(m + 1)).astype(np.int64)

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
def _minsum(llr, chk_ptr, chk_var, max_iter, alpha, max_deg):
    """Normalised min-sum, flooding schedule, in "APP" form: each check reads v2c = post[v] - c2v[e] and adds its
    new message to the next posterior, so there is one pass over the edges per iteration (no variable-node pass).
    Same arithmetic, in the same order, as the textbook flooding decoder (v2c = llr + sum of the other c2v).
    The syndrome of the previous posterior is checked first (stopping at the first failing check)."""
    n = llr.size
    m = chk_ptr.size - 1
    ne = chk_var.size
    c2v = np.zeros(ne, dtype=np.float32)
    post = llr.copy()
    nxt = np.empty(n, dtype=np.float32)
    xs = np.empty(max_deg, dtype=np.float32)
    nalpha = -alpha
    iters = 0
    for it in range(max_iter):
        if it > 0:
            ok = True
            for c in range(m):
                par = 0
                for e in range(chk_ptr[c], chk_ptr[c + 1]):
                    par ^= post[chk_var[e]] < 0
                if par:
                    ok = False
                    break
            if ok:
                break
        iters = it + 1
        for v in range(n):
            nxt[v] = llr[v]
        for c in range(m):
            a = chk_ptr[c]
            b = chk_ptr[c + 1]
            min1 = np.float32(1e30)
            min2 = np.float32(1e30)
            imin = -1
            par = 0
            # branch-free (selects, no data-dependent jumps): ~1.5-1.9x faster on noisy blocks
            for e in range(a, b):
                x = post[chk_var[e]] - c2v[e]
                xs[e - a] = x
                ax = abs(x)
                par ^= x < 0
                lt1 = ax < min1
                min2 = min1 if lt1 else (ax if ax < min2 else min2)
                imin = e if lt1 else imin
                min1 = ax if lt1 else min1
            for e in range(a, b):
                mag = min2 if e == imin else min1
                # sign = product of the other messages' signs; alpha * mag rounds like the float64 product
                cv = (nalpha if par ^ (xs[e - a] < 0) else alpha) * mag
                c2v[e] = cv
                nxt[chk_var[e]] += cv
        tmp = post
        post = nxt
        nxt = tmp
    return post, iters


@njit(cache=True, nogil=True, parallel=True)
def _minsum_batch(llr2, chk_ptr, chk_var, max_iter, alpha, max_deg):
    nb = llr2.shape[0]
    post2 = np.empty_like(llr2)
    iters = np.zeros(nb, dtype=np.int64)
    for b in prange(nb):
        post, it = _minsum(llr2[b], chk_ptr, chk_var, max_iter, alpha, max_deg)
        post2[b] = post
        iters[b] = it
    return post2, iters


@njit(cache=True, nogil=True)
def _assemble(llr, n_info, k, m, nb, known, clip, hard):
    """Received soft values -> (nb, n) codeword LLRs; shortened info positions get `known`."""
    n = k + m
    full = np.empty((nb, n), dtype=np.float32)
    pos = 0
    for b in range(nb):
        kb = min(k, n_info - b * k)
        for i in range(n):
            if i < kb or i >= k:
                v = min(max(llr[pos], -clip), clip)
                if hard:
                    v = np.float32(2.0) * (np.float32(1.0) if v > 0 else (np.float32(-1.0) if v < 0 else v))
                full[b, i] = v
                pos += 1
            else:
                full[b, i] = known
    return full


@njit(cache=True, nogil=True)
def _hard_info(post, n_info, k):
    out = np.empty(n_info, dtype=np.uint8)
    i = 0
    for b in range(post.shape[0]):
        row = post[b]
        for j in range(min(k, n_info - i)):
            out[i] = row[j] < 0
            i += 1
    return out


@njit(cache=True, nogil=True)
def _encode_all(bits, k, m, row_ptr, row_cols, n_out):
    """All codewords of a message: [info bits of block b (shortened if last), m parity bits] for each block.

    Parity: t = H_s s row by row (a gather of the row's info bits, no branches), then the accumulator p_i = p_{i-1} ^ t_i.
    """
    n_info = bits.size
    nb = max(1, (n_info + k - 1) // k)
    out = np.empty(n_out, dtype=np.uint8)
    s = np.zeros(k, dtype=np.uint8)
    pos = 0
    for b in range(nb):
        kb = min(k, n_info - b * k)
        for j in range(kb):
            s[j] = bits[b * k + j]
            out[pos + j] = s[j]
        for j in range(kb, k):
            s[j] = 0
        pos += kb
        acc = 0
        for r in range(m):
            t = 0
            for e in range(row_ptr[r], row_ptr[r + 1]):
                t ^= s[row_cols[e]]
            acc ^= t
            out[pos + r] = acc
        pos += m
    return out


def n_blocks(code: LdpcCode, n_info: int) -> int:
    return max(1, -(-n_info // code.k))


def coded_length(code: LdpcCode, n_info: int) -> int:
    return n_info + n_blocks(code, n_info) * code.m


def encode(code: LdpcCode, bits: np.ndarray) -> np.ndarray:
    bits = np.ascontiguousarray(bits, dtype=np.uint8)
    return _encode_all(bits, code.k, code.m, code.row_ptr, code.row_cols, coded_length(code, bits.size))


def decode(code: LdpcCode, llr: np.ndarray, n_info: int, iterations: int = 50,
           hard: bool = False) -> Tuple[np.ndarray, int]:
    """Returns (info bits, total iterations used). All codewords of a message are decoded in parallel."""
    llr = np.ascontiguousarray(llr, dtype=np.float32)
    nb = n_blocks(code, n_info)
    if llr.size < coded_length(code, n_info):
        raise ValueError(f"need {coded_length(code, n_info)} LLRs, got {llr.size}")
    full = _assemble(llr, int(n_info), code.k, code.m, nb, np.float32(KNOWN_LLR), np.float32(50.0), bool(hard))
    with PARALLEL_LOCK:
        post, its = _minsum_batch(full, code.chk_ptr, code.chk_var, int(iterations), np.float32(ALPHA),
                                  code.max_deg)
    return _hard_info(post, int(n_info), code.k), int(its.sum())
