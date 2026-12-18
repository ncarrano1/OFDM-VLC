"""Bit helpers, CRCs, scrambler, interleaver and the SIGNAL header.

Header: 64 bits, sent as 2 BPSK OFDM symbols with the K=7 r=1/2 convolutional code (140 coded bits, the first
70 repeated to fill 210 carriers, then interleaved). Field layout (bit 0 first):

    bits  0..1   version (= 1)
    bits  2..4   modulation (MOD_*)
    bits  5..9   fec (FEC_SCHEMES id)
    bits 10..13  loading table id (for MOD_LOADED)
    bits 14..17  flags (FLAG_BERTEST, ...)
    bits 18..31  payload length in bytes (0..16383)
    bits 32..47  sequence number (0..65535)
    bits 48..63  CRC-16/CCITT-FALSE over bytes 0..5 of the header (little-endian)
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

import numpy as np

from .fec import conv
from .params import HEADER_VERSION

HEADER_BITS = 64
HEADER_CODED = 2 * (HEADER_BITS + conv.TAIL)   # 140


def bytes_to_bits(b: bytes) -> np.ndarray:
    return np.unpackbits(np.frombuffer(bytes(b), dtype=np.uint8), bitorder="little")


def bits_to_bytes(bits: np.ndarray) -> bytes:
    return np.packbits(np.asarray(bits, dtype=np.uint8), bitorder="little").tobytes()


def crc32(b: bytes) -> bytes:
    return (zlib.crc32(b) & 0xFFFFFFFF).to_bytes(4, "little")


def _crc16_bitwise(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _crc16_entry(i: int) -> int:
    crc = i << 8
    for _ in range(8):
        crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


_CRC16_TABLE = [_crc16_entry(i) for i in range(256)]


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF), table driven."""
    crc = 0xFFFF
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC16_TABLE[((crc >> 8) ^ byte) & 0xFF]
    return crc


_TABLE_BITS = 1 << 21
_MAX_FRAME_BITS = 8 * ((1 << 14) + 4)
_PRBS_TABLE = np.random.RandomState(0x5C3A).randint(0, 2, _TABLE_BITS, dtype=np.uint8)


def _table_slice(key: int, n: int) -> np.ndarray:
    if n > _MAX_FRAME_BITS:
        raise ValueError("too many bits")
    off = (key * 104729) % (_TABLE_BITS - _MAX_FRAME_BITS)
    return _PRBS_TABLE[off:off + n]


def scrambler_bits(seq: int, n: int) -> np.ndarray:
    """Payload scrambler: pseudo-random bits keyed by the frame sequence number (slice of a fixed table)."""
    return _table_slice(seq & 0xFFFF, n)


def pad_bits(seq: int, n: int) -> np.ndarray:
    """Fill bits for the last OFDM symbol (random, so the padding has no spectral lines)."""
    return _table_slice(0x10000 + (seq & 0xFFFF), n)


def prbs_payload(seq: int, length: int) -> bytes:
    """The payload of a BER-test frame (FLAG_BERTEST): both ends generate it from the sequence number."""
    return np.random.RandomState(0xBE570000 + (seq & 0xFFFF)).randint(0, 256, length, dtype=np.uint8).tobytes()


@lru_cache(maxsize=256)
def interleaver(n: int) -> np.ndarray:
    """Per-OFDM-symbol bit interleaver: coded bit i of a symbol is sent in slot perm[i]."""
    return np.random.RandomState(0x1A7000 + n).permutation(n)


@dataclass
class Header:
    modulation: int
    fec: int
    loading_table: int
    flags: int
    length: int
    seq: int

    def pack(self) -> np.ndarray:
        if not (0 <= self.modulation < 8 and 0 <= self.fec < 32 and 0 <= self.loading_table < 16
                and 0 <= self.flags < 16 and 0 <= self.length < (1 << 14)):
            raise ValueError(f"header field out of range: {self}")
        v = (HEADER_VERSION | (self.modulation << 2) | (self.fec << 5) | (self.loading_table << 10)
             | (self.flags << 14) | (self.length << 18) | ((self.seq & 0xFFFF) << 32))
        body = v.to_bytes(6, "little")
        v |= crc16(body) << 48
        return np.array([(v >> i) & 1 for i in range(HEADER_BITS)], dtype=np.uint8)

    @classmethod
    def unpack(cls, bits: np.ndarray) -> Optional["Header"]:
        b = np.asarray(bits[:HEADER_BITS], dtype=np.int64)
        v = int.from_bytes(np.packbits(b != 0, bitorder="little").tobytes(), "little")
        if b.size and (b.min() < 0 or b.max() > 1):          # not plain 0/1 bits: keep the exact old arithmetic
            v = 0
            for i, x in enumerate(b):
                v |= int(x) << i
        if crc16((v & ((1 << 48) - 1)).to_bytes(6, "little")) != (v >> 48) or (v & 3) != HEADER_VERSION:
            return None
        return cls(modulation=(v >> 2) & 7, fec=(v >> 5) & 31, loading_table=(v >> 10) & 15,
                   flags=(v >> 14) & 15, length=(v >> 18) & 0x3FFF, seq=(v >> 32) & 0xFFFF)


def header_coded(hdr: Header, capacity: int) -> np.ndarray:
    """Header -> `capacity` BPSK bits (conv r=1/2, cyclic repetition, interleaved)."""
    c = conv.encode(hdr.pack(), (1, 2))
    reps = -(-capacity // c.size)
    full = np.tile(c, reps)[:capacity]
    out = np.empty(capacity, dtype=np.uint8)
    out[interleaver(capacity)] = full
    return out


def header_decode(llr: np.ndarray) -> Optional[Header]:
    """Inverse of header_coded from `capacity` soft values."""
    capacity = llr.size
    x = np.asarray(llr, dtype=np.float32)[interleaver(capacity)]
    comb = np.zeros(HEADER_CODED, dtype=np.float32)
    for start in range(0, capacity, HEADER_CODED):
        seg = x[start:start + HEADER_CODED]
        comb[: seg.size] += seg
    bits = conv.decode(comb, HEADER_BITS, (1, 2))
    return Header.unpack(bits)
