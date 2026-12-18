"""Selectable forward error correction: a common interface and the registry FEC_SCHEMES (ids are on the air).

Every scheme maps K info bits (any K, here always a multiple of 8) to n_coded(K) coded bits, and decodes from
n_coded(K) soft values (llr > 0 means bit 0). `hard=True` decodes from hard decisions instead, so the soft-decision
gain can be explored.
"""
from __future__ import annotations

import threading
from typing import Dict

import numba
import numpy as np

# The parallel Viterbi / LDPC kernels use numba's portable "workqueue" threading layer (the OpenMP layer prints
# an Intel OpenMP deprecation notice on this Anaconda build). workqueue must not be entered from two Python threads
# at once, so every parallel kernel call holds PARALLEL_LOCK (each call already uses all cores).
if numba.config.THREADING_LAYER == "default":
    numba.config.THREADING_LAYER = "workqueue"
PARALLEL_LOCK = threading.Lock()

from . import conv, ldpc, rs  # noqa: E402

FEC_NONE = 0
FEC_REP3 = 1
FEC_HAMMING74 = 2
FEC_CONV12 = 3
FEC_CONV23 = 4
FEC_CONV34 = 5
FEC_LDPC12 = 6
FEC_LDPC23 = 7
FEC_LDPC34 = 8
FEC_LDPC56 = 9
FEC_RS_CONV = 10


