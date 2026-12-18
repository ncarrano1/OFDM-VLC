"""Streaming DCO-OFDM receiver: MS9280 codes -> RxFrame.

Per frame:
  1. Detection: Schmidl-Cox autocorrelation at lag 64 over a 128-sample window on the DC-blocked signal; a run of
     >= 48 samples above 0.55 marks an STF (works for either signal polarity).
  2. Fine timing: cross-correlation with the two LTF symbols (|.|, so the RX inversion does not matter).
  3. Channel: mean of the two LTF FFTs (smoothed across subcarriers after removing the mean delay);
     per-subcarrier noise from their difference.
  4. SIGNAL header (2 BPSK symbols, conv r=1/2, CRC-16) gives modulation, FEC, length, seq, flags.
  5. Data: FFT windows placed with the tracked sampling-clock offset; pilots measure the residual timing drift
     (differential phase between symbols, then a per-symbol fit), a line fit gives the correction and the new
     clock-offset estimate; if the windows drifted more than 3 samples they are re-placed and the FFTs redone.
  6. Max-log soft demapping with per-subcarrier CSI, deinterleave, FEC decode, descramble, CRC-32.

Speed: the per-sample and per-point loops (DC blocker, Schmidl-Cox scan, FFT window gather, equalisation,
demapping + de-interleaving, error counts, level statistics) are numba kernels in rxkernels.py, and the sample buffer
grows in place, so feed() keeps up with 10 MSPS in every mode on the reference Mac (tools/bench_phy.py).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional

import numpy as np

from . import rxkernels as K
from .fec import FEC_SCHEMES
from .framing import (Header, bits_to_bytes, bytes_to_bits, crc32, header_decode, interleaver, pad_bits,
                      prbs_payload, scrambler_bits)
from .modulator import carrier_bits, frame_layout, slot_groups
from .params import FLAG_BERTEST, LOADING_BITS, MAX_LENGTH, MOD_LOADED, MODULATIONS, PhyConfig, layout
from .preamble import preamble_for
from .qam import hard_decision

MAX_POINTS = 4000
SNR_SYMBOLS = 64
DC_BLOCK_A = 0.999
BUF_MIN = 1 << 18             # initial sample-buffer capacity (grows as needed)


@dataclass
class RxFrame:
    ok: bool
    header_ok: bool
    payload: Optional[bytes]
    modulation: int
    fec: int
    loading_table: int
    seq: int
    flags: int
    length: int
    n_symbols: int
    subcarriers: np.ndarray
    snr_db: np.ndarray
    snr_avg_db: float
    evm_db: float
    points: np.ndarray
    bits_per_point: np.ndarray
    ber_pre: Optional[float]
    ber_post: Optional[float]
    bits_pre: int
    errors_pre: int
    bits_post: int
    errors_post: int
    rx_level_dbfs: float
    clip_fraction: float
    sfo_ppm: float                   # tracked sampling-clock offset, TX relative to RX (smoothed over frames)
    start_index: int
    fec_iterations: int = 0          # LDPC iterations used (0 for other codes)
    timing_drift: float = 0.0        # samples of sampling-clock drift across the frame
    extra: Dict[str, float] = field(default_factory=dict)
    # ---- live metrics (optional, additive)
    channel_db: np.ndarray = field(default_factory=lambda: np.zeros(0, np.float32))     # 20log10|H| per used sc
    channel_phase: np.ndarray = field(default_factory=lambda: np.zeros(0, np.float32))  # rad, mean delay removed
    channel_delay: float = 0.0       # samples: mean delay removed from channel_phase (incl. the FFT backoff)
    noise_db: np.ndarray = field(default_factory=lambda: np.zeros(0, np.float32))       # 10log10 noise per used sc
    evm_per_sc_db: np.ndarray = field(default_factory=lambda: np.zeros(0, np.float32))  # per used sc
    timing_offset: float = 0.0       # samples: fine (LTF) timing minus the coarse (STF) estimate
    sync_metric: float = 0.0         # Schmidl-Cox metric peak on the STF (1.0 = noiseless)
    rx_dc_offset: float = 0.0        # mean ADC code over the frame minus 512
    peak_to_rms_db: float = 0.0      # received frame peak / RMS (AC part)
    fec_corrected_bits: int = 0      # coded-bit errors the decoder fixed (frames that passed the CRC)
    decode_time_s: float = 0.0       # DSP wall time spent on this frame (header + data + FEC)
    header_snr_db: float = 0.0       # SNR on the SIGNAL symbols (BPSK, decision directed)


@lru_cache(maxsize=64)
def _inv_perm(n: int) -> np.ndarray:
    """Inverse of framing.interleaver(n): slot q of a symbol carries coded bit inv[q] of that symbol."""
    inv = np.empty(n, dtype=np.int64)
    inv[interleaver(n)] = np.arange(n)
    return inv


def _smooth(v: np.ndarray, w: int) -> np.ndarray:
    """Moving average with edge normalisation (works for complex)."""
    if w <= 1:
        return v
    k = np.ones(w)
    num = np.convolve(v, k, mode="same")
    den = np.convolve(np.ones(v.size), k, mode="same")
    return num / den


class Demodulator:
    def __init__(self, cfg: PhyConfig = None, soft_decisions: bool = True, ldpc_iterations: int = 50):
        self.cfg = cfg or PhyConfig()
        self.lay = layout(self.cfg)
        self.pre = preamble_for(self.cfg.key())
        self.soft = soft_decisions
        self.ldpc_iterations = ldpc_iterations
        self.threshold = 0.55
        self.min_run = 48
        self.h_smooth = 5
        self.noise_smooth = 9
        # detected == preambles (both kept); processing_time_s / (samples / fs) = real-time load
        self.stats: Dict[str, float] = {"detected": 0, "preambles": 0, "header_fail": 0, "crc_fail": 0, "ok": 0,
                                        "unknown_table": 0, "lost": 0, "false_alarm": 0, "samples": 0,
                                        "processing_time_s": 0.0}
        self._tables: Dict[int, np.ndarray] = {}
        self._delta = 0.0           # RX samples per TX sample - 1 (tracked sampling-clock offset)
        self._ltf_energy = float(np.sum(self.pre.ltf_ref2 ** 2))
        lay = self.lay
        if lay.used.size and not np.array_equal(lay.used, np.arange(lay.used[0], lay.used[0] + lay.used.size)):
            raise ValueError("used subcarriers must be contiguous")
        self.reset()

    # ---------------------------------------------------------------- public
    def reset(self) -> None:
        self._sync_info = (0.0, 0.0)
        # samples live in growable buffers; _x / _c are views of the live part [_off, _off + _len)
        self._xbuf = np.zeros(BUF_MIN, dtype=np.float32)
        self._cbuf = np.zeros(BUF_MIN, dtype=np.int16)
        self._off = 0
        self._len = 0
        self._views()
        self._base = 0
        self._search = 0
        self._zi = 0.0
        self._pending = None
        self._stats_memo = None

    def set_loading(self, table_id: int, bits: np.ndarray) -> None:
        bits = np.asarray(bits, dtype=np.int64)
        if bits.shape != (self.lay.n_data,) or not np.all(np.isin(bits, LOADING_BITS)):
            raise ValueError(f"loading table needs {self.lay.n_data} entries from {LOADING_BITS}")
        self._tables[int(table_id)] = bits.copy()

    @property
    def sfo_ppm(self) -> float:
        return -self._delta * 1e6

    def feed(self, codes: np.ndarray, gap_before: bool = False, first_index: Optional[int] = None) -> List[RxFrame]:
        t_start = time.perf_counter()
        codes = np.asarray(codes)
        self.stats["samples"] += int(codes.size)
        self._stats_memo = None
        if gap_before:
            if self._pending is not None:
                self.stats["lost"] += 1
            nxt = self._base + self._x.size
            self.reset()
            self._base = nxt
        if first_index is not None and self._x.size == 0:
            self._base = int(first_index)
            self._search = max(self._search, self._base)
        if codes.size:
            self._append(codes.ravel())
        frames: List[RxFrame] = []
        while True:
            if self._pending is None:
                t = self._detect()
                if t is None:
                    break
                self._pending = {"stage": "header", "t": t, "sync": self._sync_info}
            st = self._pending["stage"]
            if st == "header":
                res = self._header()
                if res == "wait":
                    break
                if isinstance(res, RxFrame):
                    frames.append(res)
            elif st == "data":
                res = self._data()
                if res is None:
                    break
                frames.append(res)
        self._trim()
        self.stats["processing_time_s"] += time.perf_counter() - t_start
        return frames

    # ---------------------------------------------------------------- buffer helpers
    def _views(self) -> None:
        self._x = self._xbuf[self._off:self._off + self._len]
        self._c = self._cbuf[self._off:self._off + self._len]

    def _append(self, codes: np.ndarray) -> None:
        """DC-block the new codes into the sample buffer (amortised O(1) per sample: no full-buffer copies)."""
        n = codes.size
        if self._off + self._len + n > self._xbuf.size:
            need = self._len + n
            if 2 * need > self._xbuf.size:          # grow
                cap = max(2 * need, BUF_MIN)
                xb = np.empty(cap, dtype=np.float32)
                cb = np.empty(cap, dtype=np.int16)
            else:                                    # compact in place
                xb, cb = self._xbuf, self._cbuf
            xb[:self._len] = self._x.copy() if xb is self._xbuf else self._x
            cb[:self._len] = self._c.copy() if cb is self._cbuf else self._c
            self._xbuf, self._cbuf, self._off = xb, cb, 0
        a = self._off + self._len
        self._zi = K.dc_block(codes, float(self._zi), DC_BLOCK_A, self._xbuf[a:a + n])
        self._cbuf[a:a + n] = codes
        self._len += n
        self._views()

    def _trim(self) -> None:
        keep_from = self._search
        if self._pending is not None:
            keep_from = min(keep_from, self._pending["t"] - self.lay.ltf_cp - self.lay.stf_len - 64)
        drop = keep_from - self._base - 64
        if drop > 0:
            drop = min(drop, self._len)
            self._off += drop
            self._len -= drop
            self._base += drop
            self._views()

    def _loc(self, abs_index: float) -> int:
        return int(abs_index) - self._base

    # ---------------------------------------------------------------- detection
    def _detect(self) -> Optional[int]:
        """Schmidl-Cox scan from the search position; the numba scan stops at the first run, so a frame that
        follows another one costs a few hundred samples of scanning, not the whole buffer."""
        lay = self.lay
        L, W = lay.sc_lag, lay.sc_win
        x = self._x
        while True:
            s0 = max(0, self._search - self._base)
            last = x.size - L - W               # last window start with complete data
            if last - s0 < self.min_run + 8:
                return None
            code, r0, r1, peak = K.sc_scan(x, s0, last, L, W, self.threshold, self.min_run)
            if code == 0:
                self._search = self._base + s0 + max(0, r1 - self.min_run)
                return None
            if code == 2:                      # run still open at the end: wait for more samples
                self._search = self._base + s0 + r0
                return None
            coarse = s0 + (r0 + r1) // 2 - (lay.stf_len - L - W) // 2
            t_nom = coarse + lay.stf_len + lay.ltf_cp
            need = t_nom + 48 + 2 * lay.n_fft
            if need > x.size:
                self._search = self._base + s0 + r0
                return None
            a0 = max(0, t_nom - 48)
            win = x[a0:need].astype(np.float64)
            c = np.correlate(win, self.pre.ltf_ref2, mode="valid")
            k = int(np.argmax(np.abs(c)))
            t = a0 + k
            self._sync_info = (float(peak), float(t - t_nom))
            seg2 = x[t:t + 2 * lay.n_fft].astype(np.float64)
            q = abs(c[k]) / (np.sqrt(np.sum(seg2 * seg2) * self._ltf_energy) + 1e-12)
            self.stats["detected"] += 1
            self.stats["preambles"] += 1
            self._search = self._base + s0 + r1
            if q < 0.2:
                self.stats["false_alarm"] += 1
                continue
            return self._base + t

    # ---------------------------------------------------------------- per-frame stages
    def _rfft_at(self, starts: np.ndarray) -> np.ndarray:
        """Full rfft (n, n_fft/2 + 1) of n_fft samples at local start indices."""
        win = K.gather_windows(self._x, np.ascontiguousarray(starts, dtype=np.int64), self.lay.n_fft)
        return np.fft.rfft(win, axis=1)

    def _fft_at(self, starts: np.ndarray) -> np.ndarray:
        """FFT of n_fft samples at local start indices -> (n, n_used) complex."""
        return self._rfft_at(starts)[:, self.lay.used]

    def _channel(self, t: int):
        lay = self.lay
        bo = lay.backoff
        Y = self._fft_at(np.array([t - bo, t + lay.n_fft - bo]))
        H = 0.5 * (Y[0] + Y[1]) * self.pre.ltf_freq
        nv = 0.5 * np.abs(Y[0] - Y[1]) ** 2
        # smooth H after removing the mean delay (linear phase across subcarriers)
        rot = np.angle(np.sum(H[1:] * np.conj(H[:-1])))
        ph = np.exp(-1j * rot * np.arange(lay.n_used))
        Hs = _smooth(H * ph, self.h_smooth) / ph
        nv = np.maximum(_smooth(nv, self.noise_smooth), 1e-12)
        return Hs, nv

    def _sig_llr(self, t: int, H: np.ndarray, nv: np.ndarray):
        lay = self.lay
        bo = lay.backoff
        starts = t + 2 * lay.n_fft + np.arange(lay.n_sig_sym) * lay.sym_len + lay.n_cp - bo
        Z = self._fft_at(starts) / H
        P = self.pre.pilots(np.arange(lay.n_sig_sym))
        Z = self._fix_slope(Z, P)
        w = (np.abs(H) ** 2 / nv)[lay.data_pos]
        zd = Z[:, lay.data_pos]
        llr = (-4.0 * zd.real * w[None, :]).ravel()
        return llr, zd

    def _fix_slope(self, Z: np.ndarray, P: np.ndarray) -> np.ndarray:
        """Remove a per-symbol linear phase measured on the pilots (small residual timing)."""
        lay = self.lay
        k = lay.pilots.astype(float)
        zp = Z[:, lay.pilot_pos] * P
        ang = np.angle(zp)
        r = (ang * k[None, :]).sum(axis=1) / ((2 * np.pi / lay.n_fft) * np.sum(k * k))
        return Z * np.exp(-2j * np.pi * np.outer(r, lay.used) / lay.n_fft)

    def _code_stats(self, a: int, b: int):
        """(n, mean, rms of the AC part, peak |AC|, clip fraction) of the ADC codes in [a, b) (local indices)."""
        key = (int(a) + self._base, int(b) + self._base)
        if self._stats_memo is not None and self._stats_memo[0] == key:
            return self._stats_memo[1]
        n, s, s2, mn, mx, nclip = K.code_stats(self._c, int(a), int(b))
        if n == 0:
            res = (0, 0.0, 0.0, 0.0, 0.0)
        else:
            mean = s / n
            rms = float(np.sqrt(max(s2 / n - mean * mean, 0.0)))
            res = (n, mean, rms, max(mx - mean, mean - mn), nclip / n)
        self._stats_memo = (key, res)
        return res

    def _level(self, a: int, b: int):
        n, _mean, rms, _peak, clip = self._code_stats(a, b)
        if n == 0:
            return -99.0, 0.0
        return 20 * np.log10(max(rms / 512.0, 1e-6)), float(clip)

    def _header(self):
        lay = self.lay
        t_abs = self._pending["t"]
        t = self._loc(t_abs)
        need = t + 2 * lay.n_fft + lay.sig_len + 8
        if need > self._x.size:
            return "wait"
        t0 = time.perf_counter()
        H, nv = self._channel(t)
        llr, zd = self._sig_llr(t, H, nv)
        hdr = header_decode(llr)
        sig = zd.ravel()
        hsnr = float(-10 * np.log10(max(float(np.mean(np.abs(sig - np.where(sig.real >= 0, 1.0, -1.0)) ** 2)),
                                        1e-6)))
        sync = self._pending.get("sync", (0.0, 0.0))
        valid = (hdr is not None and hdr.modulation in MODULATIONS and hdr.fec in FEC_SCHEMES
                 and hdr.length <= min(self.cfg.max_payload, MAX_LENGTH))
        if not valid:
            self.stats["header_fail"] += 1
            self._pending = None
            fr = self._header_fail_frame(t_abs, H, nv, zd)
            self._metrics(fr, H, nv, None, sync, hsnr, time.perf_counter() - t0, t, None)
            return fr
        if hdr.modulation == MOD_LOADED and hdr.loading_table not in self._tables:
            self.stats["unknown_table"] += 1
            self._pending = None
            fr = self._header_fail_frame(t_abs, H, nv, zd)
            self._metrics(fr, H, nv, None, sync, hsnr, time.perf_counter() - t0, t, None)
            fr.header_ok = True
            fr.modulation, fr.fec, fr.loading_table = hdr.modulation, hdr.fec, hdr.loading_table
            fr.seq, fr.flags, fr.length = hdr.seq, hdr.flags, hdr.length
            return fr
        cbits = carrier_bits(lay, hdr.modulation, self._tables.get(hdr.loading_table))
        k, n_coded, n_sym = frame_layout(lay, hdr.length, hdr.fec, cbits)
        self._pending = {"stage": "data", "t": t_abs, "hdr": hdr, "H": H, "nv": nv, "cbits": cbits,
                         "k": k, "n_coded": n_coded, "n_sym": n_sym, "sync": sync, "hsnr": hsnr,
                         "t_header": time.perf_counter() - t0}
        return None

    def _header_fail_frame(self, t_abs, H, nv, zd) -> RxFrame:
        lay = self.lay
        snr = 10 * np.log10(np.maximum(np.abs(H) ** 2 / nv, 1e-6))
        pts = zd.ravel().astype(np.complex64)
        ref = hard_decision(pts, 1)
        evm = 10 * np.log10(max(float(np.mean(np.abs(pts - ref) ** 2)), 1e-9))
        t = self._loc(t_abs)
        start = t - lay.ltf_cp - lay.stf_len
        lvl, clip = self._level(start, t + 2 * lay.n_fft + lay.sig_len)
        return RxFrame(ok=False, header_ok=False, payload=None, modulation=-1, fec=-1, loading_table=-1, seq=-1,
                       flags=0, length=0, n_symbols=0, subcarriers=lay.used.copy(), snr_db=snr.astype(np.float32),
                       snr_avg_db=float(10 * np.log10(np.mean(10 ** (snr[lay.data_pos] / 10)))), evm_db=evm,
                       points=pts, bits_per_point=np.ones(pts.size, np.uint8), ber_pre=None, ber_post=None,
                       bits_pre=0, errors_pre=0, bits_post=0, errors_post=0, rx_level_dbfs=lvl,
                       clip_fraction=clip, sfo_ppm=self.sfo_ppm, start_index=int(t_abs - lay.ltf_cp - lay.stf_len))

    def _data_windows(self, t: int, n_sym: int, delta: float):
        lay = self.lay
        D = 2 * lay.n_fft + lay.sig_len + np.arange(n_sym) * lay.sym_len + lay.n_cp   # TX samples from LTF body
        pos = t + D * (1.0 + delta)
        w = np.rint(pos).astype(np.int64)
        return w - lay.backoff, w - pos, D

    def _data(self) -> Optional[RxFrame]:
        lay = self.lay
        pd = self._pending
        hdr: Header = pd["hdr"]
        t_abs = pd["t"]
        t = self._loc(t_abs)
        n_sym = pd["n_sym"]
        H, nv, cbits = pd["H"], pd["nv"], pd["cbits"]
        span = 2 * lay.n_fft + lay.sig_len + n_sym * lay.sym_len
        end = t + int(np.ceil(span * (1.0 + max(abs(self._delta), 1e-4)))) + 16
        if end > self._x.size:
            return None
        t0 = time.perf_counter()
        P = self.pre.pilots(lay.n_sig_sym + np.arange(n_sym))
        kp = lay.pilots.astype(float)
        wp = (np.abs(H) ** 2 / nv)[lay.pilot_pos]            # pilot weights: per-pilot SNR from the LTF
        wp = wp / np.max(wp)
        delta = self._delta
        drift = 0.0
        inv_h = 1.0 / H
        kp_bins = lay.used[lay.pilot_pos]
        for _pass in range(3):
            w, rho, D = self._data_windows(t, n_sym, delta)
            w = np.clip(w, 0, self._x.size - lay.n_fft)
            Y = self._rfft_at(w)
            # pilots, with the known rounding of each window start (rho samples late) compensated
            zp = Y[:, kp_bins] * inv_h[lay.pilot_pos] * P * np.exp(-2j * np.pi * np.outer(rho, kp) / lay.n_fft)
            r = self._pilot_timing(zp, kp, wp)
            # residual r_s = D_s * (delta_hat - delta_true): least-squares line in D (closed form)
            if n_sym > 1:
                xd = D - D[0]
                xm, rm = float(np.mean(xd)), float(np.mean(r))
                slope = float(np.dot(xd - xm, r - rm) / max(float(np.dot(xd - xm, xd - xm)), 1e-30))
                rfit = (rm - slope * xm) + slope * xd
            else:
                slope = 0.0
                rfit = np.array([r[0]]) if r.size else np.zeros(0)
            new_delta = delta - slope
            drift = float(np.max(np.abs(rfit))) if rfit.size else 0.0
            if drift > 3.0 and _pass < 2:
                delta = new_delta
                continue
            Z = K.equalize(Y, int(lay.used[0]), inv_h, np.ascontiguousarray(rho + rfit, dtype=np.float64),
                           lay.n_fft)
            delta = new_delta
            drift = float(abs((D[-1] - D[0]) * delta)) if n_sym > 1 else 0.0
            break
        frame_sfo = -delta * 1e6
        if n_sym > 8 and abs(delta) < 1e-3:
            # long frames carry a precise estimate; short ones only nudge the tracked value
            g = min(1.0, n_sym / 200.0)
            self._delta += g * (delta - self._delta)
        frame_end = t + int(round(span * (1.0 + self._delta)))
        self._search = self._base + frame_end - 16
        self._pending = None
        fr = self._finish(hdr, t_abs, Z, H, nv, cbits, pd["k"], pd["n_coded"], n_sym, P, drift, frame_end)
        fr.extra["sfo_frame_ppm"] = frame_sfo
        self._metrics(fr, H, nv * fr.extra.pop("_noise_scale", 1.0), fr.extra.pop("_evm_sc", None), pd["sync"],
                      pd["hsnr"], pd["t_header"] + time.perf_counter() - t0, t, frame_end)
        return fr

    def _metrics(self, fr: RxFrame, H, nv, evm_sc, sync, hsnr, dt, t, frame_end) -> None:
        """Fill the optional live-metric fields of a frame."""
        lay = self.lay
        a = np.abs(H)
        fr.channel_db = (20 * np.log10(np.maximum(a, 1e-9))).astype(np.float32)
        ph = np.unwrap(np.angle(H))
        ku = lay.used.astype(float) - float(np.mean(lay.used))
        slope = float(np.dot(ku, ph - np.mean(ph)) / max(float(np.dot(ku, ku)), 1e-30))   # least-squares line
        fr.channel_delay = float(-slope * lay.n_fft / (2 * np.pi))
        fr.channel_phase = (ph - slope * lay.used - np.mean(ph - slope * lay.used)).astype(np.float32)
        fr.noise_db = (10 * np.log10(np.maximum(nv, 1e-12))).astype(np.float32)
        fr.evm_per_sc_db = (evm_sc if evm_sc is not None else -fr.snr_db).astype(np.float32)
        fr.sync_metric, fr.timing_offset = float(sync[0]), float(sync[1])
        fr.header_snr_db = float(hsnr)
        fr.decode_time_s = float(dt)
        fr.fec_corrected_bits = int(fr.errors_pre) if fr.ok else 0
        start = t - lay.ltf_cp - lay.stf_len
        end = frame_end if frame_end is not None else t + 2 * lay.n_fft + lay.sig_len
        n, mean, rms, peak, _clip = self._code_stats(start, end)
        if n:
            fr.rx_dc_offset = mean - 512.0
            fr.peak_to_rms_db = float(20 * np.log10(max(peak, 1e-6) / max(rms, 1e-6)))

    def _pilot_timing(self, zp: np.ndarray, kp: np.ndarray, wp: np.ndarray = None) -> np.ndarray:
        """Per-symbol timing residual (samples) from pilot phases, robust to large accumulated drift.

        Weighted least squares through the origin: phase_p = 2 pi k_p r / N, weights = pilot SNR.
        """
        lay = self.lay
        n_sym = zp.shape[0]
        c = 2 * np.pi / lay.n_fft
        w = np.ones(kp.size) if wp is None else wp
        wk = w * kp
        den = c * np.sum(wk * kp)
        r0 = float(np.sum(np.angle(zp[0]) * wk) / den)
        if n_sym == 1:
            return np.array([r0])
        dz = zp[1:] * np.conj(zp[:-1])
        wd = np.abs(dz).sum(axis=1)
        dr = (np.angle(dz) * wk[None, :]).sum(axis=1) / den
        step = float(np.sum(dr * wd) / max(np.sum(wd), 1e-12))
        pred = r0 + step * np.arange(n_sym)
        res = np.angle(zp * np.exp(-1j * c * np.outer(pred, kp)))
        return pred + (res * wk[None, :]).sum(axis=1) / den

    def _finish(self, hdr: Header, t_abs, Z, H, nv, cbits, k, n_coded, n_sym, P, drift, frame_end) -> RxFrame:
        lay = self.lay
        sch = FEC_SCHEMES[hdr.fec]
        # calibrate the LTF noise profile with the pilot residuals of this frame
        zp = Z[:, lay.pilot_pos]
        pil_err = np.mean(np.abs(zp - P) ** 2, axis=0)                     # per pilot, equalised domain
        pred = (nv / np.abs(H) ** 2)[lay.pilot_pos]
        scale = float(np.clip(np.median(pil_err / np.maximum(pred, 1e-12)), 1.0, 1e3))
        nv_eff = nv * scale
        inv = (np.abs(H) ** 2 / nv_eff)[lay.data_pos]                       # 1/sigma^2 on equalised points
        ncbps = int(cbits.sum())
        # max-log LLRs straight into their de-interleaved coded positions (one pass, numba)
        coded_llr = np.empty(n_coded, dtype=np.float32)
        offs = np.ascontiguousarray(np.cumsum(cbits) - cbits, dtype=np.int64)
        K.demap_deinterleave(Z, lay.data_pos, np.ascontiguousarray(inv, dtype=np.float64),
                             np.ascontiguousarray(cbits, dtype=np.int64), offs, _inv_perm(ncbps), ncbps, n_coded,
                             K.SCALE_BY_BITS, coded_llr)
        info_s = sch.decode(coded_llr, k, hard=not self.soft, iterations=self.ldpc_iterations)
        info = info_s ^ scrambler_bits(hdr.seq, k)
        data = bits_to_bytes(info)
        payload, crc = data[:hdr.length], data[hdr.length:hdr.length + 4]
        ok = crc32(payload) == crc
        self.stats["ok" if ok else "crc_fail"] += 1
        bertest = bool(hdr.flags & FLAG_BERTEST)
        ber_pre = ber_post = None
        bits_pre = errors_pre = bits_post = errors_post = 0
        ref_coded = None
        if bertest:
            exp_payload = prbs_payload(hdr.seq, hdr.length)
            exp_info = bytes_to_bits(exp_payload + crc32(exp_payload))
            ref_coded = sch.encode(exp_info ^ scrambler_bits(hdr.seq, k))
            nb = 8 * hdr.length
            errors_post = int(np.count_nonzero(info[:nb] != exp_info[:nb]))
            bits_post = nb
            ber_post = errors_post / max(nb, 1)
        elif ok:
            ref_coded = sch.encode(info_s)
        if ref_coded is not None:
            errors_pre = int(K.count_hard_errors(coded_llr, np.ascontiguousarray(ref_coded[:n_coded])))
            bits_pre = int(n_coded)
            ber_pre = errors_pre / max(n_coded, 1)
        # reference points for SNR / EVM, from the first SNR_SYMBOLS symbols (enough for per-subcarrier SNR)
        ns = min(n_sym, SNR_SYMBOLS)
        zs = Z[:ns][:, lay.data_pos]
        if ref_coded is not None:
            n_ref = min(ref_coded.size, ns * ncbps)
            rbits = ref_coded[:n_ref]
            if n_ref < ns * ncbps:                         # last symbol: the transmitter's fill bits
                rbits = np.concatenate([rbits, pad_bits(hdr.seq, ns * ncbps - n_ref)])
            ref_pts = K.ref_points(np.ascontiguousarray(rbits, dtype=np.uint8), ns, ncbps,
                                   np.ascontiguousarray(cbits, dtype=np.int64), offs, _inv_perm(ncbps),
                                   K.PAM_TABLE, K.SCALE_BY_BITS)
        else:
            ref_pts = np.zeros_like(zs)
            for b, idx, sl in slot_groups(cbits):
                ref_pts[:, idx] = hard_decision(zs[:, idx].ravel(), b).reshape(ns, idx.size)
        on = cbits > 0
        err_d = np.abs(zs - ref_pts) ** 2
        snr = np.empty(lay.n_used)
        dv = np.full(lay.n_data, np.nan)
        if n_sym:
            dv[on] = np.mean(err_d[:, on], axis=0)
        snr[lay.data_pos] = 10 * np.log10(1.0 / np.maximum(dv, 1e-9))
        snr[lay.pilot_pos] = 10 * np.log10(1.0 / np.maximum(pil_err, 1e-9))
        ltf_snr = 10 * np.log10(np.maximum(np.abs(H) ** 2 / nv_eff, 1e-6))
        bad = ~np.isfinite(snr)
        snr[bad] = ltf_snr[bad]
        evm_sc = -snr
        evm = 10 * np.log10(max(float(np.mean(err_d[:, on])) if on.any() else 1.0, 1e-9))
        lin = 10 ** (snr[lay.data_pos][on] / 10) if on.any() else np.array([1.0])
        # display points: every data point of the frame (row-major, empty carriers skipped), thinned to MAX_POINTS
        on_idx = np.nonzero(on)[0]
        total = n_sym * on_idx.size
        sel = np.linspace(0, total - 1, MAX_POINTS).astype(np.int64) if total > MAX_POINTS else np.arange(total)
        col = on_idx[sel % on_idx.size]
        pts = Z[sel // on_idx.size, lay.data_pos[col]]
        bp = cbits[col].astype(np.uint8)
        t = self._loc(t_abs)
        start = t - lay.ltf_cp - lay.stf_len
        lvl, clip = self._level(start, frame_end)
        it = getattr(sch, "last_iterations", 0)
        return RxFrame(ok=ok, header_ok=True, payload=payload if ok else None, modulation=hdr.modulation,
                       fec=hdr.fec, loading_table=hdr.loading_table, seq=hdr.seq, flags=hdr.flags,
                       length=hdr.length, n_symbols=n_sym, subcarriers=lay.used.copy(),
                       snr_db=snr.astype(np.float32), snr_avg_db=float(10 * np.log10(np.mean(lin))), evm_db=evm,
                       points=pts.astype(np.complex64), bits_per_point=bp, ber_pre=ber_pre, ber_post=ber_post,
                       bits_pre=bits_pre, errors_pre=errors_pre, bits_post=bits_post, errors_post=errors_post,
                       rx_level_dbfs=lvl, clip_fraction=clip, sfo_ppm=self.sfo_ppm,
                       start_index=int(t_abs - lay.ltf_cp - lay.stf_len), fec_iterations=int(it),
                       timing_drift=drift, extra={"_noise_scale": scale, "_evm_sc": evm_sc})
