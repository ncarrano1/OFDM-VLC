"""DCO-OFDM transmitter: payload bytes -> MS9708 DAC codes.

Frame = STF (320) + LTF (64 + 2 x 256) + SIGNAL (2 x 288) + DATA (n x 288) samples at the DAC rate.
Real-valued output (Hermitian spectrum via irfft), DC bias added, clipped to 0..255.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

import numpy as np

from .fec import FEC_SCHEMES
from .framing import Header, bytes_to_bits, crc32, header_coded, interleaver, pad_bits, scrambler_bits
from .params import (LOADING_BITS, MAX_LENGTH, MOD_BITS, MOD_LOADED, MODULATIONS, PhyConfig, layout)
from .preamble import preamble_for
from .qam import map_bits

MAX_POINTS = 4000


@dataclass
class TxSnapshot:
    """What the last frame() call sent: for the TX display (ideal constellation, spectrum, clipping)."""
    modulation: int = -1
    fec: int = -1
    seq: int = -1
    n_symbols: int = 0
    points: np.ndarray = field(default_factory=lambda: np.zeros(0, np.complex64))
    bits_per_point: np.ndarray = field(default_factory=lambda: np.zeros(0, np.uint8))
    clip_fraction: float = 0.0
    papr_db: float = 0.0
    spectrum_db: np.ndarray = field(default_factory=lambda: np.zeros(0, np.float32))
    length: int = 0
    flags: int = 0
    loading_table: int = 0
    n_samples: int = 0
    # ---- live metrics (optional, additive)
    bits_per_symbol: int = 0         # coded bits per OFDM data symbol (sum over the data subcarriers)
    code_rate: float = 1.0
    phy_rate_bps: float = 0.0        # coded bit rate while data symbols play: bits_per_symbol * fs / 288
    net_rate_bps: float = 0.0        # payload bits / whole frame duration (preamble, header, padding included)
    rms_codes: float = 0.0
    bias_code: int = 0
    sample_rate: float = 0.0


def carrier_bits(lay, modulation: int, table: Optional[np.ndarray]) -> np.ndarray:
    """Bits per data subcarrier for a modulation (or the bit-loading table)."""
    if modulation == MOD_LOADED:
        if table is None:
            raise ValueError("no bit-loading table set")
        return np.asarray(table, dtype=np.int64)
    if modulation not in MOD_BITS:
        raise ValueError(f"unknown modulation {modulation}")
    return np.full(lay.n_data, MOD_BITS[modulation], dtype=np.int64)


def slot_groups(cbits: np.ndarray):
    """For each constellation size b used: (b, data-subcarrier indices, slot index matrix (n_idx, b))."""
    offs = np.cumsum(cbits) - cbits
    groups = []
    for b in (1, 2, 4, 6):
        idx = np.nonzero(cbits == b)[0]
        if idx.size:
            groups.append((b, idx, offs[idx][:, None] + np.arange(b)[None, :]))
    return groups


def frame_layout(lay, n_bytes: int, fec: int, cbits: np.ndarray) -> Tuple[int, int, int]:
    """(K info bits, n coded bits, n OFDM data symbols)."""
    k = 8 * (n_bytes + 4)
    n_coded = FEC_SCHEMES[fec].n_coded(k)
    ncbps = int(cbits.sum())
    if ncbps <= 0:
        raise ValueError("bit-loading table carries no bits")
    return k, n_coded, -(-n_coded // ncbps)


def build_points(lay, rows: np.ndarray, cbits: np.ndarray) -> np.ndarray:
    """rows: (n_sym, ncbps) interleaved slot bits -> (n_sym, n_data) complex points (0 on empty carriers)."""
    n_sym = rows.shape[0]
    pts = np.zeros((n_sym, lay.n_data), dtype=np.complex64)
    for b, idx, slots in slot_groups(cbits):
        g = rows[:, slots]                                       # (n_sym, n_idx, b)
        pts[:, idx] = map_bits(g.reshape(-1, b), b).reshape(n_sym, idx.size)
    return pts


def coded_rows(lay, coded: np.ndarray, n_sym: int, ncbps: int, seq: int) -> np.ndarray:
    """Coded bits -> (n_sym, ncbps) slot bits after padding and per-symbol interleaving."""
    total = n_sym * ncbps
    allbits = np.empty(total, dtype=np.uint8)
    allbits[: coded.size] = coded
    if total > coded.size:
        allbits[coded.size:] = pad_bits(seq, total - coded.size)
    m = allbits.reshape(n_sym, ncbps)
    rows = np.empty_like(m)
    rows[:, interleaver(ncbps)] = m
    return rows


class Modulator:
    def __init__(self, cfg: PhyConfig = None):
        self.cfg = cfg or PhyConfig()
        self.lay = layout(self.cfg)
        if self.lay.n_data * self.lay.n_sig_sym < 140:
            raise ValueError("too few data subcarriers for the SIGNAL header")
        self.pre = preamble_for(self.cfg.key())
        self._bias = int(self.cfg.bias_code)
        self._rms = float(self.cfg.rms_codes)
        self._tables: Dict[int, np.ndarray] = {}
        self._table_id = 0
        self.sample_rate = 10e6          # only used for the rate figures in TxSnapshot
        self.last_tx = TxSnapshot()

    def set_sample_rate(self, fs: float) -> None:
        """Tell the modulator the DAC rate (for the bit-rate metrics only; the waveform is rate-independent)."""
        self.sample_rate = float(fs)

    # ---------------------------------------------------------------- settings
    def set_level(self, bias_code: int, rms_codes: float) -> None:
        if not (0 <= bias_code <= 255) or rms_codes <= 0:
            raise ValueError("bias_code must be 0..255 and rms_codes > 0")
        self._bias, self._rms = int(bias_code), float(rms_codes)

    @property
    def bias_code(self) -> int:
        return self._bias

    @property
    def rms_codes(self) -> float:
        return self._rms

    def set_loading(self, table_id: int, bits: np.ndarray) -> None:
        bits = np.asarray(bits, dtype=np.int64)
        if not (0 <= table_id < 16):
            raise ValueError("table_id must be 0..15")
        if bits.shape != (self.lay.n_data,) or not np.all(np.isin(bits, LOADING_BITS)):
            raise ValueError(f"loading table needs {self.lay.n_data} entries from {LOADING_BITS}")
        self._tables[table_id] = bits.copy()
        self._table_id = table_id

    @property
    def loading_table_id(self) -> int:
        return self._table_id

    def loading_table(self, table_id: Optional[int] = None) -> Optional[np.ndarray]:
        return self._tables.get(self._table_id if table_id is None else table_id)

    # ---------------------------------------------------------------- sizes
    def _cbits(self, modulation: int) -> np.ndarray:
        return carrier_bits(self.lay, modulation, self._tables.get(self._table_id))

    def frame_samples(self, n_bytes: int, modulation: int, fec: int) -> int:
        _, _, n_sym = frame_layout(self.lay, n_bytes, fec, self._cbits(modulation))
        return self.lay.preamble_len + n_sym * self.lay.sym_len

    def max_payload(self, modulation: int, fec: int) -> int:
        if fec not in FEC_SCHEMES or modulation not in MODULATIONS:
            return 0
        if modulation == MOD_LOADED:
            t = self._tables.get(self._table_id)
            if t is None or t.sum() == 0:
                return 0
        return int(min(self.cfg.max_payload, MAX_LENGTH))

    def bits_per_symbol(self, modulation: int, fec: int) -> float:
        """Info bits per OFDM data symbol (for throughput estimates)."""
        return float(self._cbits(modulation).sum()) * FEC_SCHEMES[fec].rate

    def idle(self, n: int) -> np.ndarray:
        return np.full(int(n), self._bias, dtype=np.uint8)

    # ---------------------------------------------------------------- waveform
    def _ofdm(self, data_pts: np.ndarray, sym0: int) -> np.ndarray:
        """(n_sym, n_data) points -> (n_sym, sym_len) unit-RMS time samples with cyclic prefix."""
        lay = self.lay
        n_sym = data_pts.shape[0]
        X = np.zeros((n_sym, lay.n_fft // 2 + 1), dtype=np.complex64)
        X[:, lay.data] = data_pts
        X[:, lay.pilots] = self.pre.pilots(sym0 + np.arange(n_sym))
        x = np.fft.irfft(X, lay.n_fft, axis=1) / lay.sigma_ref
        return np.concatenate([x[:, -lay.n_cp:], x], axis=1)

    def frame(self, payload: bytes, modulation: int, fec: int, seq: int, flags: int = 0) -> np.ndarray:
        lay = self.lay
        payload = bytes(payload)
        if len(payload) > self.max_payload(modulation, fec):
            raise ValueError(f"payload {len(payload)} B > max {self.max_payload(modulation, fec)} B "
                             f"for {MODULATIONS.get(modulation)} / FEC {fec}")
        seq &= 0xFFFF
        cbits = self._cbits(modulation)
        k, n_coded, n_sym = frame_layout(lay, len(payload), fec, cbits)
        info = bytes_to_bits(payload + crc32(payload)) ^ scrambler_bits(seq, k)
        coded = FEC_SCHEMES[fec].encode(info)
        ncbps = int(cbits.sum())
        rows = coded_rows(lay, coded, n_sym, ncbps, seq)
        pts = build_points(lay, rows, cbits)
        table_id = self._table_id if modulation == MOD_LOADED else 0
        hdr = Header(modulation, fec, table_id, flags & 15, len(payload), seq)
        hb = header_coded(hdr, lay.n_sig_sym * lay.n_data).reshape(lay.n_sig_sym, lay.n_data)
        sig = self._ofdm((2.0 * hb - 1.0).astype(np.complex64), 0).ravel()
        dat = self._ofdm(pts, lay.n_sig_sym)
        wave = np.concatenate([self.pre.stf_time, self.pre.ltf_time, sig, dat.ravel()])
        f = self._bias + self._rms * wave
        clipped = (f < -0.5) | (f > 255.5)
        codes = np.clip(np.rint(f), 0, 255).astype(np.uint8)
        self._snapshot(modulation, fec, seq, n_sym, pts, cbits, dat, codes, clipped, len(payload), flags,
                       table_id)
        return codes

    def _snapshot(self, modulation, fec, seq, n_sym, pts, cbits, dat, codes, clipped, length, flags, table_id):
        lay = self.lay
        bpp = np.broadcast_to(cbits[None, :], pts.shape)
        on = bpp > 0
        p = pts[on]
        b = bpp[on].astype(np.uint8)
        if p.size > MAX_POINTS:
            sel = np.linspace(0, p.size - 1, MAX_POINTS).astype(np.int64)
            p, b = p[sel], b[sel]
        # TX spectrum from the final (clipped, quantised) codes of up to 32 data symbols
        nsp = min(n_sym, 32)
        d0 = lay.preamble_len
        seg = (codes[d0:d0 + nsp * lay.sym_len].astype(np.float32) - self._bias) / self._rms
        seg = seg.reshape(nsp, lay.sym_len)[:, lay.n_cp:]
        pw = np.mean(np.abs(np.fft.rfft(seg, axis=1) * lay.sigma_ref) ** 2, axis=0)[lay.used]
        spec = 10 * np.log10(np.maximum(pw, 1e-6) / max(np.mean(pw), 1e-12))
        x = dat.ravel()
        self.last_tx = TxSnapshot(
            modulation=modulation, fec=fec, seq=seq, n_symbols=n_sym, points=p.astype(np.complex64),
            bits_per_point=b, clip_fraction=float(np.mean(clipped)),
            papr_db=float(10 * np.log10(np.max(x * x) / np.mean(x * x))), spectrum_db=spec.astype(np.float32),
            length=length, flags=flags, loading_table=table_id, n_samples=int(codes.size),
            bits_per_symbol=int(cbits.sum()), code_rate=float(FEC_SCHEMES[fec].rate),
            phy_rate_bps=float(cbits.sum()) * self.sample_rate / lay.sym_len,
            net_rate_bps=8.0 * length * self.sample_rate / max(codes.size, 1), rms_codes=self._rms,
            bias_code=self._bias, sample_rate=self.sample_rate)