class FecScheme:
    id = -1
    name = ""
    short = ""
    rate = 1.0
    description = ""

    def n_coded(self, k: int) -> int:
        raise NotImplementedError

    def encode(self, bits: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def decode(self, llr: np.ndarray, n_info: int, hard: bool = False, iterations: int = 50) -> np.ndarray:
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"<FecScheme {self.id} {self.name}>"


class NoCode(FecScheme):
    id, name, short, rate = FEC_NONE, "none", "none", 1.0
    description = "Uncoded: every bit error reaches the payload CRC. Baseline for coding gain."

    def n_coded(self, k):
        return k

    def encode(self, bits):
        return np.asarray(bits, dtype=np.uint8).copy()

    def decode(self, llr, n_info, hard=False, iterations=50):
        return (np.asarray(llr[:n_info]) < 0).astype(np.uint8)


class Repetition3(FecScheme):
    id, name, short, rate = FEC_REP3, "repetition-3", "rep3", 1.0 / 3.0
    description = "Each bit sent three times (whole block repeated), soft combining: simplest code, 4.8 dB rate cost."

    def n_coded(self, k):
        return 3 * k

    def encode(self, bits):
        b = np.asarray(bits, dtype=np.uint8)
        return np.concatenate([b, b, b])

    def decode(self, llr, n_info, hard=False, iterations=50):
        x = np.asarray(llr[: 3 * n_info], dtype=np.float32)
        if hard:
            x = np.sign(x)
        s = x[:n_info] + x[n_info:2 * n_info] + x[2 * n_info:]
        return (s < 0).astype(np.uint8)


class Hamming74(FecScheme):
    id, name, short, rate = FEC_HAMMING74, "Hamming(7,4)", "ham74", 4.0 / 7.0
    description = "Classic block code: 4 data + 3 parity bits, soft maximum-likelihood decoding over 16 codewords."
    _G = np.array([[1, 0, 0, 0, 1, 1, 0],
                   [0, 1, 0, 0, 1, 0, 1],
                   [0, 0, 1, 0, 0, 1, 1],
                   [0, 0, 0, 1, 1, 1, 1]], dtype=np.uint8)

    def __init__(self):
        msgs = ((np.arange(16)[:, None] >> np.arange(3, -1, -1)[None, :]) & 1).astype(np.uint8)
        self._msgs = msgs
        self._code = (msgs @ self._G) % 2                       # (16, 7)
        self._pm = (1.0 - 2.0 * self._code).astype(np.float32)  # +1 for 0, -1 for 1

    def n_coded(self, k):
        return 7 * (-(-k // 4))

    def encode(self, bits):
        b = np.asarray(bits, dtype=np.uint8)
        nb = -(-b.size // 4)
        d = np.zeros(nb * 4, dtype=np.uint8)
        d[: b.size] = b
        return ((d.reshape(nb, 4) @ self._G) % 2).astype(np.uint8).ravel()

    def decode(self, llr, n_info, hard=False, iterations=50):
        nb = -(-n_info // 4)
        x = np.asarray(llr[: nb * 7], dtype=np.float32).reshape(nb, 7)
        if hard:
            x = np.sign(x)
        best = np.argmax(x @ self._pm.T, axis=1)
        return self._msgs[best].ravel()[:n_info]


class Convolutional(FecScheme):
    def __init__(self, fid, num, den):
        self.id = fid
        self._rate = (num, den)
        self.rate = num / den
        self.name = f"convolutional r={num}/{den}"
        self.short = f"conv{num}{den}"
        stolen = {(1, 2): "", (2, 3): ", punctured from 1/2", (3, 4): ", punctured from 1/2"}[(num, den)]
        self.description = f"K=7 (133,171) convolutional code{stolen}, soft-decision Viterbi (802.11a)."

    def n_coded(self, k):
        return conv.coded_length(k, self._rate)

    def encode(self, bits):
        return conv.encode(bits, self._rate)

    def decode(self, llr, n_info, hard=False, iterations=50):
        return conv.decode(llr, n_info, self._rate, hard=hard)


class Ldpc(FecScheme):
    def __init__(self, fid, num, den):
        self.id = fid
        self._rate = (num, den)
        self.rate = num / den
        self.name = f"LDPC r={num}/{den}"
        self.short = f"ldpc{num}{den}"
        self.description = (f"n=1944 repeat-accumulate LDPC, rate {num}/{den}, girth >= 6, "
                            f"normalised min-sum decoding.")
        self.last_iterations = 0

    @property
    def code(self):
        return ldpc.code_for_rate(*self._rate)

    def n_coded(self, k):
        return ldpc.coded_length(self.code, k)

    def encode(self, bits):
        return ldpc.encode(self.code, bits)

    def decode(self, llr, n_info, hard=False, iterations=50):
        bits, it = ldpc.decode(self.code, llr, n_info, iterations=iterations, hard=hard)
        self.last_iterations = it
        return bits


class RsConv(FecScheme):
    id, name, short = FEC_RS_CONV, "RS(255,223) + conv r=1/2", "rsconv"
    rate = 223.0 / 255.0 / 2.0
    description = ("Concatenated code (deep-space / DVB-S style): Reed-Solomon outer code fixes the burst errors "
                   "the Viterbi decoder leaves; bytes interleaved across codewords.")
    last_corrected = 0
    last_failures = 0

    def _layout(self, k):
        nbytes = -(-k // 8)
        sizes = rs.block_sizes(nbytes)
        lengths = [s + rs.NPAR for s in sizes]
        return nbytes, sizes, lengths

    def n_coded(self, k):
        nbytes, sizes, lengths = self._layout(k)
        return conv.coded_length(8 * sum(lengths), (1, 2))

    def encode(self, bits):
        b = np.asarray(bits, dtype=np.uint8)
        nbytes, sizes, lengths = self._layout(b.size)
        pad = np.zeros(nbytes * 8, dtype=np.uint8)
        pad[: b.size] = b
        data = np.packbits(pad, bitorder="little")
        cws, pos = [], 0
        for s in sizes:
            cws.append(rs.encode_block(data[pos:pos + s]))
            pos += s
        stream = np.concatenate(cws)[rs.interleave_order(lengths)]
        return conv.encode(np.unpackbits(stream, bitorder="little"), (1, 2))

    def decode(self, llr, n_info, hard=False, iterations=50):
        nbytes, sizes, lengths = self._layout(n_info)
        nbits = 8 * sum(lengths)
        bits = conv.decode(llr, nbits, (1, 2), hard=hard)
        stream = np.packbits(bits, bitorder="little")
        rows = np.empty(sum(lengths), dtype=np.uint8)
        rows[rs.interleave_order(lengths)] = stream
        out, pos = [], 0
        self.last_corrected = 0
        self.last_failures = 0
        for ln in lengths:
            data, nerr = rs.decode_block(rows[pos:pos + ln])
            if nerr < 0:
                self.last_failures += 1
            else:
                self.last_corrected += nerr
            out.append(data)
            pos += ln
        return np.unpackbits(np.concatenate(out), bitorder="little")[:n_info]


FEC_SCHEMES: Dict[int, FecScheme] = {
    FEC_NONE: NoCode(),
    FEC_REP3: Repetition3(),
    FEC_HAMMING74: Hamming74(),
    FEC_CONV12: Convolutional(FEC_CONV12, 1, 2),
    FEC_CONV23: Convolutional(FEC_CONV23, 2, 3),
    FEC_CONV34: Convolutional(FEC_CONV34, 3, 4),
    FEC_LDPC12: Ldpc(FEC_LDPC12, 1, 2),
    FEC_LDPC23: Ldpc(FEC_LDPC23, 2, 3),
    FEC_LDPC34: Ldpc(FEC_LDPC34, 3, 4),
    FEC_LDPC56: Ldpc(FEC_LDPC56, 5, 6),
    FEC_RS_CONV: RsConv(),
}

__all__ = ["FecScheme", "FEC_SCHEMES", "FEC_NONE", "FEC_REP3", "FEC_HAMMING74", "FEC_CONV12", "FEC_CONV23",
           "FEC_CONV34", "FEC_LDPC12", "FEC_LDPC23", "FEC_LDPC34", "FEC_LDPC56", "FEC_RS_CONV"]
