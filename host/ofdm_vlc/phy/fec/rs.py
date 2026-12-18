"""Reed-Solomon RS(255,223) over GF(256), as the outer code of the concatenated RS + convolutional scheme.

GF(2^8) with primitive polynomial x^8+x^4+x^3+x^2+1 (0x11D), alpha = 2, first consecutive root alpha^0,
32 parity bytes: corrects up to 16 byte errors per codeword. Shortened codewords (fewer than 223 data bytes) are
handled as if padded with leading zeros. Decoder: syndromes, Berlekamp-Massey, Chien search, Forney (numba).
"""
from __future__ import annotations

from typing import List, Tuple

import numpy as np
from numba import njit

NPAR = 32
NDATA = 223
NMAX = 255
PRIM = 0x11D


def _gf_tables():
    exp = np.zeros(512, dtype=np.int32)
    log = np.zeros(256, dtype=np.int32)
    x = 1
    for i in range(255):
        exp[i] = x
        log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= PRIM
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


EXP, LOG = _gf_tables()


def _gmul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return int(EXP[LOG[a] + LOG[b]])


def _generator() -> np.ndarray:
    g = [1]
    for i in range(NPAR):
        root = int(EXP[i])
        ng = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            ng[j] ^= c                      # c * x
            ng[j + 1] ^= _gmul(c, root)     # c * root
        g = ng
    return np.array(g, dtype=np.int32)      # g[0] = 1 (x^32 coefficient) ... g[32]


GEN = _generator()


@njit(cache=True, nogil=True)
def _encode(msg, gen, exp, log):
    reg = np.zeros(32, dtype=np.int32)
    for d in msg:
        fb = d ^ reg[0]
        for j in range(31):
            reg[j] = reg[j + 1] ^ (0 if fb == 0 or gen[j + 1] == 0 else exp[log[fb] + log[gen[j + 1]]])
        reg[31] = 0 if fb == 0 or gen[32] == 0 else exp[log[fb] + log[gen[32]]]
    return reg


@njit(cache=True, nogil=True)
def _gm(a, b, exp, log):
    if a == 0 or b == 0:
        return 0
    return exp[log[a] + log[b]]


@njit(cache=True, nogil=True)
def _ginv(a, exp, log):
    return exp[255 - log[a]]


@njit(cache=True, nogil=True)
def _decode(cw, exp, log):
    """cw: received codeword (n <= 255 bytes, high-degree first). Returns (corrected, n_errors or -1)."""
    n = cw.size
    out = cw.copy()
    synd = np.zeros(32, dtype=np.int32)
    nz = False
    for j in range(32):
        s = 0
        aj = exp[j]
        for i in range(n):
            s = _gm(s, aj, exp, log) ^ cw[i]
        synd[j] = s
        if s != 0:
            nz = True
    if not nz:
        return out, 0
    # Berlekamp-Massey
    lam = np.zeros(33, dtype=np.int32)
    lam[0] = 1
    bpoly = np.zeros(33, dtype=np.int32)
    bpoly[0] = 1
    L = 0
    mshift = 1
    bval = 1
    for r in range(32):
        d = synd[r]
        for i in range(1, L + 1):
            d ^= _gm(lam[i], synd[r - i], exp, log)
        if d == 0:
            mshift += 1
        elif 2 * L <= r:
            tmp = lam.copy()
            coef = _gm(d, _ginv(bval, exp, log), exp, log)
            for i in range(33 - mshift):
                lam[i + mshift] ^= _gm(coef, bpoly[i], exp, log)
            L = r + 1 - L
            bpoly = tmp
            bval = d
            mshift = 1
        else:
            coef = _gm(d, _ginv(bval, exp, log), exp, log)
            for i in range(33 - mshift):
                lam[i + mshift] ^= _gm(coef, bpoly[i], exp, log)
            mshift += 1
    if L > 16:
        return out, -1
    # Omega = S * Lambda mod x^32
    omega = np.zeros(32, dtype=np.int32)
    for i in range(32):
        v = 0
        for j in range(0, i + 1):
            if j <= L:
                v ^= _gm(lam[j], synd[i - j], exp, log)
        omega[i] = v
    # Chien search over the real positions: byte i has degree e = n-1-i, locator X = alpha^e
    found = 0
    for i in range(n):
        e = n - 1 - i
        xinv_log = (255 - e) % 255          # X^-1 = alpha^-e
        v = 0
        for j in range(L + 1):
            if lam[j] != 0:
                v ^= exp[(log[lam[j]] + j * xinv_log) % 255]
        if v == 0:
            # Forney with first root alpha^0: err = X * Omega(X^-1) / Lambda'(X^-1)
            num = 0
            for j in range(32):
                if omega[j] != 0:
                    num ^= exp[(log[omega[j]] + j * xinv_log) % 255]
            den = 0
            for j in range(1, L + 1, 2):
                if lam[j] != 0:
                    den ^= exp[(log[lam[j]] + (j - 1) * xinv_log) % 255]
            if den == 0:
                return out, -1
            val = _gm(_gm(exp[e % 255], num, exp, log), _ginv(den, exp, log), exp, log)
            out[i] ^= val
            found += 1
    if found != L:
        return cw.copy(), -1
    return out, found


def encode_block(data: np.ndarray) -> np.ndarray:
    """data: <= 223 bytes -> data + 32 parity bytes."""
    data = np.asarray(data, dtype=np.int32)
    if data.size > NDATA:
        raise ValueError("RS block too long")
    par = _encode(data, GEN, EXP, LOG)
    return np.concatenate([data, par]).astype(np.uint8)


def decode_block(cw: np.ndarray) -> Tuple[np.ndarray, int]:
    """cw: data + 32 parity bytes. Returns (data bytes, corrected count or -1 on failure)."""
    out, nerr = _decode(np.asarray(cw, dtype=np.int32), EXP, LOG)
    return out[:-NPAR].astype(np.uint8), int(nerr)


def block_sizes(n_bytes: int) -> List[int]:
    nb = max(1, -(-n_bytes // NDATA))
    sizes = [NDATA] * (nb - 1)
    sizes.append(n_bytes - NDATA * (nb - 1))
    return sizes


def interleave_order(lengths: List[int]) -> np.ndarray:
    """Byte order for a column-wise read of codewords stored row after row (rows may differ in length)."""
    offs = np.concatenate([[0], np.cumsum(lengths)[:-1]])
    order = []
    for col in range(max(lengths)):
        for row, ln in enumerate(lengths):
            if col < ln:
                order.append(offs[row] + col)
    return np.array(order, dtype=np.int64)
