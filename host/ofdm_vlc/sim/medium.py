"""Simulated ofdm_vlc boards joined by a simulated light channel.

`SimMedium` owns one simulation thread that advances time in steps of 32768 samples (3.3 ms at 10 MSPS).
Every `SimBoard` implements the `device.Board` API and behaves like the firmware:

- sample rate = 240 MHz / N, N = 12..48, changed only while TX and RX are off;
- TX sources: USB stream (prefill of 4 x 16 KB blocks before playing, whole idle blocks on underrun, counted),
  ramp, const, tone, square; a 10 ms DAC wake-up after TX start; DAC asleep (code-0 current) when TX is off;
- RX: 8192-sample blocks with the block-sequence tag and the DCMI bit order (`protocol.encode_rx_block`),
  decoded on the host side with `protocol.decode_rx_blocks`, exactly like USB; a 16-block ring plus 2 s of
  host-side buffering (like device.Board); blocks are dropped (and the next one flagged) when the host falls behind;
- status counters, PD_DC from the received light, CC voltages that advertise 1.5 A.

Channel models (`channel=`):
  "physical"  the rev-A analog model in sim/channel.py (TxFrontEnd, OpticalPath, RxFrontEnd); default when it imports;
  "fallback"  a cheap internal model: linear LED current, 3-tap low-pass, 1/d^2 optical gain, 7.5 kHz AC coupling,
              374 kOhm, design-note noise (8.25 nA circuit + ambient shot + 1.26 mV ADC), 10-bit inverting ADC;
  "ideal"     bit-exact digital loopback for tests: ADC code = 4 x DAC code of the nearest transmitting board.
Light from every transmitting board reaches every other board (1/d^2), and a board sees its own light at
`self_coupling_db` (default -40 dB relative to a 1 m link). Each board has its own crystal error (`ppm`), so the
light is resampled from the transmitter's clock to the receiver's clock.

`realtime=True` paces simulated time to wall time x `speed` (and slows down, counting `overloads`, when the CPU
cannot keep up). `realtime=False` runs as fast as possible in lock-step with the host: TX waits for host samples
instead of underrunning and RX waits for the host to read instead of dropping (each wait times out).
"""
from __future__ import annotations

import collections
import hashlib
import math
import threading
import time
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, Tuple

import numpy as np

from .. import protocol as P

TIMER_CLK_HZ = 240_000_000
DIV_MIN, DIV_MAX, DIV_DEFAULT = 12, 48, 24
STEP_SAMPLES = 32768
PREFILL_BLOCKS = 4
WAKE_S = 0.010
RX_HOST_QUEUE_S = 2.0                        # host-side RX buffering, as device.Board(rx_queue_s=2.0)
TX_BLOCK = P.TX_BLOCK_BYTES
RX_BLOCK = P.RX_BLOCK_SAMPLES

# Optical DC gain: 156 nA photocurrent at 1.7 m for 29.3 mA per LED (4 LEDs), falling as 1/d^2.
PH_PER_LED_A_AT_1M7 = 156e-9 / 29.3e-3
TIA_REF_MV = 1980.0
TIA_RF_KOHM = 4.7


def optical_dc_gain(distance_m: float) -> float:
    """Photocurrent [A] per A of per-LED current, all four LEDs, at `distance_m`."""
    return PH_PER_LED_A_AT_1M7 * (1.7 / max(distance_m, 0.05)) ** 2


try:                                   # same exception type as the USB Board when device.py imports
    from ..device import DeviceError as _DeviceErrorBase
except Exception:                      # pragma: no cover
    class _DeviceErrorBase(RuntimeError):   # type: ignore
        def __init__(self, message: str, code: Optional[int] = None):
            super().__init__(message)
            self.code = code


class SimDeviceError(_DeviceErrorBase):
    """A vendor request the firmware would STALL; `code` is the protocol.ERR_* value."""

    def __init__(self, error: int, message: str):
        super().__init__(message, error)
        self.error = error


@dataclass
class RxChunk:
    samples: np.ndarray
    gap_before: bool
    first_index: int
    t_host: float


def _channel_module():
    try:
        from . import channel as ch  # the PHY worker's physics model
        for name in ("TxFrontEnd", "OpticalPath", "RxFrontEnd"):
            if not hasattr(ch, name):
                return None
        return ch
    except Exception:
        return None


