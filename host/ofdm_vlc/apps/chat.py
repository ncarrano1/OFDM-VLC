"""Text chat. Every message goes out `repeats` times, `spacing_s` apart (a one-way link has no ACKs);
receivers drop the duplicates by (sender, message id)."""
from __future__ import annotations

import collections
import random
import struct
import threading
import time
from dataclasses import dataclass
from typing import Callable, List

from ..link.records import PORT_CHAT

_HDR = struct.Struct("<IdB")     # message id, unix time, sender-name length
MAX_TEXT_BYTES = 4000


@dataclass
class ChatMessage:
    msg_id: int
    sender: str
    time: float
    text: str
    local: bool


class ChatApp:
    def __init__(self, node, name: str = None, repeats: int = 3, spacing_s: float = 0.15, priority: int = 1):
        self.node = node
        self.name = name or node.name
        self.repeats = max(1, int(repeats))
        self.spacing_s = spacing_s
        self.priority = priority
        self.history: List[ChatMessage] = []
        self._listeners: List[Callable[[ChatMessage], None]] = []
        self._seen: "collections.OrderedDict" = collections.OrderedDict()
        self._next_id = random.getrandbits(32)
        self._lock = threading.Lock()
        self.duplicates = 0
        node.subscribe(PORT_CHAT, self._on_data)

    def on_message(self, cb: Callable[[ChatMessage], None]) -> None:
        self._listeners.append(cb)

    def send(self, text: str) -> ChatMessage:
        body = text.encode("utf-8")[:MAX_TEXT_BYTES]
        name = self.name.encode("utf-8")[:64]
        with self._lock:
            mid = self._next_id
            self._next_id = (self._next_id + 1) & 0xFFFFFFFF
        msg = ChatMessage(mid, self.name, time.time(), body.decode("utf-8", "ignore"), True)
        data = _HDR.pack(mid, msg.time, len(name)) + name + body
        self.node.send(PORT_CHAT, data, self.priority)
        for k in range(1, self.repeats):
            t = threading.Timer(k * self.spacing_s, self.node.send, args=(PORT_CHAT, data, self.priority))
            t.daemon = True
            t.start()
        self.history.append(msg)
        self._notify(msg)
        return msg

    def _on_data(self, data: bytes, frame) -> None:
        if len(data) < _HDR.size:
            return
        mid, t, n = _HDR.unpack_from(data, 0)
        name = data[_HDR.size:_HDR.size + n].decode("utf-8", "replace")
        text = data[_HDR.size + n:].decode("utf-8", "replace")
        key = (name, mid)
        with self._lock:
            if key in self._seen:
                self.duplicates += 1
                return
            self._seen[key] = True
            while len(self._seen) > 2000:
                self._seen.popitem(last=False)
        msg = ChatMessage(mid, name, t, text, False)
        self.history.append(msg)
        self._notify(msg)

    def _notify(self, msg: ChatMessage) -> None:
        for cb in list(self._listeners):
            try:
                cb(msg)
            except Exception:
                pass
