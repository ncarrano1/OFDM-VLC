"""numba kernels for the receiver's per-sample and per-symbol work (used by demodulator.py).

Each kernel replaces a chain of numpy passes with one loop, so the demodulator keeps up with 10 MSPS on this Mac
(x86_64 Python under Rosetta). They compute the same quantities as the numpy code they replace; where the
arithmetic order is the same (DC blocker, Schmidl-Cox sums) the results are bit-identical.
"""
from __future__ import annotations

import numpy as np
from numba import njit

from .qam import _PAM, _SCALE

SCALE_BY_BITS = np.zeros(7, dtype=np.float64)
for _b, _s in _SCALE.items():
    SCALE_BY_BITS[_b] = _s


@njit(cache=True, nogil=True)
def dc_block(codes, z, a, out):
    """MS9280 codes -> (code - 512) / 512, DC-blocked by y = x - x[-1] + a y[-1], written to out (float32).

    Same arithmetic as scipy.signal.lfilter([1, -1], [1, -a], x, zi=[z]) in float64 (transposed direct form II).
    Returns the new filter state.
    """
    for i in range(codes.size):
        xv = np.float64((np.float32(codes[i]) - np.float32(512.0)) * np.float32(1.0 / 512.0))
        y = z + xv
        z = -xv + a * y
        out[i] = np.float32(y)
    return z


@njit(cache=True, nogil=True)
def sc_scan(x, s0, last, L, W, thr, min_run):
    """Schmidl-Cox metric M = P / R over window starts s0..last, stopping at the first decision.

    P_i = sum_{k<W} x[i+k] x[i+k+L], R_i = sum_{k<W} x[i+k+L]^2 (float64 prefix sums from s0, as numpy's cumsum).
    A window is "above" when M > thr and R > 1e-9 W. Returns (code, r0, r1, peak), indices relative to s0:
      code 1: first run [r0, r1) of >= min_run windows, peak = max M in it;
      code 2: a run [r0, ...) still open at the last window (wait for more samples);
      code 0: nothing; r1 = number of windows scanned.
    """
    n = last - s0 + 1
    if n <= 0:
        return 0, 0, 0, 0.0
    cp = np.empty(n + W, dtype=np.float64)
    ce = np.empty(n + W, dtype=np.float64)
    cp[0] = 0.0
    ce[0] = 0.0
    for k in range(1, W + 1):
        u = np.float64(x[s0 + k - 1])
        v = np.float64(x[s0 + k - 1 + L])
        cp[k] = cp[k - 1] + u * v
        ce[k] = ce[k - 1] + v * v
    rmin = 1e-9 * W
    r0 = -1
    peak = 0.0
    for i in range(n):
        if i > 0:
            k = i + W
            u = np.float64(x[s0 + k - 1])
            v = np.float64(x[s0 + k - 1 + L])
            cp[k] = cp[k - 1] + u * v
            ce[k] = ce[k - 1] + v * v
        P = cp[i + W] - cp[i]
        R = ce[i + W] - ce[i]
        M = P / max(R, 1e-12)
        if M > thr and R > rmin:
            if r0 < 0:
                r0 = i
                peak = M
            elif M > peak:
                peak = M
        elif r0 >= 0:
            if i - r0 >= min_run:
                return 1, r0, i, peak
            r0 = -1
    if r0 >= 0:
        return 2, r0, n, peak
    return 0, 0, n, 0.0


@njit(cache=True, nogil=True)
def gather_windows(x, starts, n_fft):
    """(n, n_fft) float64 FFT input: x[starts[s] + k]."""
    out = np.empty((starts.size, n_fft), dtype=np.float64)
    for s in range(starts.size):
        a = starts[s]
        for k in range(n_fft):
            out[s, k] = x[a + k]
    return out


@njit(cache=True, nogil=True)
def equalize(Y, k0, inv_h, tau, n_fft):
    """Z[s, i] = Y[s, k0 + i] * inv_h[i] * exp(-2j pi tau[s] (k0 + i) / n_fft) (contiguous subcarriers k0...).

    The phase ramp uses a complex recurrence per symbol, re-anchored every 32 subcarriers.
    """
    n_sym = Y.shape[0]
    n = inv_h.size
    Z = np.empty((n_sym, n), dtype=np.complex128)
    for s in range(n_sym):
        th = -2.0 * np.pi * tau[s] / n_fft
        st = complex(np.cos(th), np.sin(th))
        c = complex(1.0, 0.0)
        for i in range(n):
            if (i & 31) == 0:
                a = th * (k0 + i)
                c = complex(np.cos(a), np.sin(a))
            Z[s, i] = Y[s, k0 + i] * inv_h[i] * c
            c = c * st
    return Z


