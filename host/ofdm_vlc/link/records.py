"""MAC records: the units packed into one PHY frame payload, plus fragmentation and control messages.

PHY payload = one or more records:  port:u8 | flags:u8 | length:u16 LE | data[length]
A record with FLAG_FRAGMENT carries one piece of a message that did not fit in a frame; its data starts with
msg_id:u16 | index:u16 | last:u8, and the receiver's Reassembler rebuilds the message.
Port 0 carries control messages: type:u8 followed by JSON (BEACON, LINK_REPORT, NACK) or binary (LOADING).
"""
from __future__ import annotations

import json
import struct
import time
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np

PORT_CONTROL = 0
PORT_CHAT = 1
PORT_FILES = 2
PORT_TUNNEL = 3
PORT_TEST = 4
PORT_NAMES = {PORT_CONTROL: "control", PORT_CHAT: "chat", PORT_FILES: "files", PORT_TUNNEL: "tunnel",
              PORT_TEST: "test"}

FLAG_FRAGMENT = 0x01

REC_HDR = struct.Struct("<BBH")
FRAG_HDR = struct.Struct("<HHB")
MAX_RECORD_DATA = 0xFFFF

CTRL_BEACON = 1
CTRL_LOADING = 2
CTRL_LINK_REPORT = 3
CTRL_NACK = 4
CTRL_NAMES = {CTRL_BEACON: "beacon", CTRL_LOADING: "loading", CTRL_LINK_REPORT: "link-report", CTRL_NACK: "nack"}


@dataclass
class Record:
    port: int
    flags: int
    data: bytes

    @property
    def size(self) -> int:
        return REC_HDR.size + len(self.data)


def pack_records(records: Iterable[Record]) -> bytes:
    out = bytearray()
    for r in records:
        if len(r.data) > MAX_RECORD_DATA:
            raise ValueError("record too long")
        out += REC_HDR.pack(r.port & 0xFF, r.flags & 0xFF, len(r.data))
        out += r.data
    return bytes(out)


def unpack_records(payload: bytes) -> List[Record]:
    """Split a frame payload into records. A truncated tail (corruption) ends the list."""
    out: List[Record] = []
    pos, n = 0, len(payload)
    while pos + REC_HDR.size <= n:
        port, flags, length = REC_HDR.unpack_from(payload, pos)
        pos += REC_HDR.size
        if pos + length > n:
            break
        out.append(Record(port, flags, bytes(payload[pos:pos + length])))
        pos += length
    return out


def fragment_record(port: int, msg_id: int, index: int, last: bool, piece: bytes) -> Record:
    return Record(port, FLAG_FRAGMENT, FRAG_HDR.pack(msg_id & 0xFFFF, index & 0xFFFF, 1 if last else 0) + piece)


class Reassembler:
    """Rebuilds fragmented messages; incomplete ones expire after `timeout_s`."""

    def __init__(self, timeout_s: float = 3.0):
        self.timeout_s = timeout_s
        self._parts: Dict[Tuple[int, int], Dict[int, bytes]] = {}
        self._last: Dict[Tuple[int, int], int] = {}
        self._t: Dict[Tuple[int, int], float] = {}
        self.expired = 0

    def add(self, rec: Record, now: Optional[float] = None) -> Optional[bytes]:
        if not rec.flags & FLAG_FRAGMENT:
            return rec.data
        if len(rec.data) < FRAG_HDR.size:
            return None
        msg_id, index, last = FRAG_HDR.unpack_from(rec.data, 0)
        key = (rec.port, msg_id)
        parts = self._parts.setdefault(key, {})
        parts[index] = rec.data[FRAG_HDR.size:]
        self._t[key] = time.monotonic() if now is None else now
        if last:
            self._last[key] = index
        if key in self._last and len(parts) == self._last[key] + 1:
            data = b"".join(parts[i] for i in range(self._last[key] + 1))
            self._drop(key)
            return data
        return None

    def expire(self, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        for key in [k for k, t in self._t.items() if now - t > self.timeout_s]:
            self._drop(key)
            self.expired += 1

    def _drop(self, key) -> None:
        self._parts.pop(key, None)
        self._last.pop(key, None)
        self._t.pop(key, None)


# ---------------------------------------------------------------- control messages
def ctrl_json(msg_type: int, obj: dict) -> bytes:
    return bytes([msg_type]) + json.dumps(obj, separators=(",", ":")).encode()


def ctrl_loading(table_id: int, bits: np.ndarray) -> bytes:
    b = np.asarray(bits, dtype=np.uint8)
    return bytes([CTRL_LOADING, table_id & 0xFF]) + struct.pack("<H", len(b)) + b.tobytes()


def parse_ctrl(data: bytes) -> Tuple[int, object]:
    """Returns (type, decoded): dict for JSON messages, (table_id, bits) for LOADING; (0, None) if malformed."""
    if not data:
        return 0, None
    t = data[0]
    try:
        if t == CTRL_LOADING:
            table_id = data[1]
            (n,) = struct.unpack_from("<H", data, 2)
            bits = np.frombuffer(data[4:4 + n], dtype=np.uint8).copy()
            if len(bits) != n:
                return 0, None
            return t, (table_id, bits)
        if t in (CTRL_BEACON, CTRL_LINK_REPORT, CTRL_NACK):
            return t, json.loads(data[1:].decode())
    except Exception:
        return 0, None
    return t, None