# ---------------------------------------------------------------- small streaming DSP helpers
class _StreamResampler:
    """Kaiser-windowed-sinc fractional resampler (12 taps, 512 phases) for the clock offset between two boards.

    Streaming and stateful: process() takes input samples at the transmitter's clock and returns however many
    output samples at the receiver's clock fall inside the data seen so far.
    """

    PHASES = 512

    def __init__(self, ratio: float, half_taps: int = 6, beta: float = 7.0):
        self.step = 1.0 / ratio            # input samples per output sample
        self.h = half_taps
        self.buf = np.zeros(2 * half_taps, dtype=np.float64)
        self.t = float(half_taps - 1)      # next output time, in buffer sample units
        self.j = np.arange(-half_taps + 1, half_taps + 1)
        frac = np.arange(self.PHASES + 1) / self.PHASES
        d = frac[:, None] - self.j[None, :]
        w = np.sinc(d) * np.i0(beta * np.sqrt(np.clip(1.0 - (d / half_taps) ** 2, 0.0, 1.0))) / np.i0(beta)
        self.table = w / w.sum(axis=1, keepdims=True)

    def process(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate([self.buf, np.asarray(x, dtype=np.float64)])
        last = len(buf) - self.h - 1                    # floor(t) may go up to this
        n_out = int(math.floor((last - self.t) / self.step)) + 1 if self.t <= last else 0
        if n_out > 0:
            ts = self.t + self.step * np.arange(n_out)
            base = np.floor(ts).astype(np.int64)
            phase = np.rint((ts - base) * self.PHASES).astype(np.int64)
            y = np.einsum("ij,ij->i", buf[base[:, None] + self.j[None, :]], self.table[phase])
            t_next = ts[-1] + self.step
        else:
            y = np.zeros(0)
            t_next = self.t
        drop = max(0, len(buf) - 2 * self.h)
        self.buf = buf[drop:]
        self.t = t_next - drop
        return y


class _OnePoleHP:
    """First-order high-pass (the RX chain's AC coupling), streaming."""

    def __init__(self, fc: float, fs: float):
        a = 1.0 / (1.0 + 2.0 * math.pi * fc / fs)
        self.b = np.array([a, -a])
        self.den = np.array([1.0, -a])
        self.z = None

    def process(self, x: np.ndarray) -> np.ndarray:
        from scipy.signal import lfilter, lfilter_zi
        x = np.asarray(x, dtype=np.float64)
        if not len(x):
            return x
        if self.z is None:
            self.z = lfilter_zi(self.b, self.den) * x[0]      # start settled: no power-on step
        y, self.z = lfilter(self.b, self.den, x, zi=self.z)
        return y


class _Fir3:
    """Symmetric 3-tap low-pass [a, 1-2a, a] with state (about -3 dB at fs/2 for a = 0.08)."""

    def __init__(self, a: float = 0.08):
        self.h = np.array([a, 1 - 2 * a, a])
        self.prev = None

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if self.prev is None:
            self.prev = np.full(2, x[0] if len(x) else 0.0)
        ext = np.concatenate([self.prev, x])
        y = np.convolve(ext, self.h, mode="valid")
        self.prev = ext[-2:]
        return y


class _FallbackTx:
    def __init__(self, fs: float):
        self.lp = _Fir3()

    def process(self, codes: np.ndarray) -> np.ndarray:
        return self.lp.process(P.led_current_ma(codes) * 1e-3)


class _FallbackPath:
    def __init__(self, distance_m: float):
        self.g = optical_dc_gain(distance_m)

    def process(self, i_led: np.ndarray) -> np.ndarray:
        return np.asarray(i_led) * self.g


class _FallbackRx:
    def __init__(self, fs: float, ambient_ua: float, seed: Optional[int]):
        self.fs = fs
        self.ambient = ambient_ua * 1e-6
        self.hp = _OnePoleHP(7.5e3, fs)
        self.lp = _Fir3(0.05)
        self.rng = np.random.default_rng(seed)
        self.pd_dc_mv = TIA_REF_MV

    def process(self, i_ph: np.ndarray) -> np.ndarray:
        i_ph = np.asarray(i_ph, dtype=np.float64)
        i_dc = float(np.mean(i_ph)) if len(i_ph) else 0.0
        q, band = 1.602e-19, 4.46e6
        noise_in = math.sqrt((8.25e-9) ** 2 + 2 * q * (self.ambient + max(i_dc, 0.0)) * band)
        sigma = noise_in * P.RX_TRANSIMPEDANCE_OHM * math.sqrt((self.fs / 2) / band)
        v = self.lp.process(self.hp.process(i_ph) * P.RX_TRANSIMPEDANCE_OHM)
        v = v + self.rng.normal(0.0, sigma, len(v)) + self.rng.normal(0.0, 1.26e-3, len(v))
        self.pd_dc_mv = TIA_REF_MV - (i_dc + self.ambient) * 1e6 * TIA_RF_KOHM
        # inverting: more light -> lower code
        codes = np.rint(P.ADC_MID_CODE - v / P.ADC_VOLTS_PER_CODE)
        return np.clip(codes, 0, 1023).astype(np.int16)


# ---------------------------------------------------------------- one directed light path
class _Path:
    def __init__(self, medium: "SimMedium", tx: "SimBoard", rx: "SimBoard"):
        self.tx, self.rx = tx, rx
        self.self_path = tx is rx
        d = medium._distance(tx, rx)
        if self.self_path:
            d = 1.0 * 10 ** (-medium.self_coupling_db / 40.0)   # -40 dB electrical -> 10 m equivalent
        self.distance = d
        mode = medium.mode
        if mode == "physical":
            self.optics = medium._ch.OpticalPath(distance_m=d)
        elif mode == "fallback":
            self.optics = _FallbackPath(d)
        else:
            self.optics = None
        fs_t, fs_r = tx._fs_actual(), rx._fs_actual()
        ratio = fs_r / fs_t
        self.resampler = None if (mode == "ideal" or abs(ratio - 1.0) < 1e-12) else _StreamResampler(ratio)
        self.fifo = np.zeros(0)
        self.primed = False

    def set_distance(self, d: float) -> None:
        self.distance = d
        if self.optics is None:
            return
        if hasattr(self.optics, "set_distance"):
            self.optics.set_distance(d)
        else:
            self.optics.g = optical_dc_gain(d)

    def push(self, i_led: np.ndarray) -> None:
        y = i_led if self.optics is None else self.optics.process(i_led)
        if self.resampler is not None:
            y = self.resampler.process(y)
        y = np.asarray(y, dtype=np.float64)
        if not self.primed and len(y):
            # a little start-up delay so clock-offset jitter never empties the FIFO
            self.fifo = np.full(64 * getattr(self.rx, "_up", 1) if self.resampler is not None else 0, y[0])
            self.primed = True
        self.fifo = np.concatenate([self.fifo, y])

    def pull(self, n: int) -> np.ndarray:
        if len(self.fifo) >= n:
            out, self.fifo = self.fifo[:n], self.fifo[n:]
        else:
            pad = self.fifo[-1] if len(self.fifo) else 0.0
            out = np.concatenate([self.fifo, np.full(n - len(self.fifo), pad)])
            self.fifo = np.zeros(0)
        if len(self.fifo) > 8 * STEP_SAMPLES:         # never grows in practice; bound it anyway
            self.fifo = self.fifo[-STEP_SAMPLES:]
        return out


# ---------------------------------------------------------------- the medium
class SimMedium:
    def __init__(self, fs: float = 10e6, realtime: bool = True, speed: float = 1.0, fidelity: str = "fast",
                 channel: str = "auto", seed: Optional[int] = None, self_coupling_db: float = -40.0):
        ch = _channel_module()
        if channel == "auto":
            channel = "physical" if ch is not None else "fallback"
        if channel == "physical" and ch is None:
            raise RuntimeError("channel='physical' needs ofdm_vlc/sim/channel.py")
        if channel not in ("physical", "fallback", "ideal"):
            raise ValueError(f"unknown channel model {channel!r}")
        self.mode = channel
        self._ch = ch
        self.fs_default = fs
        self.realtime = realtime
        self.speed = max(1e-3, float(speed))
        self.fidelity = fidelity
        self.seed = seed
        self.self_coupling_db = self_coupling_db
        self.boards: List[SimBoard] = []
        self._dist: Dict[frozenset, float] = {}
        self._paths: Dict[Tuple[int, int], _Path] = {}
        self._lock = threading.RLock()
        self._dirty = True
        self.sim_time = 0.0
        self.overloads = 0
        self.effective_speed = self.speed
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="SimMedium", daemon=True)
        self._thread.start()

    # ---- topology
    def add_board(self, name: str, ppm: float = 0.0, ambient_ua: float = 4.0) -> "SimBoard":
        with self._lock:
            b = SimBoard(self, name, ppm=ppm, ambient_ua=ambient_ua, index=len(self.boards))
            self.boards.append(b)
            self._dirty = True
            return b

    def set_distance(self, a: "SimBoard", b: "SimBoard", distance_m: float) -> None:
        """Change the distance between two boards; live, without interrupting the streams."""
        with self._lock:
            self._dist[frozenset((a.index, b.index))] = float(distance_m)
            pair = {a.index, b.index}
            existing = [p for (ti, ri), p in self._paths.items() if {ti, ri} == pair and ti != ri]
            if existing:
                for p in existing:
                    p.set_distance(float(distance_m))
            else:
                self._dirty = True

    def distance(self, a: "SimBoard", b: "SimBoard") -> float:
        return self._distance(a, b)

    def _distance(self, a: "SimBoard", b: "SimBoard") -> float:
        return self._dist.get(frozenset((a.index, b.index)), 1.0)

    def close(self) -> None:
        self._closed = True
        for b in list(self.boards):
            b._wake_all()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.0)

    def __enter__(self) -> "SimMedium":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- simulation loop
    def _rebuild(self) -> None:
        self._paths = {}
        for t in self.boards:
            for r in self.boards:
                if t is r and (self.mode == "ideal" or self.self_coupling_db is None):
                    continue
                self._paths[(t.index, r.index)] = _Path(self, t, r)
        self._dirty = False

    def _run(self) -> None:
        wall0 = time.monotonic()
        sim0 = 0.0
        while not self._closed:
            with self._lock:
                boards = list(self.boards)
                if self._dirty:
                    for b in boards:
                        b._ensure_frontends()
                    self._rebuild()
                paths = dict(self._paths)
            if not boards:
                time.sleep(0.01)
                continue
            active = any(b._active() for b in boards)
            fs_max = max(b._fs_actual() for b in boards)
            step_s = STEP_SAMPLES / fs_max
            if not active and not self.realtime:
                time.sleep(0.005)
            self._step(boards, paths, step_s)
            self.sim_time += step_s
            if self.realtime or not active:
                target = wall0 + (self.sim_time - sim0) / self.speed
                delay = target - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                elif delay < -0.25:                # CPU cannot keep up: slow down instead of bursting
                    self.overloads += 1
                    wall0, sim0 = time.monotonic(), self.sim_time
                elapsed = time.monotonic() - wall0
                if elapsed > 1.0:
                    self.effective_speed = (self.sim_time - sim0) / elapsed
            else:
                wall0, sim0 = time.monotonic(), self.sim_time

    def _step(self, boards: List["SimBoard"], paths: Dict[Tuple[int, int], _Path], step_s: float) -> None:
        n = {}
        out = {}
        for b in boards:
            n[b.index] = b._samples_this_step(step_s)
            codes = b._tx_generate(n[b.index])
            out[b.index] = (codes, b._txfe_process(codes))
        for (ti, ri), p in paths.items():
            p.push(out[ti][1])
        for r in boards:
            nr = n[r.index] * r._up                 # analog-domain samples (4 x for high fidelity)
            incoming = [(p, boards[ti]) for (ti, ri), p in paths.items() if ri == r.index]
            if self.mode == "ideal":
                pulled = [(self._distance(t, r), p.pull(nr)) for p, t in incoming if t._tx_lit()]
                if pulled:
                    sig = min(pulled, key=lambda e: e[0])[1]
                    adc = np.clip(np.rint(sig) * 4, 0, 1023).astype(np.int16)
                else:
                    adc = np.full(nr, P.ADC_MID_CODE, dtype=np.int16)
                for p, t in incoming:
                    if not t._tx_lit():
                        p.pull(nr)
                r._pd_dc_from_photocurrent(0.0)
                r._rx_ingest(adc)
                continue
            i_ph = np.zeros(nr)
            for p, t in incoming:
                i_ph += p.pull(nr)
            r._pd_dc_from_photocurrent(float(np.mean(i_ph)) if nr else 0.0)
            if r._rx_running():
                r._rx_ingest(r._rxfe_process(i_ph)[:n[r.index]])