@njit(cache=True, nogil=True, fastmath=True)
def demap_deinterleave(Z, data_pos, inv, cbits, offs, inv_perm, ncbps, n_coded, scale_by_bits, out):
    """Max-log LLRs of every data subcarrier, written straight to their de-interleaved coded positions.

    Z (n_sym, n_used) equalised points; data subcarrier j is Z[:, data_pos[j]], carries cbits[j] bits in slots
    offs[j] .. offs[j] + cbits[j] - 1 of its symbol, weighted by inv[j] = 1 / sigma^2. Slot q of symbol s holds coded
    bit s * ncbps + inv_perm[q]; positions >= n_coded (padding) are dropped. Same closed-form max-log formulas as
    qam.demap (I bits first, then Q bits; llr > 0 means 0).
    """
    n_sym = Z.shape[0]
    nd = data_pos.size
    for s in range(n_sym):
        base = s * ncbps
        if base >= n_coded:
            break
        for j in range(nd):
            b = cbits[j]
            if b == 0:
                continue
            z = Z[s, data_pos[j]]
            w = inv[j]
            q0 = offs[j]
            if b == 1:
                v = -4.0 * z.real * w
                p = base + inv_perm[q0]
                if p < n_coded:
                    out[p] = v
                continue
            half = b // 2
            sc = scale_by_bits[b]
            ws = w * sc * sc
            inv_s = 1.0 / sc
            for dim in range(2):
                y = z.real if dim == 0 else z.imag
                u = abs(y) * inv_s
                sg = 1.0 if y >= 0 else -1.0
                o = q0 + dim * half
                if half == 1:
                    v0 = -4.0 * u * sg * ws
                    p = base + inv_perm[o]
                    if p < n_coded:
                        out[p] = v0
                    continue
                up = (u + 1.0) * (u + 1.0)
                s1 = (u - 1.0) * (u - 1.0)
                s3 = (u - 3.0) * (u - 3.0)
                if half == 2:
                    v0 = -sg * (up - min(s1, s3)) * ws
                    v1 = (s1 - s3) * ws
                    p = base + inv_perm[o]
                    if p < n_coded:
                        out[p] = v0
                    p = base + inv_perm[o + 1]
                    if p < n_coded:
                        out[p] = v1
                else:
                    s5 = (u - 5.0) * (u - 5.0)
                    s7 = (u - 7.0) * (u - 7.0)
                    m13 = min(s1, s3)
                    m57 = min(s5, s7)
                    v0 = -sg * (up - min(m13, m57)) * ws
                    v1 = (m13 - m57) * ws
                    v2 = (min(s3, s5) - min(s1, s7)) * ws
                    p = base + inv_perm[o]
                    if p < n_coded:
                        out[p] = v0
                    p = base + inv_perm[o + 1]
                    if p < n_coded:
                        out[p] = v1
                    p = base + inv_perm[o + 2]
                    if p < n_coded:
                        out[p] = v2


@njit(cache=True, nogil=True)
def count_hard_errors(llr, ref):
    """Number of positions where the hard decision of llr (llr < 0 means 1) differs from the ref bit."""
    e = 0
    for i in range(ref.size):
        if (llr[i] < 0) != (ref[i] != 0):
            e += 1
    return e


@njit(cache=True, nogil=True)
def code_stats(c, lo, hi):
    """Over c[lo:hi]: (n, sum, sum of squares, min, max, samples at 0 or 1023)."""
    s = 0.0
    s2 = 0.0
    mn = 1 << 30
    mx = -(1 << 30)
    nclip = 0
    lo = max(lo, 0)
    hi = min(max(hi, 0), c.size)
    for i in range(lo, hi):
        v = np.int64(c[i])
        s += v
        s2 += v * v
        if v < mn:
            mn = v
        if v > mx:
            mx = v
        if v <= 0 or v >= 1023:
            nclip += 1
    return max(hi - lo, 0), s, s2, mn, mx, nclip


# PAM levels by bits per dimension (qam._PAM), padded to 8 entries
PAM_TABLE = np.zeros((4, 8), dtype=np.float64)
for _h, _lv in _PAM.items():
    PAM_TABLE[_h, :_lv.size] = _lv


@njit(cache=True, nogil=True)
def ref_points(bits, ns, ncbps, cbits, offs, inv_perm, pam, scale_by_bits):
    """Ideal points (ns, n_data) complex64 of coded bits `bits` (ns * ncbps, coded order, padding included).

    Data subcarrier j of symbol s carries slots offs[j] .. offs[j] + cbits[j] - 1; slot q holds coded bit
    s * ncbps + inv_perm[q]. Same values as modulator.build_points(coded_rows(...)) (qam.map_bits, complex64).
    """
    nd = cbits.size
    out = np.zeros((ns, nd), dtype=np.complex64)
    for s in range(ns):
        base = s * ncbps
        for j in range(nd):
            b = cbits[j]
            if b == 0:
                continue
            q0 = offs[j]
            if b == 1:
                out[s, j] = complex(2.0 * bits[base + inv_perm[q0]] - 1.0, 0.0)
                continue
            half = b // 2
            ii = 0
            iq = 0
            for t in range(half):
                ii = (ii << 1) | bits[base + inv_perm[q0 + t]]
                iq = (iq << 1) | bits[base + inv_perm[q0 + half + t]]
            sc = scale_by_bits[b]
            out[s, j] = complex(np.float32(pam[half, ii] * sc), np.float32(pam[half, iq] * sc))
    return out
