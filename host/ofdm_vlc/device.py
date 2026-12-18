"""USB device layer: one ofdm_vlc board.

Board talks to the firmware over the vendor protocol in protocol.py (firmware/src/protocol.h):
  - control requests for info, status, sample rate, TX/RX start/stop, DAC phase, ADC edge and idle code;
  - a TX writer thread that streams uint8 DAC codes to EP 0x01 in whole 16 KB blocks (a short packet would end a
    firmware ring block early and insert idle samples, so partial blocks are only sent, padded, at tx_stop);
  - an RX reader thread that reads EP 0x81, checks the per-block sequence tags, undoes the ADC->DCMI bit swap and
    queues RxChunk objects (split wherever samples were lost).
sim/medium.py provides SimBoard with the same API for running without hardware.
"""
from __future__ import annotations

import collections
import threading
import time
from dataclasses import dataclass
from typing import Deque, List, Optional

import numpy as np

from . import protocol as P
from .libusb import (LIBUSB_ERROR_NO_DEVICE, LIBUSB_ERROR_PIPE, UsbDeviceEntry, UsbError, default_context)


class DeviceError(RuntimeError):
    """The board refused a request (code = protocol ERR_*) or the USB link failed (code = None)."""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


@dataclass
class RxChunk:
    samples: np.ndarray   # int16 MS9280 codes 0..1023, bit order fixed, tags removed; multiple of 8192 long
    gap_before: bool      # samples were lost right before this chunk
    first_index: int      # absolute index of samples[0] since rx_start (lost blocks counted when known)
    t_host: float         # time.monotonic() at reception


def list_boards() -> List[UsbDeviceEntry]:
    """All ofdm_vlc boards on USB (serial, bus/address, speed)."""
    return default_context().list(P.USB_VID, P.USB_PID)


