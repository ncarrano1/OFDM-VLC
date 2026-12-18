"""device.Board against a fake USB handle that behaves like the firmware (no hardware needed)."""
import threading
import time

import numpy as np
import pytest

from ofdm_vlc import protocol as P
from ofdm_vlc.device import Board, DeviceError
from ofdm_vlc.libusb import LIBUSB_ERROR_PIPE, UsbError


class FakeFirmware:
    """Just enough of the firmware: info/status, rate, TX/RX start/stop, RX blocks with tags, TX block sink."""

    def __init__(self, drop_after_blocks=None):
        self.serial = "FAKE0001"
        self.speed = "high"
        self.lock = threading.Lock()
        self.rate_div = 24
        self.last_error = 0
        self.rx_on = False
        self.tx_on = False
        self.rx_seq = 0
        self.rx_counter = 0
        self.drop_after_blocks = drop_after_blocks  # skip seq numbers once to emulate a ring overflow
        self.tx_writes = []
        self.rng = np.random.default_rng(7)
        self.sent_blocks = []

    def info(self):
        return P.DeviceInfo(P.INFO_MAGIC, P.PROTO_VERSION, P.FW_VERSION, (0xAAAA, 0xBBBB, 0xCCCC), 0x450, 0x2003,
                            480_000_000, 240_000_000, 60_000_000, 2, 12, 48, 0x17, P.TX_BLOCK_BYTES,
                            P.RX_BLOCK_BYTES, P.TX_BLOCKS, P.RX_BLOCKS, "test")

    def status(self):
        return P.DeviceStatus(0, 240_000_000 // self.rate_div, (P.ST_RX_ON if self.rx_on else 0) |
                              (P.ST_TX_ON if self.tx_on else 0) | P.ST_HIGH_SPEED, self.rate_div, 2, 0, 128,
                              P.PWR_1A5, self.last_error, 0, 0, 0, 0, 0, 0, 0, 0, 1980, 900, 0)

    # --- libusb.DeviceHandle interface
    def control_in(self, rt, req, value, index, length, timeout_ms=1000):
        assert rt == P.RT_VENDOR_IN
        if req == P.REQ_GET_INFO:
            return self.info().pack()[:length]
        if req == P.REQ_GET_STATUS:
            return self.status().pack()[:length]
        self.last_error = P.ERR_REQUEST
        raise UsbError(LIBUSB_ERROR_PIPE, "stall")

    def control_out(self, rt, req, value, index, data=b"", timeout_ms=1000):
        assert rt == P.RT_VENDOR_OUT
        if req == P.REQ_SET_RATE:
            if not P.RATE_MIN_KHZ <= value <= P.RATE_MAX_KHZ:
                self.last_error = P.ERR_RANGE
                raise UsbError(LIBUSB_ERROR_PIPE, "stall")
            self.rate_div = int(round(240_000 / value))
        elif req == P.REQ_RX_START:
            self.rx_on, self.rx_seq = True, 0
        elif req == P.REQ_RX_STOP:
            self.rx_on = False
        elif req == P.REQ_TX_START:
            if not index & P.TX_FORCE and False:
                pass
            self.tx_on = True
        elif req == P.REQ_TX_STOP:
            self.tx_on = False
        return 0

    def bulk_read_into(self, ep, buf, timeout_ms):
        assert ep == P.EP_RX_IN
        if not self.rx_on:
            time.sleep(timeout_ms / 1000 / 4)
            return 0
        words = buf.view(np.uint16)
        nblk = words.size // P.RX_BLOCK_SAMPLES
        for b in range(nblk):
            if self.drop_after_blocks is not None and self.rx_counter == self.drop_after_blocks:
                self.rx_seq = (self.rx_seq + 3) % P.RX_SEQ_MODULO   # 3 blocks lost on the board
                self.drop_after_blocks = None
            codes = self.rng.integers(0, 1024, P.RX_BLOCK_SAMPLES)
            self.sent_blocks.append(codes)
            words[b * P.RX_BLOCK_SAMPLES:(b + 1) * P.RX_BLOCK_SAMPLES] = P.encode_rx_block(codes, self.rx_seq)
            self.rx_seq = (self.rx_seq + 1) % P.RX_SEQ_MODULO
            self.rx_counter += 1
        time.sleep(0.002)
        return nblk * P.RX_BLOCK_BYTES

    def bulk_write(self, ep, data, timeout_ms):
        assert ep == P.EP_TX_OUT
        n = memoryview(data).nbytes
        with self.lock:
            self.tx_writes.append(np.frombuffer(memoryview(data).tobytes(), np.uint8))
        return n

    def close(self):
        pass


def test_info_status_and_stall_reason():
    fw = FakeFirmware()
    b = Board(_dev=fw)
    assert b.serial == "FAKE0001"
    assert b.sample_rate == 10e6
    assert b.set_rate(5e6) == 5e6
    with pytest.raises(ValueError):
        b.set_rate(30e6)
    fw.rate_div = 24
    with pytest.raises(DeviceError) as ei:  # the board stalls an unknown request; Board reports why
        b._in(0x55, 4)
    assert ei.value.code == P.ERR_REQUEST


def test_rx_chunks_and_gap_split():
    fw = FakeFirmware(drop_after_blocks=5)
    b = Board(_dev=fw)
    b.rx_start()
    chunks = []
    t_end = time.monotonic() + 3
    while sum(c.samples.size for c in chunks) < 16 * P.RX_BLOCK_SAMPLES and time.monotonic() < t_end:
        c = b.read(0.5)
        if c is not None:
            chunks.append(c)
    b.rx_stop()
    got = np.concatenate([c.samples for c in chunks])
    sent = np.concatenate(fw.sent_blocks)[: got.size]
    assert np.array_equal(got, sent)                 # LUT undone, tags stripped
    gap_chunks = [c for c in chunks if c.gap_before]
    assert len(gap_chunks) == 1                       # exactly one gap, where 3 blocks were lost
    g = gap_chunks[0]
    assert g.first_index == (5 + 3) * P.RX_BLOCK_SAMPLES
    assert chunks[0].first_index == 0 and not chunks[0].gap_before


def test_tx_streams_whole_blocks_and_flushes_padded():
    fw = FakeFirmware()
    b = Board(_dev=fw)
    b.tx_start()
    data = (np.arange(3 * P.TX_BLOCK_BYTES + 1000) % 251).astype(np.uint8)
    b.write(data[:5000])
    b.write(data[5000:])
    time.sleep(0.2)
    with fw.lock:
        assert all(w.size % P.TX_BLOCK_BYTES == 0 for w in fw.tx_writes)
        assert sum(w.size for w in fw.tx_writes) == 3 * P.TX_BLOCK_BYTES   # partial block held back
    b.set_tx_idle(77)
    b.tx_stop(drain=False)
    b2 = Board(_dev=fw)
    fw.tx_writes.clear()
    b2.set_tx_idle(77)
    b2.tx_start()
    b2.write(data[:1000])
    b2._stop_tx_thread(flush=True)  # what tx_stop(drain=True) does on the host side
    out = np.concatenate(fw.tx_writes)
    assert out.size == P.TX_BLOCK_BYTES
    assert np.array_equal(out[:1000], data[:1000]) and np.all(out[1000:] == 77)


def test_write_requires_tx_start():
    b = Board(_dev=FakeFirmware())
    with pytest.raises(DeviceError):
        b.write(np.zeros(10, np.uint8))
