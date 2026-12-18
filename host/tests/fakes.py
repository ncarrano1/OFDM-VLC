"""A fake PHY with the DESIGN.md API, for testing the link layer and apps without the real modem.

FakeModulator writes each frame as raw bytes (one DAC code per byte): sync word, header, payload, CRC-32.
With SimMedium(channel="ideal") the receiver sees ADC code = 4 x DAC code, so FakeDemodulator recovers the
bytes exactly. Frame loss can be injected (`FakeDemodulator.loss` = probability of dropping a whole frame,
`corrupt` = probability of a CRC failure with the header still decoded).
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Dict, List, Optional

import numpy as np

SYNC = bytes([0xA5, 0x5A, 0xC3, 0x3C, 0x96, 0x69, 0x0F, 0xF0, 0x55, 0xAA, 0x33, 0xCC])
HDR = struct.Struct("<HHBBBB")   # length, seq, modulation, fec, flags, table
FLAG_BERTEST = 0x1
MODULATIONS = {0: "BPSK", 1: "QPSK", 2: "16-QAM", 3: "64-QAM", 7: "bit-loaded"}
MOD_BITS = {0: 1, 1: 2, 2: 4, 3: 6}


@dataclass
class FecScheme:
    id: int
    name: str
    rate: float
    description: str = ""


FEC_SCHEMES = {0: FecScheme(0, "none", 1.0), 1: FecScheme(1, "repetition-3", 1 / 3),
               2: FecScheme(2, "Hamming(7,4)", 4 / 7), 3: FecScheme(3, "conv r=1/2", 0.5),
               4: FecScheme(4, "conv r=2/3", 2 / 3), 5: FecScheme(5, "conv r=3/4", 0.75)}
PRESETS = {"robust": (1, 3), "balanced": (2, 3), "fast": (3, 5)}


@dataclass
class PhyConfig:
    n_fft: int = 256
    n_cp: int = 32
    k_first: int = 3
    k_last: int = 116
    n_pilots: int = 9
    bias_code: int = 128
    rms_codes: float = 36.0
    max_payload: int = 8192


@dataclass
class TxSnapshot:
    modulation: int = 2
    fec: int = 3
    seq: int = 0
    n_symbols: int = 0
    points: np.ndarray = field(default_factory=lambda: np.zeros(0, np.complex64))
    bits_per_point: np.ndarray = field(default_factory=lambda: np.zeros(0, np.uint8))
    clip_fraction: float = 0.0
    papr_db: float = 10.0
    spectrum_db: np.ndarray = field(default_factory=lambda: np.zeros(114))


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
    sfo_ppm: float
    start_index: int


def prbs_payload(seq: int, length: int) -> bytes:
    return np.random.RandomState(seq & 0xFFFF).randint(0, 256, length).astype(np.uint8).tobytes()


def compute_loading(snr_db, target_ber: float = 1e-5, margin_db: float = 3.0) -> np.ndarray:
    s = np.asarray(snr_db, dtype=float) - margin_db
    return np.select([s < 7, s < 10, s < 17, s < 23], [0, 1, 2, 4], 6).astype(np.uint8)


def _qam_points(payload: bytes, bps: int, n: int = 500) -> np.ndarray:
    b = np.unpackbits(np.frombuffer(payload[: n * bps // 8 + 1] or b"\0", np.uint8))
    if bps == 1:
        return (2.0 * b[:n] - 1.0).astype(np.complex64)
    half = bps // 2
    m = len(b) // bps
    b = b[: m * bps].reshape(m, bps)
    lv = 2 ** half
    i = (b[:, :half] @ (1 << np.arange(half - 1, -1, -1))) * 2 - (lv - 1)
    q = (b[:, half:] @ (1 << np.arange(half - 1, -1, -1))) * 2 - (lv - 1)
    pts = (i + 1j * q)
    return (pts / np.sqrt(np.mean(np.abs(pts) ** 2))).astype(np.complex64)


class FakeModulator:
    def __init__(self, cfg: PhyConfig = None):
        self.cfg = cfg or PhyConfig()
        self.last_tx = TxSnapshot()
        self.tables: Dict[int, np.ndarray] = {}
        self.frames_sent = 0

    def frame(self, payload: bytes, modulation: int, fec: int, seq: int, flags: int = 0) -> np.ndarray:
        raw = SYNC + HDR.pack(len(payload), seq, modulation, fec, flags, 0) + payload + \
            struct.pack("<I", zlib.crc32(payload) & 0xFFFFFFFF)
        bps = MOD_BITS.get(modulation, 4)
        pts = _qam_points(payload, bps)
        self.last_tx = TxSnapshot(modulation, fec, seq, len(raw) // 64, pts, np.full(len(pts), bps, np.uint8))
        self.frames_sent += 1
        return np.frombuffer(raw, dtype=np.uint8).copy()

    def frame_samples(self, n_bytes: int, modulation: int, fec: int) -> int:
        return len(SYNC) + HDR.size + n_bytes + 4

    def max_payload(self, modulation: int, fec: int) -> int:
        return 4096

    def idle(self, n: int) -> np.ndarray:
        return np.full(n, self.cfg.bias_code, dtype=np.uint8)

    def set_level(self, bias_code: int, rms_codes: float) -> None:
        self.cfg.bias_code, self.cfg.rms_codes = bias_code, rms_codes

    def set_loading(self, table_id: int, bits: np.ndarray) -> None:
        self.tables[table_id] = np.asarray(bits)


class FakeDemodulator:
    def __init__(self, cfg: PhyConfig = None, soft_decisions: bool = True, ldpc_iterations: int = 20,
                 loss: float = 0.0, corrupt: float = 0.0, seed: int = 0):
        self.cfg = cfg or PhyConfig()
        self.buf = bytearray()
        self.loss, self.corrupt = loss, corrupt
        self.rng = np.random.RandomState(seed)
        self.tables: Dict[int, np.ndarray] = {}
        self.stats = dict(detected=0, header_fail=0, crc_fail=0, ok=0)
        self.index = 0

    def reset(self) -> None:
        self.buf = bytearray()

    def set_loading(self, table_id: int, bits: np.ndarray) -> None:
        self.tables[table_id] = np.asarray(bits)

    def feed(self, codes: np.ndarray, gap_before: bool = False) -> List[RxFrame]:
        if gap_before:
            self.buf = bytearray()
        self.buf += (np.asarray(codes) // 4).astype(np.uint8).tobytes()
        self.index += len(codes)
        out: List[RxFrame] = []
        while True:
            i = self.buf.find(SYNC)
            if i < 0:
                del self.buf[: max(0, len(self.buf) - len(SYNC))]
                return out
            if len(self.buf) < i + len(SYNC) + HDR.size:
                del self.buf[:i]
                return out
            length, seq, mod, fec, flags, table = HDR.unpack_from(self.buf, i + len(SYNC))
            end = i + len(SYNC) + HDR.size + length + 4
            if len(self.buf) < end:
                del self.buf[:i]
                return out
            payload = bytes(self.buf[i + len(SYNC) + HDR.size: end - 4])
            (crc,) = struct.unpack_from("<I", self.buf, end - 4)
            del self.buf[:end]
            self.stats["detected"] += 1
            if self.loss and self.rng.rand() < self.loss:
                self.stats["header_fail"] += 1
                continue
            ok = crc == (zlib.crc32(payload) & 0xFFFFFFFF)
            if ok and self.corrupt and self.rng.rand() < self.corrupt:
                ok = False
            self.stats["ok" if ok else "crc_fail"] += 1
            bits = 8 * length
            bt = bool(flags & FLAG_BERTEST)
            errors = 0
            if bt:
                ref = np.frombuffer(prbs_payload(seq, length), np.uint8)
                got = np.frombuffer(payload, np.uint8)
                errors = int(np.unpackbits(ref ^ got).sum()) if ok else bits // 50
            bps = MOD_BITS.get(mod, 4)
            pts = _qam_points(payload, bps)
            pts = (pts + 0.05 * (self.rng.randn(len(pts)) + 1j * self.rng.randn(len(pts)))).astype(np.complex64)
            out.append(RxFrame(
                ok=ok, header_ok=True, payload=payload if ok else None, modulation=mod, fec=fec,
                loading_table=table, seq=seq, flags=flags, length=length, n_symbols=max(1, length // 52),
                subcarriers=np.arange(3, 117), snr_db=np.full(114, 25.0), snr_avg_db=25.0, evm_db=-25.0,
                points=pts, bits_per_point=np.full(len(pts), bps, np.uint8),
                ber_pre=(errors / bits if bt else (0.0 if ok else None)), ber_post=(errors / bits if bt else None),
                bits_pre=bits if (bt or ok) else 0, errors_pre=errors, bits_post=bits if bt else 0,
                errors_post=errors if bt else 0, rx_level_dbfs=-12.0, clip_fraction=0.0, sfo_ppm=0.0,
                start_index=self.index))


def fake_phy(loss: float = 0.0, corrupt: float = 0.0, seed: int = 0) -> SimpleNamespace:
    """A PHY namespace for Node(phy=...)."""
    def demod(cfg=None, soft_decisions=True, ldpc_iterations=20):
        return FakeDemodulator(cfg, soft_decisions, ldpc_iterations, loss=loss, corrupt=corrupt, seed=seed)
    return SimpleNamespace(Modulator=FakeModulator, Demodulator=demod, PhyConfig=PhyConfig,
                           prbs_payload=prbs_payload, FLAG_BERTEST=FLAG_BERTEST, MODULATIONS=MODULATIONS,
                           FEC_SCHEMES=FEC_SCHEMES, PRESETS=PRESETS, compute_loading=compute_loading,
                           RxFrame=RxFrame, TxSnapshot=TxSnapshot)