class Board:
    """One ofdm_vlc board over USB. Thread-safe; use as a context manager."""

    READ_BLOCKS = 8    # 128 KB per bulk IN read (6.5 ms at 10 MSPS)
    WRITE_BLOCKS = 4   # up to 64 KB per bulk OUT write

    def __init__(self, serial: Optional[str] = None, max_tx_queue_s: float = 0.05, rx_queue_s: float = 2.0,
                 _dev=None):
        """Open the board with this USB serial number (None = the first one found).
        _dev: an already-open handle with the libusb.DeviceHandle methods (tests use a fake)."""
        if _dev is None:
            _dev = default_context().open(P.USB_VID, P.USB_PID, serial)
            try:
                _dev.claim(0)
            except Exception:
                _dev.close()
                raise
        self._dev = _dev
        self._ctrl_lock = threading.Lock()
        self.info = P.DeviceInfo.unpack(self._in(P.REQ_GET_INFO, P.INFO_SIZE))
        if self.info.proto_version != P.PROTO_VERSION:
            self._dev.close()
            raise DeviceError(f"firmware speaks protocol {self.info.proto_version}, host expects {P.PROTO_VERSION}")
        self.serial = self._dev.serial or self.info.serial
        self.usb_speed = self._dev.speed
        self.sample_rate = float(self.status().rate_hz)
        self.max_tx_queue_s = max_tx_queue_s
        self.rx_queue_s = rx_queue_s
        self.tx_idle_code = 128
        # TX streaming state
        self._txq: Deque[np.ndarray] = collections.deque()
        self._txq_bytes = 0
        self._tx_cv = threading.Condition()
        self._tx_thread: Optional[threading.Thread] = None
        self._tx_run = False
        self._tx_flush = True
        # RX streaming state
        self._rxq: Deque[RxChunk] = collections.deque()
        self._rxq_samples = 0
        self._rx_cv = threading.Condition()
        self._rx_thread: Optional[threading.Thread] = None
        self._rx_run = False
        self._rx_seq = 0
        self._rx_index = 0
        self._rx_dropped_gap = False
        # counters for the GUI
        self.tx_bytes = 0
        self.rx_bytes = 0
        self.host_rx_overflows = 0
        self.usb_errors = 0
        self.last_usb_error = ""

    # ------------------------------------------------------------ control requests
    def _explain(self, e: UsbError, req: int) -> DeviceError:
        if e.code == LIBUSB_ERROR_PIPE:  # STALL: the firmware refused the request; ask it why
            try:
                st = P.DeviceStatus.unpack(self._dev.control_in(P.RT_VENDOR_IN, P.REQ_GET_STATUS, 0, 0,
                                                                P.STATUS_SIZE))
                return DeviceError(f"board refused request 0x{req:02X}: "
                                   f"{P.ERR_NAMES.get(st.last_error, st.last_error)}", st.last_error)
            except UsbError:
                pass
        return DeviceError(str(e))

    def _in(self, req: int, length: int, value: int = 0, index: int = 0) -> bytes:
        with self._ctrl_lock:
            try:
                return self._dev.control_in(P.RT_VENDOR_IN, req, value, index, length)
            except UsbError as e:
                raise self._explain(e, req) from None

    def _out(self, req: int, value: int = 0, index: int = 0) -> None:
        with self._ctrl_lock:
            try:
                self._dev.control_out(P.RT_VENDOR_OUT, req, value, index)
            except UsbError as e:
                raise self._explain(e, req) from None

    def status(self) -> P.DeviceStatus:
        return P.DeviceStatus.unpack(self._in(P.REQ_GET_STATUS, P.STATUS_SIZE))

    def refresh_info(self) -> P.DeviceInfo:
        self.info = P.DeviceInfo.unpack(self._in(P.REQ_GET_INFO, P.INFO_SIZE))
        return self.info

    @property
    def high_speed(self) -> bool:
        return self.info.usb_speed == 2

    def set_rate(self, hz: float) -> float:
        khz = int(round(hz / 1000.0))
        if not P.RATE_MIN_KHZ <= khz <= P.RATE_MAX_KHZ:
            raise ValueError(f"sample rate {hz / 1e6:.3f} MSPS outside {P.RATE_MIN_KHZ / 1e3:.0f}.."
                             f"{P.RATE_MAX_KHZ / 1e3:.0f} MSPS")
        self._out(P.REQ_SET_RATE, khz)
        self.sample_rate = float(self.status().rate_hz)
        return self.sample_rate

    def set_dac_phase(self, ticks: int) -> None:
        self._out(P.REQ_SET_DAC_PHASE, int(ticks))

    def set_tx_idle(self, code: int) -> None:
        self._out(P.REQ_SET_TX_IDLE, int(code) & 0xFF)
        self.tx_idle_code = int(code) & 0xFF

    def clear_counters(self) -> None:
        self._out(P.REQ_CLEAR_COUNTERS)

    # ------------------------------------------------------------ TX
    def tx_start(self, source: int = P.TX_SRC_USB, param: int = 0, force: bool = False) -> None:
        """Start the DAC. source=TX_SRC_USB streams what write() queues; the others are firmware test patterns.
        Raises DeviceError(code=ERR_POWER) if the USB port does not advertise >= 1.5 A and force is False."""
        self._stop_tx_thread(flush=False)
        index = (int(param) & 0xFF) | (P.TX_FORCE if force else 0)
        self._out(P.REQ_TX_START, int(source), index)
        if source == P.TX_SRC_USB:
            with self._tx_cv:
                self._txq.clear()
                self._txq_bytes = 0
                self._tx_run = True
            self._tx_thread = threading.Thread(target=self._tx_loop, name=f"tx-{self.serial[-6:]}", daemon=True)
            self._tx_thread.start()

    def tx_stop(self, drain: bool = False, timeout: float = 2.0) -> None:
        """Stop the DAC. drain=True first sends what is queued and waits until the board has played it."""
        if drain:
            self.tx_drain(timeout)
        self._stop_tx_thread(flush=drain)
        self._out(P.REQ_TX_STOP)

    def tx_drain(self, timeout: float = 2.0) -> bool:
        """Send everything queued (last block padded with the idle code) and wait until the board played it."""
        t_end = time.monotonic() + timeout
        with self._tx_cv:
            rem = self._txq_bytes % P.TX_BLOCK_BYTES
            if rem:
                self._txq.append(np.full(P.TX_BLOCK_BYTES - rem, self.tx_idle_code, np.uint8))
                self._txq_bytes += P.TX_BLOCK_BYTES - rem
                self._tx_cv.notify_all()
            while self._txq_bytes and time.monotonic() < t_end:
                self._tx_cv.wait(0.02)
        while time.monotonic() < t_end:
            st = self.status()
            if st.tx_blocks_played >= st.tx_blocks_in:
                return True
            time.sleep(0.005)
        return False

    def write(self, codes: np.ndarray) -> None:
        """Queue DAC codes for streaming. Blocks while more than max_tx_queue_s seconds are queued."""
        a = np.ascontiguousarray(codes, dtype=np.uint8).ravel()
        if not a.size:
            return
        limit = int(self.max_tx_queue_s * self.sample_rate)
        with self._tx_cv:
            while self._tx_run and self._txq_bytes and self._txq_bytes + a.size > limit:
                self._tx_cv.wait(0.05)
            if not self._tx_run:
                raise DeviceError("TX streaming is not running (call tx_start first)")
            self._txq.append(a)
            self._txq_bytes += a.size
            self._tx_cv.notify_all()

    def tx_queued_s(self) -> float:
        return self._txq_bytes / self.sample_rate

    def rx_queued_s(self) -> float:
        """Seconds of received samples waiting on the host side (not yet read())."""
        return self._rxq_samples / self.sample_rate

    def _take(self, n: int) -> np.ndarray:
        parts, need = [], n
        while need:
            a = self._txq[0]
            if a.size <= need:
                parts.append(a)
                self._txq.popleft()
                need -= a.size
            else:
                parts.append(a[:need])
                self._txq[0] = a[need:]
                need = 0
        self._txq_bytes -= n
        return np.concatenate(parts) if len(parts) > 1 else np.array(parts[0], copy=True)

    def _tx_loop(self) -> None:
        blk = P.TX_BLOCK_BYTES
        while True:
            with self._tx_cv:
                while self._tx_run and self._txq_bytes < blk:
                    self._tx_cv.wait(0.05)
                if not self._tx_run and not self._tx_flush:
                    break
                if self._txq_bytes < blk:
                    if self._tx_run:
                        continue
                    if not (self._tx_flush and self._txq_bytes):
                        break
                    pad = blk - self._txq_bytes
                    self._txq.append(np.full(pad, self.tx_idle_code, np.uint8))
                    self._txq_bytes += pad
                n = min(self._txq_bytes // blk, self.WRITE_BLOCKS) * blk
                out = self._take(n)
                self._tx_cv.notify_all()
            off = 0
            while off < out.size:
                try:
                    sent = self._dev.bulk_write(P.EP_TX_OUT, out[off:], timeout_ms=500)
                except UsbError as e:
                    self.usb_errors += 1
                    self.last_usb_error = str(e)
                    if e.code == LIBUSB_ERROR_NO_DEVICE:
                        self._tx_run = False
                        return
                    time.sleep(0.01)
                    sent = 0
                off += sent
                self.tx_bytes += sent
                if not self._tx_run and not self._tx_flush:
                    break

    def _stop_tx_thread(self, flush: bool) -> None:
        t = self._tx_thread
        if t is None:
            return
        with self._tx_cv:
            self._tx_flush = flush
            self._tx_run = False
            self._tx_cv.notify_all()
        t.join(timeout=3.0)
        self._tx_thread = None
        with self._tx_cv:
            self._txq.clear()
            self._txq_bytes = 0
            self._tx_flush = True

    # ------------------------------------------------------------ RX
    def rx_start(self, rising_edge: bool = False) -> None:
        """Start the ADC clock and DCMI capture; samples arrive through read()."""
        self._stop_rx_thread()
        self._drain_in()
        with self._rx_cv:
            self._rxq.clear()
            self._rxq_samples = 0
            self._rx_seq = 0
            self._rx_index = 0
            self._rx_dropped_gap = False
            self._rx_run = True
        self._out(P.REQ_RX_START, 1 if rising_edge else 0)
        self._rx_thread = threading.Thread(target=self._rx_loop, name=f"rx-{self.serial[-6:]}", daemon=True)
        self._rx_thread.start()

    def rx_stop(self) -> None:
        self._out(P.REQ_RX_STOP)
        self._stop_rx_thread()
        self._drain_in()

    def read(self, timeout: float = 1.0) -> Optional[RxChunk]:
        """Next chunk of received samples, or None after timeout."""
        with self._rx_cv:
            if not self._rxq:
                self._rx_cv.wait(timeout)
            if not self._rxq:
                return None
            ch = self._rxq.popleft()
            self._rxq_samples -= ch.samples.size
            if self._rx_dropped_gap:
                ch.gap_before = True
                self._rx_dropped_gap = False
            return ch

    def capture(self, n_samples: int, rising_edge: bool = False, timeout: float = 10.0) -> np.ndarray:
        """Convenience for bring-up: start RX, collect n_samples (gaps ignored), stop RX."""
        self.rx_start(rising_edge)
        parts, got, t_end = [], 0, time.monotonic() + timeout
        try:
            while got < n_samples and time.monotonic() < t_end:
                ch = self.read(0.5)
                if ch is not None:
                    parts.append(ch.samples)
                    got += ch.samples.size
        finally:
            self.rx_stop()
        if got < n_samples:
            raise DeviceError(f"captured only {got} of {n_samples} samples")
        return np.concatenate(parts)[:n_samples]

    def _drain_in(self, max_reads: int = 64) -> None:
        buf = np.empty(P.RX_BLOCK_BYTES * self.READ_BLOCKS, np.uint8)
        for _ in range(max_reads):
            try:
                if self._dev.bulk_read_into(P.EP_RX_IN, buf, timeout_ms=20) == 0:
                    return
            except UsbError:
                return

    def _push(self, codes: np.ndarray, gap: bool, first_index: int) -> None:
        ch = RxChunk(codes, gap, first_index, time.monotonic())
        limit = int(self.rx_queue_s * self.sample_rate)
        with self._rx_cv:
            self._rxq.append(ch)
            self._rxq_samples += codes.size
            while self._rxq_samples > limit and len(self._rxq) > 1:  # consumer too slow: drop the oldest
                old = self._rxq.popleft()
                self._rxq_samples -= old.samples.size
                self._rx_dropped_gap = True
                self.host_rx_overflows += 1
            self._rx_cv.notify_all()

    def _rx_loop(self) -> None:
        nblk_samples = P.RX_BLOCK_SAMPLES
        buf = np.empty(self.READ_BLOCKS * nblk_samples, np.uint16)
        carry = np.empty(0, np.uint16)
        while self._rx_run:
            try:
                n = self._dev.bulk_read_into(P.EP_RX_IN, buf.view(np.uint8), timeout_ms=200)
            except UsbError as e:
                self.usb_errors += 1
                self.last_usb_error = str(e)
                if e.code == LIBUSB_ERROR_NO_DEVICE:
                    break
                time.sleep(0.01)
                continue
            if n <= 0:
                continue
            self.rx_bytes += n
            data = buf[: n // 2]
            data = np.concatenate([carry, data]) if carry.size else data.copy()
            whole = (data.size // nblk_samples) * nblk_samples
            carry = data[whole:].copy()
            if not whole:
                continue
            data = data[:whole]
            tags = data[::nblk_samples].astype(np.int64)
            seqs = (tags >> P.RX_TAG_SEQ_SHIFT) & P.RX_TAG_SEQ_MASK
            discs = (tags & P.RX_TAG_DISCONTINUITY) != 0
            codes = P.ADC_FROM_DCMI[(data & 0x3FF).astype(np.int64)]
            run_start, run_gap, run_index = 0, False, self._rx_index
            for b in range(seqs.size):
                missing = (int(seqs[b]) - self._rx_seq) % P.RX_SEQ_MODULO
                gap = bool(discs[b]) or missing != 0
                if gap:
                    if b > run_start:
                        self._push(codes[run_start * nblk_samples: b * nblk_samples], run_gap, run_index)
                    self._rx_index += missing * nblk_samples
                    run_start, run_gap, run_index = b, True, self._rx_index
                self._rx_seq = (int(seqs[b]) + 1) % P.RX_SEQ_MODULO
                self._rx_index += nblk_samples
            self._push(codes[run_start * nblk_samples:], run_gap, run_index)

    def _stop_rx_thread(self) -> None:
        t = self._rx_thread
        if t is None:
            return
        self._rx_run = False
        t.join(timeout=3.0)
        self._rx_thread = None

    # ------------------------------------------------------------ lifetime
    def close(self) -> None:
        try:
            if self._tx_thread is not None:
                self.tx_stop()
            if self._rx_thread is not None:
                self.rx_stop()
        except (DeviceError, UsbError):
            pass
        self._dev.close()

    def __enter__(self) -> "Board":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"<Board {self.serial} {self.usb_speed}-speed {self.sample_rate / 1e6:.2f} MSPS>"
