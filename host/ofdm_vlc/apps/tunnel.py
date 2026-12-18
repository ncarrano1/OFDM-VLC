"""UDP tunnel: datagrams sent to a local UDP port come out of a UDP port on the far computer.

This is the "H.264 over UDP" path of the system: ffmpeg sends MPEG-TS datagrams to 127.0.0.1:<listen_port>,
the tunnel carries each datagram as one record (port 3: stream id u8, sequence u16, datagram) and the far node
re-emits it to
<forward_host>:<forward_port>, where ffplay (or any UDP program) listens. Several tunnels can share the link with
different stream ids (default: 0 = video, 1 = audio). Live media must not build up latency, so the node's tunnel
queue is bounded and the oldest datagrams are dropped first when the light link is slower than the stream.
"""
from __future__ import annotations

import socket
import struct
import threading
import time
from typing import Optional

from ..link.records import PORT_TUNNEL

_HDR = struct.Struct("<BH")    # stream id, datagram sequence number
STREAM_VIDEO = 0
STREAM_AUDIO = 1
DEFAULT_PORTS = {STREAM_VIDEO: (5600, 5601), STREAM_AUDIO: (5602, 5603)}


class UdpTunnel:
    def __init__(self, node, listen_port: Optional[int] = None, forward_port: Optional[int] = None,
                 stream_id: int = STREAM_VIDEO, forward_host: str = "127.0.0.1", listen_host: str = "127.0.0.1",
                 priority: Optional[int] = None, queue_limit_bytes: int = 256 * 1024):
        self.node = node
        self.listen_port = listen_port
        self.forward = (forward_host, forward_port) if forward_port else None
        self.listen_host = listen_host
        self.stream_id = int(stream_id) & 0xFF
        self.priority = priority if priority is not None else (2 if stream_id == STREAM_AUDIO else 3)
        self.tx_datagrams = self.tx_bytes = self.rx_datagrams = self.rx_bytes = 0
        self.rx_lost = 0                  # datagrams missing in the sequence (lost on the light link)
        self.forward_errors = 0           # local UDP send failures (nothing listening, buffer full)
        self._tx_seq = 0
        self._rx_seq: Optional[int] = None
        self._running = False
        self._rx_sock: Optional[socket.socket] = None
        self._out_sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._t0 = time.monotonic()
        node.set_port_limit(PORT_TUNNEL, queue_limit_bytes)

    def start(self) -> "UdpTunnel":
        self._running = True
        if self.forward:
            self._out_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.node.subscribe(PORT_TUNNEL, self._on_data)
        if self.listen_port:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
            s.bind((self.listen_host, int(self.listen_port)))
            s.settimeout(0.2)
            self._rx_sock = s
            self._thread = threading.Thread(target=self._pump, name=f"tunnel-{self.listen_port}", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.0)
        if self._rx_sock:
            self._rx_sock.close()
            self._rx_sock = None
        if self.forward:
            self.node.unsubscribe(PORT_TUNNEL, self._on_data)
        if self._out_sock:
            self._out_sock.close()
            self._out_sock = None

    def _pump(self) -> None:
        while self._running and self._rx_sock is not None:
            try:
                data, _ = self._rx_sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            hdr = _HDR.pack(self.stream_id, self._tx_seq)
            self._tx_seq = (self._tx_seq + 1) & 0xFFFF
            self.node.send(PORT_TUNNEL, hdr + data, self.priority)
            self.tx_datagrams += 1
            self.tx_bytes += len(data)

    def _on_data(self, data: bytes, frame) -> None:
        if len(data) < _HDR.size or data[0] != self.stream_id or self._out_sock is None:
            return
        _, seq = _HDR.unpack_from(data, 0)
        if self._rx_seq is not None:
            gap = (seq - self._rx_seq - 1) & 0xFFFF
            if 0 < gap < 4096:
                self.rx_lost += gap
        self._rx_seq = seq
        payload = data[_HDR.size:]
        self.rx_datagrams += 1
        self.rx_bytes += len(payload)
        try:
            self._out_sock.sendto(payload, self.forward)
        except OSError:
            self.forward_errors += 1

    @property
    def dropped(self) -> int:
        return self.node.dropped(PORT_TUNNEL)

    def describe(self) -> str:
        dt = max(1e-3, time.monotonic() - self._t0)
        parts = []
        if self.listen_port:
            parts.append(f"udp:{self.listen_port} -> light: {self.tx_datagrams} dgrams, {8 * self.tx_bytes / dt / 1e3:.0f} kb/s")
        if self.forward:
            parts.append(f"light -> udp:{self.forward[1]}: {self.rx_datagrams} dgrams, {8 * self.rx_bytes / dt / 1e3:.0f} kb/s")
        if self.rx_lost:
            parts.append(f"{self.rx_lost} lost on the link "
                         f"({100.0 * self.rx_lost / max(1, self.rx_lost + self.rx_datagrams):.1f} %)")
        if self.dropped:
            parts.append(f"{self.dropped} dropped before sending (link slower than stream)")
        return "; ".join(parts)