# ---------------------------------------------------------------- a simulated board (Board API)
class SimBoard:
    max_tx_queue_s = 0.1

    def __init__(self, medium: SimMedium, name: str, ppm: float, ambient_ua: float, index: int):
        self.medium = medium
        self.name = name
        self.index = index
        self.ppm = float(ppm)
        self.ambient_ua = float(ambient_ua)
        self.serial = f"SIM-{name}"
        digest = hashlib.sha256(name.encode()).digest()
        uid = tuple(int.from_bytes(digest[4 * i:4 * i + 4], "little") for i in range(3))
        self.info = P.DeviceInfo(
            magic=P.INFO_MAGIC, proto_version=P.PROTO_VERSION, fw_version=P.FW_VERSION, uid=uid, dev_id=0x450,
            rev_id=0x2003, sysclk_hz=480_000_000, timer_clk_hz=TIMER_CLK_HZ, ulpi_clk_hz=60_000_000, usb_speed=2,
            div_min=DIV_MIN, div_max=DIV_MAX,
            boot_flags=P.BOOT_HSE_OK | P.BOOT_ULPI_CLK_OK | P.BOOT_USB_CORE_OK | P.BOOT_CPU_480,
            tx_block_bytes=P.TX_BLOCK_BYTES, rx_block_bytes=P.RX_BLOCK_BYTES, tx_blocks=P.TX_BLOCKS,
            rx_blocks=P.RX_BLOCKS, build="simulator")
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._div = int(min(DIV_MAX, max(DIV_MIN, round(TIMER_CLK_HZ / medium.fs_default))))
        self._acc = 0.0
        self._t0 = medium.sim_time
        # TX state
        self._tx_on = False
        self._tx_source = P.TX_SRC_USB
        self._tx_param = 0
        self._tx_force = False
        self._idle_code = 128                      # firmware default: the DCO bias
        self._dac_phase = 0
        self._wake_left = 0.0
        self._armed = False            # USB source waiting for prefill
        self._playing = False
        self._pat_n = 0
        self._txq = bytearray()
        self._txq_last_write = 0.0
        self._cur = np.zeros(0, dtype=np.uint8)   # block being played
        self._cur_is_data = False
        # RX state
        self._rx_on = False
        self._rx_rising = False
        self._rx_acc = np.zeros(0, dtype=np.int16)
        self._rx_seq_abs = 0
        self._rx_disc = False
        self._rxq: Deque[Tuple[int, np.ndarray]] = collections.deque()
        self._rx_expected = 0
        self._rx_waits_timed_out = False
        self.rx_queue_s = RX_HOST_QUEUE_S
        # counters
        self._cnt = dict(tx_blocks_in=0, tx_blocks_played=0, tx_underruns=0, rx_blocks_captured=0,
                         rx_blocks_sent=0, rx_blocks_dropped=0, rx_dcmi_overruns=0, dma_errors=0)
        self._last_error = P.OK
        self._pd_dc_mv = TIA_REF_MV - self.ambient_ua * TIA_RF_KOHM
        self._txq_bytes_in = 0
        self._closed = False
        self._txfe = None
        self._rxfe = None
        self._up = 1
        self._fe_div = None

    # ---- Board API: identity and status
    @property
    def sample_rate(self) -> float:
        return TIMER_CLK_HZ / self._div

    def status(self) -> P.DeviceStatus:
        with self._lock:
            flags = P.ST_HIGH_SPEED
            if self._tx_on:
                flags |= P.ST_TX_ON
            if self._playing:
                flags |= P.ST_TX_DMA
            if self._wake_left > 0:
                flags |= P.ST_TX_WAKING
            if self._rx_on:
                flags |= P.ST_RX_ON
            if self._rx_rising:
                flags |= P.ST_ADC_RISING
            c = self._cnt
            return P.DeviceStatus(
                uptime_ms=int((self.medium.sim_time - self._t0) * 1000), rate_hz=int(round(self.sample_rate)),
                flags=flags, rate_div=self._div, dac_phase=self._effective_dac_phase(), tx_source=self._tx_source,
                tx_idle_code=self._idle_code, power_class=P.PWR_1A5, last_error=self._last_error,
                tx_blocks_in=c["tx_blocks_in"], tx_blocks_played=c["tx_blocks_played"],
                tx_underruns=c["tx_underruns"], rx_blocks_captured=c["rx_blocks_captured"],
                rx_blocks_sent=c["rx_blocks_sent"], rx_blocks_dropped=c["rx_blocks_dropped"],
                rx_dcmi_overruns=c["rx_dcmi_overruns"], dma_errors=c["dma_errors"],
                pd_dc_mv=int(max(0, min(3300, round(self._pd_dc_mv)))), cc1_mv=900, cc2_mv=0)

    def _effective_dac_phase(self) -> int:
        if self._dac_phase:
            return self._dac_phase
        return int(min(self._div - 2, max(2, 12 - self._div // 2)))

    def _fail(self, error: int, message: str) -> None:
        self._last_error = error
        raise SimDeviceError(error, message)

    # ---- Board API: control requests
    def set_rate(self, hz: float) -> float:
        with self._lock:
            if self._tx_on or self._rx_on:
                self._fail(P.ERR_BUSY, "set_rate: stop TX and RX first")
            khz = int(round(hz / 1e3))
            if not (P.RATE_MIN_KHZ <= khz <= P.RATE_MAX_KHZ):
                self._fail(P.ERR_RANGE, f"set_rate: {hz / 1e6:.3f} MSPS outside 5..20 MSPS")
            self._div = int(min(DIV_MAX, max(DIV_MIN, round(TIMER_CLK_HZ / (khz * 1e3)))))
            self._last_error = P.OK
        with self.medium._lock:
            self.medium._dirty = True
        return self.sample_rate

    def tx_start(self, source: int = P.TX_SRC_USB, param: int = 0, force: bool = False) -> None:
        with self._lock:
            if self._tx_on:
                self._fail(P.ERR_BUSY, "tx_start: TX already on")
            if source not in P.TX_SRC_NAMES:
                self._fail(P.ERR_RANGE, f"tx_start: unknown source {source}")
            self._tx_on = True
            self._tx_source = source
            self._tx_param = int(param) & 0xFF
            self._tx_force = force
            self._wake_left = WAKE_S
            self._armed = source == P.TX_SRC_USB
            self._playing = False
            self._pat_n = 0
            self._cur = np.zeros(0, dtype=np.uint8)
            self._last_error = P.OK

    def tx_stop(self) -> None:
        with self._lock:
            self._tx_on = False
            self._playing = False
            self._armed = False
            self._wake_left = 0.0
            self._txq = bytearray()
            self._cur = np.zeros(0, dtype=np.uint8)
            self._cv.notify_all()

    def rx_start(self, rising_edge: bool = False) -> None:
        with self._lock:
            if self._rx_on:
                self._fail(P.ERR_BUSY, "rx_start: RX already on")
            self._rx_on = True
            self._rx_rising = bool(rising_edge)
            self._rx_acc = np.zeros(0, dtype=np.int16)
            self._rx_seq_abs = 0
            self._rx_disc = False
            self._rxq.clear()
            self._rx_expected = 0
            self._last_error = P.OK

    def rx_stop(self) -> None:
        with self._lock:
            self._rx_on = False
            self._rx_acc = np.zeros(0, dtype=np.int16)
            self._cv.notify_all()

    def set_ambient(self, ambient_ua: float) -> None:
        """Simulated ambient light (photocurrent in uA): sets the DC level at PD_DC and the shot noise."""
        with self._lock:
            self.ambient_ua = max(0.0, float(ambient_ua))
            fe = self._rxfe
            if fe is not None:
                if hasattr(fe, "ambient_a"):
                    fe.ambient_a = self.ambient_ua * 1e-6
                if hasattr(fe, "ambient"):
                    fe.ambient = self.ambient_ua * 1e-6

    def set_tx_idle(self, code: int) -> None:
        with self._lock:
            if not 0 <= int(code) <= 255:
                self._fail(P.ERR_RANGE, "set_tx_idle: code must be 0..255")
            self._idle_code = int(code)

    def set_dac_phase(self, ticks: int) -> None:
        with self._lock:
            ticks = int(ticks)
            if ticks and not (2 <= ticks <= self._div - 2):
                self._fail(P.ERR_RANGE, f"set_dac_phase: 0 (auto) or 2..{self._div - 2}")
            self._dac_phase = ticks

    def clear_counters(self) -> None:
        with self._lock:
            for k in self._cnt:
                self._cnt[k] = 0
            self._last_error = P.OK

    # ---- Board API: streaming
    def write(self, codes: np.ndarray) -> None:
        data = np.asarray(codes, dtype=np.uint8).tobytes()
        with self._cv:
            limit = int(self.max_tx_queue_s * self.sample_rate)
            deadline = time.monotonic() + 5.0
            while len(self._txq) > limit and not self._closed and self._tx_on:
                if not self._cv.wait(timeout=0.05) and time.monotonic() > deadline:
                    break
            if not self._tx_on or self._closed:
                return                     # firmware ignores OUT data while TX is off
            self._txq += data
            self._txq_bytes_in += len(data)
            self._cnt["tx_blocks_in"] = self._txq_bytes_in // TX_BLOCK
            self._txq_last_write = time.monotonic()
            self._cv.notify_all()

    def tx_queued_s(self) -> float:
        with self._lock:
            return len(self._txq) / self.sample_rate

    def rx_queued_s(self) -> float:
        """Received samples waiting to be read (board ring + host buffer)."""
        with self._lock:
            return len(self._rxq) * RX_BLOCK / self.sample_rate

    def read(self, timeout: float = 1.0) -> Optional[RxChunk]:
        deadline = time.monotonic() + timeout
        with self._cv:
            while not self._rxq and not self._closed:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cv.wait(timeout=min(left, 0.05))
            if not self._rxq:
                return None
            blocks = [self._rxq.popleft()]
            while self._rxq and len(blocks) < 4:
                nxt_abs, nxt_raw = self._rxq[0]
                if nxt_abs != blocks[-1][0] + 1 or (int(nxt_raw[0]) & P.RX_TAG_DISCONTINUITY):
                    break
                blocks.append(self._rxq.popleft())
            self._cnt["rx_blocks_sent"] += len(blocks)
            self._cv.notify_all()
            expected = self._rx_expected
        raw = np.concatenate([b[1] for b in blocks])
        codes, gaps, nxt = P.decode_rx_blocks(raw, expected)
        with self._lock:
            self._rx_expected = nxt
        return RxChunk(samples=codes, gap_before=bool(gaps[0]), first_index=blocks[0][0] * RX_BLOCK,
                       t_host=time.monotonic())

    def capture(self, n_samples: int, rising_edge: bool = False, timeout: float = 10.0) -> np.ndarray:
        """Same as Board.capture: start RX, collect n_samples (gaps ignored), stop RX."""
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
            raise SimDeviceError(P.ERR_RANGE, f"captured only {got} of {n_samples} samples")
        return np.concatenate(parts)[:n_samples]

    def tx_drain(self, timeout: float = 2.0) -> bool:
        """Wait until the queued TX samples have been played."""
        t_end = time.monotonic() + timeout
        while time.monotonic() < t_end:
            with self._lock:
                if not self._txq and len(self._cur) == 0:
                    return True
            time.sleep(0.005)
        return False

    def close(self) -> None:
        with self._cv:
            self._tx_on = False
            self._rx_on = False
            self._closed = True
            self._cv.notify_all()

    def __enter__(self) -> "SimBoard":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- medium-side internals
    def _wake_all(self) -> None:
        with self._cv:
            self._cv.notify_all()

    def _fs_actual(self) -> float:
        if self.medium.mode == "ideal":
            return self.sample_rate                 # bit-exact loopback: no clock offset
        return self.sample_rate * (1.0 + self.ppm * 1e-6)

    def _active(self) -> bool:
        return self._tx_on or self._rx_on

    def _tx_lit(self) -> bool:
        return self._tx_on

    def _rx_running(self) -> bool:
        return self._rx_on

    def _samples_this_step(self, step_s: float) -> int:
        self._acc += self._fs_actual() * step_s
        n = int(self._acc)
        self._acc -= n
        return n

    def _ensure_frontends(self) -> None:
        if self._fe_div == self._div:
            return
        fs = self.sample_rate
        m = self.medium
        seed = None if m.seed is None else m.seed * 1000 + self.index
        if m.mode == "physical":
            self._txfe = m._ch.TxFrontEnd(fs, fidelity=m.fidelity)
            self._rxfe = m._ch.RxFrontEnd(fs, ambient_ua=self.ambient_ua, seed=seed, fidelity=m.fidelity)
            self._up = int(getattr(self._txfe, "up", 1))     # "high" fidelity runs the analog parts at 4 x fs
        elif m.mode == "fallback":
            self._txfe = _FallbackTx(fs)
            self._rxfe = _FallbackRx(fs, self.ambient_ua, seed)
        else:
            self._txfe = None
            self._rxfe = None
        if m.mode != "physical":
            self._up = 1
        self._fe_div = self._div

    def _txfe_process(self, codes: np.ndarray) -> np.ndarray:
        if self._txfe is None:
            return codes.astype(np.float64)
        return np.asarray(self._txfe.process(codes), dtype=np.float64)

    def _rxfe_process(self, i_ph: np.ndarray) -> np.ndarray:
        return np.asarray(self._rxfe.process(i_ph), dtype=np.int16)

    def _pd_dc_from_photocurrent(self, i_dc: float) -> None:
        mv = TIA_REF_MV - (max(i_dc, 0.0) * 1e6 + self.ambient_ua) * TIA_RF_KOHM
        self._pd_dc_mv += 0.2 * (mv - self._pd_dc_mv)

    def _pattern(self, n: int) -> np.ndarray:
        k = self._pat_n + np.arange(n)
        self._pat_n += n
        src = self._tx_source
        if src == P.TX_SRC_RAMP:
            return (k & 0xFF).astype(np.uint8)
        if src == P.TX_SRC_CONST:
            return np.full(n, self._tx_param, dtype=np.uint8)
        if src == P.TX_SRC_TONE:
            p = max(4, min(128, self._tx_param or 16))
            p = 1 << (p.bit_length() - 1)             # firmware rounds down to a power of two
            return np.rint(128 + 100 * np.sin(2 * np.pi * (k % p) / p)).astype(np.uint8)
        if src == P.TX_SRC_SQUARE:
            return np.where(k & 1, 0xFF, 0x00).astype(np.uint8)
        return np.full(n, self._idle_code, dtype=np.uint8)

    def _next_usb_block(self) -> Tuple[np.ndarray, bool]:
        """Next 16 KB block for the DAC: host data, or an idle block (underrun). Called with the lock held."""
        lockstep = not self.medium.realtime
        if len(self._txq) < TX_BLOCK and lockstep:
            deadline = time.monotonic() + 0.05
            while len(self._txq) < TX_BLOCK and self._tx_on and not self._closed:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cv.wait(timeout=left)
        if len(self._txq) >= TX_BLOCK:
            blk = np.frombuffer(bytes(self._txq[:TX_BLOCK]), dtype=np.uint8)
            del self._txq[:TX_BLOCK]
            self._cv.notify_all()
            return blk, True
        if self._txq and time.monotonic() - self._txq_last_write > (0.002 if not lockstep else 0.02):
            part = np.frombuffer(bytes(self._txq), dtype=np.uint8)   # host flushed a short transfer: pad
            self._txq = bytearray()
            self._cv.notify_all()
            return np.concatenate([part, np.full(TX_BLOCK - len(part), self._idle_code, np.uint8)]), True
        return np.full(TX_BLOCK, self._idle_code, dtype=np.uint8), False

    def _tx_generate(self, n: int) -> np.ndarray:
        with self._cv:
            if not self._tx_on:
                return np.zeros(n, dtype=np.uint8)            # DAC asleep: IOUTA = 0, keep-alive current
            out = np.empty(n, dtype=np.uint8)
            pos = 0
            fs = self.sample_rate
            while pos < n:
                if self._wake_left > 0:
                    k = min(n - pos, max(1, int(math.ceil(self._wake_left * fs))))
                    out[pos:pos + k] = self._idle_code
                    self._wake_left -= k / fs
                    pos += k
                    if self._wake_left <= 0:
                        self._wake_left = 0.0
                        if self._tx_source != P.TX_SRC_USB:
                            self._playing = True
                    continue
                if self._tx_source != P.TX_SRC_USB:
                    out[pos:] = self._pattern(n - pos)
                    pos = n
                    continue
                if self._armed:
                    flushed = self._txq and time.monotonic() - self._txq_last_write > 0.005
                    if len(self._txq) >= PREFILL_BLOCKS * TX_BLOCK or flushed or (
                            not self.medium.realtime and len(self._txq) >= TX_BLOCK):
                        self._armed = False
                        self._playing = True
                    else:
                        out[pos:] = self._idle_code
                        pos = n
                        continue
                if len(self._cur) == 0:
                    blk, is_data = self._next_usb_block()
                    self._cur, self._cur_is_data = blk, is_data
                    if not is_data:
                        self._cnt["tx_underruns"] += 1
                k = min(n - pos, len(self._cur))
                out[pos:pos + k] = self._cur[:k]
                self._cur = self._cur[k:]
                pos += k
                if len(self._cur) == 0 and self._cur_is_data:
                    self._cnt["tx_blocks_played"] += 1
            return out

    def _rx_queue_blocks(self) -> int:
        return P.RX_BLOCKS + int(self.rx_queue_s * self.sample_rate / RX_BLOCK)

    def _rx_ingest(self, adc: np.ndarray) -> None:
        if not self._rx_on:
            return
        qmax = self._rx_queue_blocks()
        acc = np.concatenate([self._rx_acc, adc.astype(np.int16)])
        nblk = len(acc) // RX_BLOCK
        self._rx_acc = acc[nblk * RX_BLOCK:]
        for b in range(nblk):
            blk = acc[b * RX_BLOCK:(b + 1) * RX_BLOCK]
            with self._cv:
                if not self._rx_on:
                    return
                if len(self._rxq) >= qmax and not self.medium.realtime and not self._rx_waits_timed_out:
                    deadline = time.monotonic() + 1.0
                    while len(self._rxq) >= qmax and self._rx_on and not self._closed:
                        left = deadline - time.monotonic()
                        if left <= 0:
                            self._rx_waits_timed_out = True     # nobody reading: drop from now on
                            break
                        self._cv.wait(timeout=left)
                if len(self._rxq) < qmax // 2:
                    self._rx_waits_timed_out = False
                seq = self._rx_seq_abs
                self._rx_seq_abs += 1
                if len(self._rxq) >= qmax:
                    self._cnt["rx_blocks_dropped"] += 1
                    self._rx_disc = True
                    continue
                raw = P.encode_rx_block(blk, seq % P.RX_SEQ_MODULO, discontinuity=self._rx_disc)
                self._rx_disc = False
                self._rxq.append((seq, raw))
                self._cnt["rx_blocks_captured"] += 1
                self._cv.notify_all()
