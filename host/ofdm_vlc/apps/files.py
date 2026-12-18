"""File and photo transfer over the light link.

One-way (carousel): the sender sends a META record (name, size, SHA-256, chunk count) and the chunks, repeating
the whole file `rounds` times; the receiver keeps every chunk it gets, so a chunk lost in one round is usually
caught in another. Duplex (repair): the receiver also sends NACK control messages listing the chunks it is still
missing (or "complete"); after the first round the sender then sends only those, and stops as soon as the
receiver confirms. Received files are checked against the SHA-256 and saved to ~/Downloads/ofdm_vlc/.
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import random
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from ..link import records as R

T_META = 1
T_CHUNK = 2
_META = struct.Struct("<BIQIH32sB")      # type, id, size, n_chunks, chunk_size, sha256, kind
_CHUNK = struct.Struct("<BII")           # type, id, index
KIND_FILE, KIND_IMAGE = 0, 1
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic"}
DEFAULT_DIR = Path.home() / "Downloads" / "ofdm_vlc"


def is_image(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXT


def _ranges(missing: List[int], limit: int = 300) -> List[List[int]]:
    out: List[List[int]] = []
    for i in sorted(missing):
        if out and out[-1][0] + out[-1][1] == i:
            out[-1][1] += 1
        else:
            if len(out) >= limit:
                break
            out.append([i, 1])
    return out


@dataclass
class OutgoingFile:
    file_id: int
    name: str
    data: bytes
    chunk_size: int
    rounds: int
    sha: bytes = b""
    kind: int = KIND_FILE
    round: int = 0
    next_index: int = 0
    chunks_sent: int = 0
    state: str = "sending"            # sending, repairing, done, delivered, cancelled
    repair: List[int] = field(default_factory=list)
    duplex: bool = False
    last_nack_t: float = 0.0
    quiet_until: float = 0.0          # ignore NACKs until chunks already in flight have arrived
    t_start: float = field(default_factory=time.monotonic)
    t_end: float = 0.0

    @property
    def n_chunks(self) -> int:
        return max(1, -(-len(self.data) // self.chunk_size))

    @property
    def progress(self) -> float:
        if self.state in ("done", "delivered"):
            return 1.0
        return min(1.0, (self.round * self.n_chunks + self.next_index) / (self.rounds * self.n_chunks))


@dataclass
class IncomingFile:
    file_id: int
    name: str = "?"
    size: int = 0
    n_chunks: int = 0
    chunk_size: int = 0
    sha: bytes = b""
    kind: int = KIND_FILE
    chunks: Dict[int, bytes] = field(default_factory=dict)
    have_meta: bool = False
    state: str = "receiving"          # receiving, complete, bad-hash
    path: Optional[Path] = None
    t_first: float = field(default_factory=time.monotonic)
    t_done: float = 0.0
    duplicates: int = 0

    @property
    def progress(self) -> float:
        if self.state == "complete":   # the chunks are released once the file is saved
            return 1.0
        return len(self.chunks) / self.n_chunks if self.n_chunks else 0.0

    def missing(self) -> List[int]:
        return [i for i in range(self.n_chunks) if i not in self.chunks]

    @property
    def is_image(self) -> bool:
        return self.kind == KIND_IMAGE or is_image(self.name)


class FileApp:
    """Sends and receives files on one node. Listeners: on_progress(obj), on_complete(IncomingFile)."""

    META_EVERY = 32

    def __init__(self, node, out_dir: Optional[os.PathLike] = None, chunk_size: int = 1024, rounds: int = 3,
                 max_queue_bytes: int = 64 * 1024, priority: int = 4, nack_period_s: float = 0.5):
        self.node = node
        self.out_dir = Path(out_dir) if out_dir else DEFAULT_DIR
        self.chunk_size = int(chunk_size)
        self.rounds = int(rounds)
        self.max_queue_bytes = max_queue_bytes
        self.priority = priority
        self.nack_period_s = nack_period_s
        self.outgoing: Dict[int, OutgoingFile] = {}
        self.incoming: Dict[int, IncomingFile] = {}
        self._pending: Dict[int, Dict[int, bytes]] = {}   # chunks seen before their META
        self._done_ids: Dict[int, float] = {}
        self._progress_cbs: List[Callable] = []
        self._complete_cbs: List[Callable] = []
        self._lock = threading.RLock()
        self._running = True
        node.subscribe(R.PORT_FILES, self._on_data)
        node.subscribe_control(R.CTRL_NACK, self._on_nack)
        self._thread = threading.Thread(target=self._loop, name=f"{node.name}-files", daemon=True)
        self._thread.start()

    # ---- public API
    def on_progress(self, cb: Callable) -> None:
        self._progress_cbs.append(cb)

    def on_complete(self, cb: Callable) -> None:
        self._complete_cbs.append(cb)

    def send_file(self, path: os.PathLike, rounds: Optional[int] = None) -> OutgoingFile:
        p = Path(path)
        return self.send_bytes(p.name, p.read_bytes(), rounds)

    def send_bytes(self, name: str, data: bytes, rounds: Optional[int] = None) -> OutgoingFile:
        fid = random.getrandbits(32)
        f = OutgoingFile(fid, os.path.basename(name), bytes(data), self.chunk_size,
                         self.rounds if rounds is None else max(1, int(rounds)),
                         sha=hashlib.sha256(data).digest(), kind=KIND_IMAGE if is_image(name) else KIND_FILE)
        with self._lock:
            self.outgoing[fid] = f
        self.node.log(f"sending {f.name} ({len(data)} B, {f.n_chunks} chunks, {f.rounds} rounds)")
        return f

    def cancel(self, file_id: int) -> None:
        with self._lock:
            f = self.outgoing.get(file_id)
            if f and f.state in ("sending", "repairing"):
                f.state = "cancelled"

    def close(self) -> None:
        self._running = False
        self._thread.join(timeout=2.0)

    # ---- sender
    def _meta(self, f: OutgoingFile) -> bytes:
        name = f.name.encode("utf-8")[:200]
        return _META.pack(T_META, f.file_id, len(f.data), f.n_chunks, f.chunk_size, f.sha, f.kind) + name

    def _chunk(self, f: OutgoingFile, i: int) -> bytes:
        return _CHUNK.pack(T_CHUNK, f.file_id, i) + f.data[i * f.chunk_size:(i + 1) * f.chunk_size]

    def _send(self, data: bytes) -> None:
        self.node.send(R.PORT_FILES, data, self.priority)

    def _pump(self, f: OutgoingFile) -> bool:
        """Queue the next record of transfer f. Returns False when it has nothing to send right now."""
        now = time.monotonic()
        if f.state == "sending":
            if f.next_index == 0 and f.round < f.rounds:
                self._send(self._meta(f))
            if f.next_index % self.META_EVERY == self.META_EVERY - 1:
                self._send(self._meta(f))
            self._send(self._chunk(f, f.next_index))
            f.chunks_sent += 1
            f.next_index += 1
            if f.next_index >= f.n_chunks:
                f.next_index = 0
                f.round += 1
                self._send(self._meta(f))
                if f.duplex or (self.node.hears_peer() and self.node.rx_enabled):
                    f.duplex = True
                    f.state = "repairing"            # wait for the receiver's NACK
                    f.last_nack_t = max(f.last_nack_t, now - 0.5)
                    f.quiet_until = now + 0.3
                elif f.round >= f.rounds:
                    f.state = "done"
                    f.t_end = now
                    self.node.log(f"{f.name}: sent {f.rounds} rounds")
            return True
        if f.state == "repairing":
            if f.repair:
                i = f.repair.pop(0)
                self._send(self._chunk(f, i))
                f.chunks_sent += 1
                f.quiet_until = now + 0.3
                return True
            if now - f.last_nack_t > 2.0:            # receiver went quiet: fall back to a full round
                f.duplex = False
                if f.round >= f.rounds:
                    f.state = "done"
                    f.t_end = now
                else:
                    f.state = "sending"
            return False
        return False

    def _loop(self) -> None:
        last_nack = 0.0
        while self._running:
            busy = False
            with self._lock:
                active = [f for f in self.outgoing.values() if f.state in ("sending", "repairing")]
            for f in active:
                if self.node.queued_bytes(R.PORT_FILES) >= self.max_queue_bytes:
                    break
                with self._lock:
                    if self._pump(f):
                        busy = True
                        self._notify(self._progress_cbs, f)
            now = time.monotonic()
            if now - last_nack >= self.nack_period_s:
                last_nack = now
                self._send_nacks(now)
            if not busy:
                time.sleep(0.01)

    def _on_nack(self, obj, frame) -> None:
        if not isinstance(obj, dict):
            return
        with self._lock:
            f = self.outgoing.get(int(obj.get("file", -1)))
            if f is None or f.state in ("delivered", "cancelled"):
                return
            f.duplex = True
            f.last_nack_t = time.monotonic()
            if obj.get("complete"):
                f.state = "delivered"
                f.t_end = time.monotonic()
                self.node.log(f"{f.name}: receiver confirmed ({f.chunks_sent} chunks sent)")
                self._notify(self._progress_cbs, f)
                return
            if f.state in ("repairing", "done") and time.monotonic() >= f.quiet_until and not f.repair:
                missing: List[int] = []
                for start, count in obj.get("missing", []):
                    missing.extend(range(int(start), min(int(start) + int(count), f.n_chunks)))
                f.repair = missing
                if f.state == "done":
                    f.state = "repairing"

    # ---- receiver
    def _on_data(self, data: bytes, frame) -> None:
        if not data:
            return
        t = data[0]
        with self._lock:
            if t == T_META and len(data) >= _META.size:
                _, fid, size, n, cs, sha, kind = _META.unpack_from(data, 0)
                name = data[_META.size:].decode("utf-8", "replace") or f"file_{fid:08x}"
                if fid in self._done_ids:
                    return
                inc = self.incoming.get(fid)
                if inc is None:
                    inc = self.incoming[fid] = IncomingFile(fid)
                    self.node.log(f"receiving {name} ({size} B)")
                if not inc.have_meta:
                    inc.name, inc.size, inc.n_chunks, inc.chunk_size, inc.sha, inc.kind = \
                        os.path.basename(name), size, n, cs, sha, kind
                    inc.have_meta = True
                    for i, c in self._pending.pop(fid, {}).items():
                        inc.chunks.setdefault(i, c)
                self._check_complete(inc)
            elif t == T_CHUNK and len(data) >= _CHUNK.size:
                _, fid, idx = _CHUNK.unpack_from(data, 0)
                if fid in self._done_ids:
                    return
                body = data[_CHUNK.size:]
                inc = self.incoming.get(fid)
                if inc is None or not inc.have_meta:
                    pend = self._pending.setdefault(fid, {})
                    if len(pend) < 8192:
                        pend[idx] = body
                    if inc is None:
                        self.incoming[fid] = IncomingFile(fid)
                    return
                if idx in inc.chunks:
                    inc.duplicates += 1
                    return
                if idx < inc.n_chunks:
                    inc.chunks[idx] = body
                    self._notify(self._progress_cbs, inc)
                    self._check_complete(inc)

    def _check_complete(self, inc: IncomingFile) -> None:
        if not inc.have_meta or inc.state != "receiving" or len(inc.chunks) < inc.n_chunks:
            return
        data = b"".join(inc.chunks[i] for i in range(inc.n_chunks))[:inc.size]
        inc.t_done = time.monotonic()
        self._done_ids[inc.file_id] = inc.t_done
        if hashlib.sha256(data).digest() != inc.sha:
            inc.state = "bad-hash"
            self.node.log(f"{inc.name}: SHA-256 mismatch, discarded")
            self._notify(self._progress_cbs, inc)
            return
        self.out_dir.mkdir(parents=True, exist_ok=True)
        path = self.out_dir / inc.name
        stem, suf, k = path.stem, path.suffix, 1
        while path.exists():
            path = self.out_dir / f"{stem} ({k}){suf}"
            k += 1
        path.write_bytes(data)
        inc.path = path
        inc.state = "complete"
        inc.chunks = {}
        self.node.log(f"received {inc.name}: {inc.size} B in {inc.t_done - inc.t_first:.1f} s, SHA-256 ok -> {path}")
        self._notify(self._progress_cbs, inc)
        self._notify(self._complete_cbs, inc)

    def _send_nacks(self, now: float) -> None:
        """Duplex repair: tell the sender what is missing (only when this node also transmits)."""
        if not getattr(self.node, "tx_enabled", False):
            return
        with self._lock:
            for fid, t in list(self._done_ids.items()):
                if now - t < 5.0:
                    self.node.send_control(R.CTRL_NACK, {"file": fid, "complete": True})
                elif now - t > 60.0:
                    del self._done_ids[fid]
            for inc in self.incoming.values():
                if inc.state == "receiving" and inc.have_meta:
                    self.node.send_control(R.CTRL_NACK, {"file": inc.file_id, "complete": False,
                                                         "have": len(inc.chunks),
                                                         "missing": _ranges(inc.missing())})

    def _notify(self, cbs, obj) -> None:
        for cb in list(cbs):
            try:
                cb(obj)
            except Exception:
                pass


def guess_mime(name: str) -> str:
    return mimetypes.guess_type(name)[0] or "application/octet-stream"
