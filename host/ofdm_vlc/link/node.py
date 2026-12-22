"""Node: one board + one PHY + the link layer.

Threads:
  TX  keeps ~30 ms of samples queued on the board: frames built from the app queues (strict priority, records
      packed and fragmented to fit), BER-test / FEC-lab frames, or idle samples at the DCO bias when there is
      nothing to send, so the LED never jumps and the receiver's AC coupling never sees a step.
  RX  board.read() -> Demodulator.feed() -> statistics -> records -> reassembly -> subscribers.
  housekeeping  device status (0.5 s), BEACON (1 s), LINK_REPORT to the far end (1 s, only while this node also
      receives), LOADING re-announcements, fragment expiry.

Own frames: a board also sees its own light (self-coupling, reflections). Every data frame starts with a MAC
header carrying this node's random 32-bit id, and every frame sets header flag bit FLAG_SRC to this node's source
bit (negotiated through beacons so the two ends differ); frames from ourselves are dropped and counted (rx_own).

Works one-way: nothing waits for the far end. With both directions on, the far end's LINK_REPORT shows how well
our light arrives there, NACKs let the file app repair gaps, and optional automatic bit loading adopts the
loading the far end recommends.
"""
from __future__ import annotations

import collections
import itertools
import math
import random
import struct
import threading
import time
import traceback
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Callable, Deque, Dict, List, Optional, Tuple

import numpy as np

from .. import protocol as P
from . import records as R
from .phyapi import fec_rate, load_phy, scheme_name
from .rateadapt import RateController, ladder_for

Scheme = Tuple[int, int]
SEQ_MOD = 4096
TX_TARGET_S = 0.030
IDLE_CHUNK_S = 0.002
STATUS_PERIOD_S = 0.5
BEACON_PERIOD_S = 1.0
REPORT_PERIOD_S = 1.0
SNR_AVG_TAU_S = 0.5
LOADING_PERIOD_S = 2.0
RAW_RING = 1 << 18
# per-thread CPU time (missing in Pythons built against old macOS SDKs, e.g. this Anaconda): NaN disables the metric
_thread_time = getattr(time, "thread_time", lambda: float("nan"))
LOADING_MODES = ("off", "auto", "own", "file")
LOADING_GUARD_S = 0.1
OWN_LOADING_PERIOD_S = 2.0
MAC_VERSION = 0xA1
MAC_HDR = struct.Struct("<BI")        # version, source node id
FLAG_SRC = 0x8                        # header flag bit: the sending node's source bit (bit 0 is FLAG_BERTEST)


@dataclass
class SchemeStats:
    """Rolling receive statistics for one (modulation, FEC) pair."""
    scheme: Scheme
    name: str
    frames_ok: int = 0
    frames_crc_fail: int = 0
    frames_missed: int = 0          # BER-test frames never seen (sequence gaps)
    bits_pre: int = 0
    errors_pre: int = 0
    bits_post: int = 0
    errors_post: int = 0
    payload_bytes_ok: int = 0
    bt_frames: int = 0              # BER-test frames received (header decoded)
    airtime_s: float = 0.0          # airtime of the frames received (ok or not)
    snr_db: float = float("nan")
    evm_db: float = float("nan")
    last_t: float = 0.0
    window: Deque[Tuple[float, int]] = field(default_factory=lambda: collections.deque(maxlen=4096))

    @property
    def frames(self) -> int:
        return self.frames_ok + self.frames_crc_fail + self.frames_missed

    @property
    def fer(self) -> float:
        return (self.frames_crc_fail + self.frames_missed) / self.frames if self.frames else float("nan")

    @property
    def ber_pre(self) -> float:
        return self.errors_pre / self.bits_pre if self.bits_pre else float("nan")

    @property
    def ber_post(self) -> float:
        return self.errors_post / self.bits_post if self.bits_post else float("nan")

    def throughput_bps(self, now: float, span: float = 2.0) -> float:
        n = sum(b for t, b in self.window if now - t <= span)
        return 8.0 * n / span

    @property
    def goodput_full_bps(self) -> float:
        """Net payload rate this scheme would give with the whole airtime (FEC-lab comparison)."""
        return 8.0 * self.payload_bytes_ok / self.airtime_s if self.airtime_s > 0 else float("nan")

    def copy(self) -> "SchemeStats":
        c = SchemeStats(**{k: getattr(self, k) for k in self.__dataclass_fields__ if k != "window"})
        c.window = collections.deque(self.window, maxlen=4096)
        return c


@dataclass
class NodeSnapshot:
    name: str
    t: float
    tx_enabled: bool
    rx_enabled: bool
    sample_rate: float
    tx_mode: Scheme
    tx_mode_name: str
    tx_level: Tuple[int, float]
    ber_test: bool
    ber_schedule: List[Scheme]
    last_tx: object                       # TxSnapshot (ideal constellation of what we send)
    last_rx: object                       # RxFrame (received constellation, SNR, ...)
    schemes: Dict[Scheme, SchemeStats]
    totals: Dict[str, float]
    tx_bps: float
    rx_bps: float
    device_status: Optional[P.DeviceStatus]
    device_info: Optional[P.DeviceInfo]
    peer: Optional[dict]                  # far end's last BEACON
    peer_report: Optional[dict]           # far end's LINK_REPORT about our light
    loading: Optional[Tuple[int, np.ndarray]]
    events: List[str]
    queued: Dict[int, int]
    snr_ema_db: Optional[np.ndarray]
    subcarriers: Optional[np.ndarray]
    frame_sums: Dict[str, float] = field(default_factory=dict)   # cumulative per-frame metric sums (MetricsRecorder)
    tx_queue_s: float = float("nan")      # samples waiting on the host for the board
    rx_queue_s: float = float("nan")      # received samples waiting on the host for the demodulator
    demod_stats: Dict[str, float] = field(default_factory=dict)
    rx_latency_ms: float = float("nan")
    tx_latency_ms: float = float("nan")
    auto_mode: str = ""                   # rate adaptation: what it is doing ("" = off)


@dataclass
class _Msg:
    port: int
    data: bytes
    msg_id: int
    offset: int = 0
    frag_index: int = 0
    fragmented: bool = False


class Node:
    def __init__(self, board, name: str = "node", phy_cfg=None, phy: Optional[SimpleNamespace] = None,
                 soft_decisions: bool = True, ldpc_iterations: Optional[int] = None):
        self.board = board
        self.name = name
        self.phy = phy if phy is not None else load_phy()
        self.cfg = phy_cfg if phy_cfg is not None else self.phy.PhyConfig()
        self.mod = self.phy.Modulator(self.cfg)
        self._soft = soft_decisions
        self._ldpc_it = ldpc_iterations          # None: the PHY's default
        self.src_id = random.getrandbits(32)
        self._src_bit = random.getrandbits(1)
        self._peer_bit: Optional[int] = None
        self.demod = self._new_demod()
        self._lock = threading.RLock()
        self._running = False
        self._tx_enabled = False
        self._rx_enabled = False
        self._threads: List[threading.Thread] = []
        self._stop_evt = threading.Event()
        presets = getattr(self.phy, "PRESETS", {}) or {}
        self._tx_mode: Scheme = tuple(presets.get("balanced", (2, self._default_fec())))  # type: ignore
        self._bias = int(getattr(self.cfg, "bias_code", 128))
        self._rms = float(getattr(self.cfg, "rms_codes", 36.0))
        self._queues: Dict[int, Deque[_Msg]] = {}
        self._qbytes: Dict[int, int] = collections.defaultdict(int)
        self._limits: Dict[int, int] = {}
        self._dropped: Dict[int, int] = collections.defaultdict(int)
        self._msg_ids = itertools.count(1)
        self._seq = 0
        self._ber_test = False
        self._schedule: List[Scheme] = []
        self._sched_id = 0
        self._bt_counter = 0
        self._bt_sent: Dict[Scheme, int] = collections.defaultdict(int)
        self._ber_len = 1024
        self._subs: Dict[int, List[Callable]] = collections.defaultdict(list)
        self._ctrl_subs: Dict[int, List[Callable]] = collections.defaultdict(list)
        self._reasm = R.Reassembler()
        self._schemes: Dict[Scheme, SchemeStats] = {}
        self._totals: Dict[str, float] = collections.defaultdict(float)
        self._tx_win: Deque[Tuple[float, int]] = collections.deque(maxlen=8192)
        self._rx_win: Deque[Tuple[float, int]] = collections.deque(maxlen=8192)
        self._last_tx = None
        self._last_rx = None
        self._snr_ema: Optional[np.ndarray] = None
        self._snr_avg = float("nan")          # recent average SNR for the report (time-based: also quick when idle)
        self._snr_avg_t = 0.0
        self._subcarriers: Optional[np.ndarray] = None
        self._bt_last_seq: Optional[int] = None
        self._peer: Optional[dict] = None
        self._peer_report: Optional[dict] = None
        self._peer_sched: List[Scheme] = []
        self._peer_sched_id = None
        self._loading: Optional[Tuple[int, np.ndarray]] = None
        self._loading_id = 0
        self._loading_peer: Dict[int, np.ndarray] = {}
        self._auto_loading = False
        self._own_loading = False
        self._loading_t = 0.0
        self._pending_loading = None
        self._last_data_tx_t = 0.0
        self._switch_at = 0
        self._tx_samples = 0
        self.loading_mode = "off"
        self.loading_source = ""
        self._rate_ctl: Optional[RateController] = None
        self._last_report_rx_t = 0.0
        self._events: Deque[str] = collections.deque(maxlen=300)
        self._status: Optional[P.DeviceStatus] = None
        self._fsum: Dict[str, float] = collections.defaultdict(float)
        self._rx_lat_ema = float("nan")
        self._tx_lat_ms = float("nan")
        self._raw = np.zeros(RAW_RING, dtype=np.int16)
        self._raw_n = 0
        self.force_power = False
        self.adc_rising = False
        self.test_source_active = False
        self.log(f"node {name} on {getattr(board, 'serial', '?')}, "
                 f"{getattr(board, 'sample_rate', 0) / 1e6:.2f} MSPS")

    # ------------------------------------------------------------ helpers
    def _default_fec(self) -> int:
        ids = sorted(self.phy.FEC_SCHEMES)
        return ids[1] if len(ids) > 1 else ids[0]

    def _new_demod(self):
        kw = {"soft_decisions": self._soft}
        if self._ldpc_it is not None:
            kw["ldpc_iterations"] = self._ldpc_it
        try:
            return self.phy.Demodulator(self.cfg, **kw)
        except TypeError:
            return self.phy.Demodulator(self.cfg)

    @property
    def ldpc_iterations(self) -> int:
        return int(self._ldpc_it if self._ldpc_it is not None else getattr(self.demod, "ldpc_iterations", 50))

    def log(self, text: str) -> None:
        self._events.append(time.strftime("%H:%M:%S ") + text)

    @property
    def tx_enabled(self) -> bool:
        return self._tx_enabled

    @property
    def rx_enabled(self) -> bool:
        return self._rx_enabled

    @property
    def tx_mode(self) -> Scheme:
        return self._tx_mode

    @property
    def fs(self) -> float:
        return float(getattr(self.board, "sample_rate", 10e6))

    # ------------------------------------------------------------ lifecycle
    def start(self, tx: bool = True, rx: bool = True, force: Optional[bool] = None) -> None:
        if force is not None:
            self.force_power = force
        if not self._running:
            self._running = True
            self._stop_evt.clear()
            hk = threading.Thread(target=self._guard(self._housekeeping), name=f"{self.name}-hk", daemon=True)
            hk.start()
            self._threads.append(hk)
        if rx:
            self.set_rx_enabled(True)
        if tx:
            self.set_tx_enabled(True)

    def stop(self) -> None:
        self.set_tx_enabled(False)
        self.set_rx_enabled(False)
        self._running = False
        self._stop_evt.set()
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(timeout=2.0)
        self._threads = []

    def close(self) -> None:
        self.stop()

    def _guard(self, fn):
        def run():
            try:
                fn()
            except Exception as e:     # keep the node alive and visible in the log
                self.log(f"{fn.__name__} crashed: {e}")
                traceback.print_exc()
        run.__name__ = fn.__name__
        return run

    def set_tx_enabled(self, on: bool) -> None:
        if on == self._tx_enabled:
            return
        if on:
            if self.test_source_active:
                self.stop_test_source()
            self.board.set_tx_idle(self._bias)
            self.board.tx_start(P.TX_SRC_USB, 0, force=self.force_power)
            self._tx_enabled = True
            t = threading.Thread(target=self._guard(self._tx_loop), name=f"{self.name}-tx", daemon=True)
            t.start()
            self._threads.append(t)
            self._send_beacon()                 # announce ourselves right away
            self.log("TX on")
        else:
            self._tx_enabled = False
            for t in [t for t in self._threads if t.name.endswith("-tx")]:
                t.join(timeout=2.0)
                self._threads.remove(t)
            try:
                self.board.tx_stop()
            except Exception as e:
                self.log(f"tx_stop: {e}")
            self.log("TX off")

    def set_rx_enabled(self, on: bool) -> None:
        if on == self._rx_enabled:
            return
        if on:
            self.demod.reset()
            self._bt_last_seq = None
            self.board.rx_start(rising_edge=self.adc_rising)
            self._rx_enabled = True
            t = threading.Thread(target=self._guard(self._rx_loop), name=f"{self.name}-rx", daemon=True)
            t.start()
            self._threads.append(t)
            self.log("RX on")
        else:
            self._rx_enabled = False
            for t in [t for t in self._threads if t.name.endswith("-rx")]:
                t.join(timeout=2.0)
                self._threads.remove(t)
            try:
                self.board.rx_stop()
            except Exception as e:
                self.log(f"rx_stop: {e}")
            self.log("RX off")

    def set_rate(self, hz: float) -> float:
        tx, rx = self._tx_enabled, self._rx_enabled
        self.set_tx_enabled(False)
        self.set_rx_enabled(False)
        actual = self.board.set_rate(hz)
        self.log(f"sample rate {actual / 1e6:.4f} MSPS")
        if rx:
            self.set_rx_enabled(True)
        if tx:
            self.set_tx_enabled(True)
        return actual

    def set_adc_edge(self, rising: bool) -> None:
        self.adc_rising = bool(rising)
        if self._rx_enabled:
            self.set_rx_enabled(False)
            self.set_rx_enabled(True)

    def set_rx_options(self, soft_decisions: Optional[bool] = None, ldpc_iterations: Optional[int] = None) -> None:
        with self._lock:
            if soft_decisions is not None:
                self._soft = bool(soft_decisions)
            if ldpc_iterations is not None:
                self._ldpc_it = int(ldpc_iterations)
            self.demod = self._new_demod()
            for tid, bits in self._loading_peer.items():
                self.demod.set_loading(tid, bits)
        self.log(f"RX decoder: {'soft' if self._soft else 'hard'} decisions, LDPC {self.ldpc_iterations} iterations")

    # ------------------------------------------------------------ bring-up helpers
    def start_test_source(self, source: int, param: int = 0) -> None:
        self.set_tx_enabled(False)
        self.board.tx_start(source, param, force=self.force_power)
        self.test_source_active = True
        self.log(f"test source {P.TX_SRC_NAMES.get(source, source)} param {param}")

    def stop_test_source(self) -> None:
        if self.test_source_active:
            self.board.tx_stop()
            self.test_source_active = False
            self.log("test source off")

    def last_samples(self, n: int) -> np.ndarray:
        """The most recent n raw ADC codes seen by the RX thread (bring-up capture)."""
        with self._lock:
            n = min(n, RAW_RING, self._raw_n)
            end = self._raw_n % RAW_RING
            idx = (np.arange(end - n, end)) % RAW_RING
            return self._raw[idx].copy()

    # ------------------------------------------------------------ TX settings
    def set_tx_mode(self, modulation: int, fec: int) -> None:
        """Fix the TX mode by hand (switches automatic mode off)."""
        self.set_auto_mode(False)
        with self._lock:
            self._tx_mode = (int(modulation), int(fec))
        self.log(f"TX mode {scheme_name(self.phy, self._tx_mode)}")

    @property
    def auto_mode(self) -> bool:
        return self._rate_ctl is not None

    def set_auto_mode(self, on: bool) -> None:
        """Rate adaptation: pick modulation and code from the far end's reports about our light (duplex links).
        Excludes bit loading, which adapts per subcarrier instead."""
        if on == self.auto_mode:
            return
        if not on:
            self._rate_ctl = None
            self.log("automatic mode off")
            return
        ladder = ladder_for(self.phy)
        if self.loading_mode != "off":
            self.set_loading_mode("off")
        with self._lock:
            self._pending_loading = None
            self._rate_ctl = RateController(ladder, self._tx_mode, time.monotonic())
        self.log("automatic mode on (needs the far end's reports: duplex)")
        self._use_rung()

    def _rate_event(self, report: Optional[dict] = None) -> None:
        """Feed the rate controller: a report from the far end, or just the time passing."""
        now = time.monotonic()
        with self._lock:
            ctl = self._rate_ctl
            if ctl is None:
                return
            if not self._tx_enabled:
                ctl.pause(now)
                return
            moved = ctl.tick(now) if report is None else ctl.on_report(report, now)
        if moved is not None:
            self._use_rung()

    def _use_rung(self) -> None:
        with self._lock:
            ctl = self._rate_ctl
            if ctl is None or ctl.rung.scheme == self._tx_mode:
                return
            old, self._tx_mode = self._tx_mode, ctl.rung.scheme
            retest = self._ber_test and self._schedule == [old]     # BER-test filler follows; an FEC-lab list does not
            if retest:
                self._schedule = [self._tx_mode]
                self._sched_id = (self._sched_id + 1) % 256
                self._bt_counter = 0
            text = f"auto: {scheme_name(self.phy, self._tx_mode)} ({ctl.describe()})"
        self.log(text)
        if retest:
            self._send_beacon()                                     # the far end counts missed test frames per mode

    def _auto_cap(self, mode: Scheme, n: int) -> int:
        """Automatic mode sends short frames on a weak link: they survive timing drift better."""
        ctl = self._rate_ctl
        return min(n, ctl.rung.max_payload) if ctl is not None and mode == ctl.rung.scheme else n

    def set_tx_level(self, bias_code: int, rms_codes: float) -> None:
        with self._lock:
            self._bias, self._rms = int(bias_code), float(rms_codes)
            self.mod.set_level(self._bias, self._rms)
        try:
            self.board.set_tx_idle(self._bias)
        except Exception as e:
            self.log(f"set_tx_idle: {e}")
        self.log(f"TX level bias {self._bias}, rms {self._rms:.1f} codes")

    def set_ber_test(self, enabled: bool, schemes: Optional[List[Scheme]] = None, payload_len: int = 1024) -> None:
        with self._lock:
            self._ber_test = bool(enabled)
            self._schedule = [tuple(s) for s in (schemes or [self._tx_mode])]  # type: ignore
            self._ber_len = int(payload_len)
            self._sched_id = (self._sched_id + 1) % 256
            self._bt_counter = 0
        if enabled:
            self.log("BER test on: " + ", ".join(scheme_name(self.phy, s) for s in self._schedule))
            self._send_beacon()
        else:
            self.log("BER test off")

    def set_loading(self, bits: np.ndarray, use: bool = True) -> int:
        """Adopt a bit-loading table (bits per data subcarrier) and announce it to the far end.

        The table is announced first (LOADING, robust control frames) and used only after the announcement has been
        transmitted plus LOADING_GUARD_S of samples, so the receiver knows it before the first frame that needs it
        (a LOADING frame and a frame using its table must not reach the demodulator in the same chunk)."""
        b = np.asarray(bits, dtype=np.uint8)
        self._validate_loading(b)
        with self._lock:
            self._loading_id = self._loading_id % 15 + 1
            tid = self._loading_id
            self._pending_loading = (tid, b, use)
            self._switch_at = self._tx_samples + int(LOADING_GUARD_S * self.fs)
        for _ in range(3):
            self.send_raw_control(R.ctrl_loading(tid, b))
        if not self._tx_enabled:
            self._apply_pending_loading()
        self.log(f"bit loading table {tid}: {int(b.sum())} bits/symbol" + (" (switching after announcement)"
                                                                           if use and self._tx_enabled else ""))
        return tid

    def _validate_loading(self, b: np.ndarray) -> None:
        n_data = int(getattr(getattr(self.mod, "lay", None), "n_data", 0) or 0)
        if n_data and b.shape != (n_data,):
            raise ValueError(f"a loading table needs {n_data} entries (one per data subcarrier), got {b.size}")
        if not set(np.unique(b).tolist()) <= {0, 1, 2, 4, 6}:
            raise ValueError("bits per subcarrier must be 0, 1, 2, 4 or 6")

    def _apply_pending_loading(self) -> None:
        with self._lock:
            if self._pending_loading is None:
                return
            tid, b, use = self._pending_loading
            self._pending_loading = None
            self.mod.set_loading(tid, b)
            self._loading = (tid, b)
            if use:
                self._tx_mode = (7, self._tx_mode[1])
        self.log(f"bit loading table {tid} in use" if use else f"bit loading table {tid} loaded")

    def set_auto_loading(self, on: bool) -> None:
        self._auto_loading = bool(on)
        self.log(f"automatic bit loading {'on' if on else 'off'}")

    def _maybe_adopt(self, bits: np.ndarray) -> None:
        """Adopt a recommended table only when it matters (> 5 % change in bits/symbol, or 10 s old and
        different), so the far end is not asked to learn a new table every second."""
        cur = self._loading[1] if self._loading else None
        now = time.monotonic()
        if cur is not None and len(cur) == len(bits):
            if not np.any(cur != bits):
                return
            change = abs(int(bits.sum()) - int(cur.sum())) / max(1, int(cur.sum()))
            if change <= 0.05 and now - self._loading_t < 10.0:
                return
        self._loading_t = now
        self.set_loading(bits, use=True)

    def compute_loading(self, snr_db) -> np.ndarray:
        """Bits per data subcarrier for a per-subcarrier SNR (PHY's compute_loading, this node's PhyConfig)."""
        cl = getattr(self.phy, "compute_loading", None)
        if cl is None:
            raise RuntimeError("the PHY has no compute_loading()")
        try:
            return np.asarray(cl(np.asarray(snr_db, dtype=float), cfg=self.cfg), dtype=np.uint8)
        except TypeError:
            return np.asarray(cl(np.asarray(snr_db, dtype=float)), dtype=np.uint8)

    def set_loading_mode(self, mode: str, source: Optional[str] = None) -> None:
        """Bit loading: 'off'; 'auto' = adopt the far end's recommendation (duplex: it measures our light);
        'own' = from this node's own measured per-subcarrier SNR (loopback, or a reciprocal link);
        'file' = a table from `source` (bits per data subcarrier, or SNR in dB per used/data subcarrier)."""
        if mode not in LOADING_MODES:
            raise ValueError(f"loading mode must be one of {LOADING_MODES}")
        if mode != "off":
            self.set_auto_mode(False)
        self._auto_loading = mode == "auto"
        self._own_loading = mode == "own"
        self.loading_mode = mode
        self.loading_source = source or ""
        if mode == "file":
            self.set_loading(self.load_loading_file(source), use=True)
        elif mode == "own" and self._snr_ema is not None:
            self.set_loading(self.compute_loading(self._snr_ema), use=True)
        self.log(f"bit loading: {mode}" + (f" ({source})" if source else ""))

    def load_loading_file(self, path) -> np.ndarray:
        """.npy or text (comma/space/newline separated): bits per data subcarrier (values 0/1/2/4/6),
        or SNR in dB per used or data subcarrier (anything else), which is converted with compute_loading()."""
        p = str(path)
        if p.endswith(".npy"):
            v = np.load(p).astype(float).ravel()
        else:
            import re
            vals: List[float] = []
            for line in open(p):
                line = line.split("#", 1)[0].strip()
                if not line:
                    continue
                cols = [c for c in re.split(r"[\s,;]+", line) if c]
                if len(cols) == 2:            # "subcarrier,value" rows (as written by save_snr_table)
                    vals.append(float(cols[1]))
                else:
                    vals.extend(float(c) for c in cols)
            v = np.array(vals)
        n_data = int(getattr(getattr(self.mod, "lay", None), "n_data", 0) or 0)
        if set(np.unique(v)) <= {0.0, 1.0, 2.0, 4.0, 6.0} and (not n_data or v.size == n_data):
            return v.astype(np.uint8)
        return self.compute_loading(v)

    def save_snr_table(self, path) -> int:
        """Write this node's measured per-subcarrier SNR (dB) for the other computer's 'file' loading mode."""
        with self._lock:
            sn = None if self._snr_ema is None else self._snr_ema.copy()
            k = None if self._subcarriers is None else self._subcarriers.copy()
        if sn is None:
            raise RuntimeError("no SNR measured yet: receive some frames first")
        with open(path, "w") as f:
            f.write("# ofdm_vlc measured SNR per used subcarrier [dB]; subcarrier,snr_db\n")
            for kk, s in zip(k if k is not None else range(len(sn)), sn):
                f.write(f"{int(kk)},{s:.2f}\n")
        return len(sn)

    # ------------------------------------------------------------ app interface
    def send(self, port: int, data: bytes, priority: int = 1) -> None:
        data = bytes(data)
        with self._lock:
            limit = self._limits.get(port)
            q = self._queues.setdefault(int(priority), collections.deque())
            if limit is not None:
                while self._qbytes[port] + len(data) > limit:
                    if not self._drop_oldest(port):
                        break
            q.append(_Msg(port, data, next(self._msg_ids) & 0xFFFF))
            self._qbytes[port] += len(data)

    def _drop_oldest(self, port: int) -> bool:
        for prio in sorted(self._queues):
            dq = self._queues[prio]
            for i, m in enumerate(dq):
                if m.port == port and not m.fragmented:
                    del dq[i]
                    self._qbytes[port] -= len(m.data)
                    self._dropped[port] += 1
                    return True
        return False

    def send_control(self, msg_type: int, obj: dict) -> None:
        self.send_raw_control(R.ctrl_json(msg_type, obj))

    def send_raw_control(self, data: bytes) -> None:
        self.send(R.PORT_CONTROL, data, priority=0)

    def subscribe(self, port: int, callback: Callable) -> None:
        self._subs[port].append(callback)

    def unsubscribe(self, port: int, callback: Callable) -> None:
        if callback in self._subs.get(port, []):
            self._subs[port].remove(callback)

    def subscribe_control(self, msg_type: int, callback: Callable) -> None:
        self._ctrl_subs[msg_type].append(callback)

    def hears_peer(self, max_age_s: float = 5.0) -> bool:
        """True while the far end's beacons arrive, i.e. a reverse link exists (duplex)."""
        p = self._peer
        return p is not None and time.monotonic() - p.get("rx_t", 0.0) < max_age_s

    def queued_bytes(self, port: Optional[int] = None) -> int:
        with self._lock:
            if port is None:
                return sum(self._qbytes.values())
            return self._qbytes.get(port, 0)

    def set_port_limit(self, port: int, max_bytes: Optional[int]) -> None:
        """Bound a port's queue; when full, the oldest unsent message of that port is dropped (live media)."""
        with self._lock:
            if max_bytes is None:
                self._limits.pop(port, None)
            else:
                self._limits[port] = int(max_bytes)

    def dropped(self, port: int) -> int:
        return self._dropped.get(port, 0)

    def max_payload(self) -> int:
        """Record bytes per frame in the current TX mode (PHY payload minus the MAC header)."""
        m, f = self._tx_mode
        try:
            n = int(min(self.mod.max_payload(m, f), getattr(self.cfg, "max_payload", 8192)))
        except Exception:
            n = int(getattr(self.cfg, "max_payload", 8192))
        return n - MAC_HDR.size

    def _flags(self, base: int) -> int:
        return base | (FLAG_SRC if self._src_bit else 0)

    def reset_stats(self) -> None:
        with self._lock:
            self._schemes.clear()
            self._totals.clear()
            self._bt_last_seq = None
            self._tx_win.clear()
            self._rx_win.clear()
        self.log("statistics reset")

    # ------------------------------------------------------------ TX thread
    def control_mode(self) -> Scheme:
        """Control traffic (beacons, LOADING, reports, NACKs) always uses the robust preset, never a bit-loading
        table: the far end must be able to decode the very message that announces a new table."""
        presets = getattr(self.phy, "PRESETS", {}) or {}
        ids = sorted(self.phy.FEC_SCHEMES)
        return tuple(presets.get("robust", (1, ids[min(1, len(ids) - 1)])))

    def _capacity(self, mode: Scheme) -> int:
        try:
            n = int(min(self.mod.max_payload(*mode), getattr(self.cfg, "max_payload", 8192)))
        except Exception:
            n = int(getattr(self.cfg, "max_payload", 8192))
        return self._auto_cap(mode, n) - MAC_HDR.size

    def _take_records(self, capacity: int, priorities: Optional[List[int]] = None) -> List[R.Record]:
        recs: List[R.Record] = []
        space = capacity
        overhead = R.REC_HDR.size + R.FRAG_HDR.size
        for prio in (sorted(self._queues) if priorities is None else priorities):
            if prio not in self._queues:
                continue
            dq = self._queues[prio]
            while dq and space > overhead + 8:
                m = dq[0]
                remaining = len(m.data) - m.offset
                if not m.fragmented and remaining + R.REC_HDR.size <= space:
                    recs.append(R.Record(m.port, 0, m.data))
                    space -= R.REC_HDR.size + remaining
                    self._qbytes[m.port] -= remaining
                    dq.popleft()
                    continue
                if recs and space < capacity // 4:
                    return recs                       # nearly full: the message starts the next frame
                take = min(remaining, space - overhead)
                last = take == remaining
                recs.append(R.fragment_record(m.port, m.msg_id, m.frag_index, last,
                                              m.data[m.offset:m.offset + take]))
                m.offset += take
                m.frag_index += 1
                m.fragmented = True
                space -= overhead + take
                self._qbytes[m.port] -= take
                if last:
                    dq.popleft()
                else:
                    return recs
        return recs

    def _next_tx_samples(self) -> np.ndarray:
        if self._pending_loading is not None and self._tx_samples >= self._switch_at and not self._queues.get(0):
            self._apply_pending_loading()
        codes = self._build_tx_samples()
        self._tx_samples += len(codes)
        return codes

    def _build_tx_samples(self) -> np.ndarray:
        with self._lock:
            mode = self._tx_mode
            job = None
            if self._queues.get(0):                   # control messages: their own robust frames ...
                cmode = self.control_mode()
                recs = self._take_records(self._capacity(cmode), [0])
                if recs:
                    seq = self._seq
                    self._seq = (self._seq + 1) % SEQ_MOD
                    job = ("data", cmode, seq, recs)
            if job is None and any(q for p, q in self._queues.items() if p != 0):   # ... then app data ...
                recs = self._take_records(self._capacity(mode), [p for p in sorted(self._queues) if p != 0])
                if recs:
                    seq = self._seq
                    self._seq = (self._seq + 1) % SEQ_MOD
                    job = ("data", mode, seq, recs)
            if job is None and self._ber_test and self._schedule:   # ... BER-test frames fill the idle airtime
                L = len(self._schedule)
                wrap = SEQ_MOD - SEQ_MOD % L
                seq = self._bt_counter % wrap
                scheme = self._schedule[seq % L]
                self._bt_counter = (self._bt_counter + 1) % wrap
                self._bt_sent[scheme] += 1
                job = ("bt", scheme, seq, self._auto_cap(scheme, self._ber_len))
        if job is None:
            return self.mod.idle(max(256, int(self.fs * IDLE_CHUNK_S)))
        kind, scheme, seq, arg = job
        if kind == "bt":
            n = min(arg, self.mod.max_payload(*scheme))
            payload = self.phy.prbs_payload(seq, n)
            codes = self.mod.frame(payload, scheme[0], scheme[1], seq, self._flags(self.phy.FLAG_BERTEST))
            nbytes = 0
        else:
            payload = MAC_HDR.pack(MAC_VERSION, self.src_id) + R.pack_records(arg)
            codes = self.mod.frame(payload, scheme[0], scheme[1], seq, self._flags(0))
            nbytes = len(payload)
        now = time.monotonic()
        with self._lock:
            # the TX display shows data / BER-test frames; control-only frames only when nothing else is sent
            control_only = kind == "data" and scheme == self.control_mode() and all(r.port == R.PORT_CONTROL for r in arg)
            if not control_only or now - self._last_data_tx_t > 1.0:
                self._last_tx = getattr(self.mod, "last_tx", None)
            if not control_only:
                self._last_data_tx_t = now
            self._totals["tx_frames"] += 1
            self._totals["tx_bytes"] += nbytes
            self._totals["tx_airtime_s"] += len(codes) / self.fs
            if nbytes:
                self._tx_win.append((now, nbytes))
        return codes

    def _tx_loop(self) -> None:
        while self._tx_enabled and self._running:
            try:
                q = self.board.tx_queued_s()
            except Exception as e:
                self.log(f"TX queue query failed: {e}")
                time.sleep(0.1)
                continue
            if q >= TX_TARGET_S:
                # sleep until roughly half the excess has been played (fewer wake-ups = less GIL churn)
                time.sleep(min(0.02, max(0.002, 0.5 * (q - TX_TARGET_S) + 0.002)))
                continue
            codes = self._next_tx_samples()
            try:
                self.board.write(codes)
            except Exception as e:
                self.log(f"TX write failed: {e}")
                time.sleep(0.05)

    # ------------------------------------------------------------ RX thread
    def _rx_loop(self) -> None:
        while self._rx_enabled and self._running:
            try:
                chunk = self.board.read(timeout=0.2)
            except Exception as e:
                self.log(f"RX read failed: {e}")
                time.sleep(0.1)
                continue
            if chunk is None:
                continue
            s = chunk.samples
            with self._lock:
                self._totals["rx_samples"] += len(s)
                if chunk.gap_before:
                    self._totals["rx_gaps"] += 1
                k = len(s)
                if k >= RAW_RING:
                    self._raw[:] = s[-RAW_RING:]
                    self._raw_n += k
                else:
                    pos = self._raw_n % RAW_RING
                    first = min(k, RAW_RING - pos)
                    self._raw[pos:pos + first] = s[:first]
                    self._raw[:k - first] = s[first:]
                    self._raw_n += k
            t_feed = time.perf_counter()
            c_feed = _thread_time()
            try:
                try:
                    frames = self.demod.feed(s, chunk.gap_before, first_index=getattr(chunk, "first_index", None))
                except TypeError:
                    frames = self.demod.feed(s, chunk.gap_before)
            except Exception as e:
                self.log(f"demodulator error: {e}")
                traceback.print_exc()
                self.demod.reset()
                continue
            done = time.monotonic()
            with self._lock:
                self._totals["rx_proc_s"] += time.perf_counter() - t_feed
                if c_feed == c_feed:
                    self._totals["rx_proc_cpu_s"] += _thread_time() - c_feed
            # RX path latency: chunk arrival -> decoded, plus on average half a chunk of buffering
            lat = done - float(getattr(chunk, "t_host", done)) + 0.5 * len(s) / self.fs
            for f in frames:
                self._handle_frame(f, lat)

    def _scheme_stats(self, scheme: Scheme) -> SchemeStats:
        st = self._schemes.get(scheme)
        if st is None:
            st = SchemeStats(scheme, scheme_name(self.phy, scheme))
            self._schemes[scheme] = st
        return st

    _FRAME_FIELDS = (("snr", "snr_avg_db", 1.0), ("evm", "evm_db", 1.0), ("level", "rx_level_dbfs", 1.0),
                     ("clip", "clip_fraction", 1.0), ("sfo", "sfo_ppm", 1.0), ("timing", "timing_offset", 1.0),
                     ("sync", "sync_metric", 1.0), ("dc", "rx_dc_offset", 1.0), ("hsnr", "header_snr_db", 1.0),
                     ("p2r", "peak_to_rms_db", 1.0), ("decode", "decode_time_s", 1.0))

    def _accumulate_frame(self, f, rx_latency_s: float) -> None:
        fs = self._fsum
        fs["n"] += 1
        for key, attr, scale in self._FRAME_FIELDS:
            v = getattr(f, attr, None)
            try:
                v = float(v) * scale
            except (TypeError, ValueError):
                continue
            if math.isfinite(v):
                fs[key] += v
                fs[key + "_n"] += 1
        if math.isfinite(rx_latency_s):
            fs["rxlat"] += rx_latency_s
            fs["rxlat_n"] += 1
            a = 0.1
            self._rx_lat_ema = rx_latency_s if math.isnan(self._rx_lat_ema) else \
                (1 - a) * self._rx_lat_ema + a * rx_latency_s
        corr = getattr(f, "fec_corrected_bits", None)
        if corr is not None:
            try:
                self._totals["rx_fec_corrected"] += float(corr)
            except (TypeError, ValueError):
                pass

    def _is_own(self, f) -> bool:
        """A frame we sent ourselves (seen through self-coupling or a reflection)."""
        if not f.header_ok or not self._tx_enabled:
            return False
        bit = 1 if (int(f.flags) & FLAG_SRC) else 0
        if self._peer_bit is not None and self._peer_bit != self._src_bit and bit == self._src_bit:
            return True
        p = f.payload if f.ok else None
        if p and len(p) >= MAC_HDR.size and p[0] == MAC_VERSION:
            return MAC_HDR.unpack_from(p, 0)[1] == self.src_id
        return False

    def _handle_frame(self, f, rx_latency_s: float = float("nan")) -> None:
        if self._is_own(f):
            with self._lock:
                self._totals["rx_own"] += 1
            return
        now = time.monotonic()
        bt = bool(f.header_ok and (f.flags & self.phy.FLAG_BERTEST))
        with self._lock:
            T = self._totals
            T["rx_detected"] += 1
            if not f.header_ok:
                T["rx_header_fail"] += 1
            else:
                T["rx_ok" if f.ok else "rx_crc_fail"] += 1
                self._last_rx = f
                self._accumulate_frame(f, rx_latency_s)
                scheme = (int(f.modulation), int(f.fec))
                st = self._scheme_stats(scheme)
                st.frames_ok += 1 if f.ok else 0
                st.frames_crc_fail += 0 if f.ok else 1
                st.bits_pre += int(getattr(f, "bits_pre", 0) or 0)
                st.errors_pre += int(getattr(f, "errors_pre", 0) or 0)
                st.bits_post += int(getattr(f, "bits_post", 0) or 0)
                st.errors_post += int(getattr(f, "errors_post", 0) or 0)
                try:
                    st.airtime_s += self.mod.frame_samples(int(f.length), scheme[0], scheme[1]) / self.fs
                except Exception:
                    pass
                if f.ok:
                    st.payload_bytes_ok += int(f.length)
                    st.window.append((now, int(f.length)))
                a = 0.2
                snr = float(getattr(f, "snr_avg_db", float("nan")))
                evm = float(getattr(f, "evm_db", float("nan")))
                st.snr_db = snr if math.isnan(st.snr_db) else (1 - a) * st.snr_db + a * snr
                st.evm_db = evm if math.isnan(st.evm_db) else (1 - a) * st.evm_db + a * evm
                st.last_t = now
                if math.isfinite(snr):
                    w = max(a, 1.0 - math.exp(-(now - self._snr_avg_t) / SNR_AVG_TAU_S))
                    self._snr_avg = snr if math.isnan(self._snr_avg) else (1 - w) * self._snr_avg + w * snr
                    self._snr_avg_t = now
                snr_vec = getattr(f, "snr_db", None)
                if snr_vec is not None and len(snr_vec):
                    v = np.asarray(snr_vec, dtype=np.float64)
                    if self._snr_ema is None or len(self._snr_ema) != len(v):
                        self._snr_ema = v.copy()
                    else:
                        self._snr_ema = 0.8 * self._snr_ema + 0.2 * v
                    self._subcarriers = np.asarray(getattr(f, "subcarriers", np.arange(len(v))))
                if bt:
                    st.bt_frames += 1
                    self._count_missed_bt(int(f.seq))
                if f.ok and not bt:
                    self._rx_win.append((now, int(f.length)))
                    T["rx_bytes"] += int(f.length)
                self._last_report_rx_t = now
        if f.header_ok and f.ok and not bt and f.payload:
            self._dispatch(f)

    def _count_missed_bt(self, seq: int) -> None:
        sched = self._peer_sched
        L = len(sched) if sched else 1
        wrap = SEQ_MOD - SEQ_MOD % L
        if self._bt_last_seq is not None:
            gap = (seq - self._bt_last_seq - 1) % wrap
            if 0 < gap < 512:
                for k in range(1, gap + 1):
                    s = (self._bt_last_seq + k) % wrap
                    scheme = tuple(sched[s % L]) if sched else None
                    if scheme is not None:
                        self._scheme_stats(scheme).frames_missed += 1  # type: ignore
                    self._totals["rx_bt_missed"] += 1
        self._bt_last_seq = seq

    def _dispatch(self, f) -> None:
        p = f.payload
        if len(p) >= MAC_HDR.size and p[0] == MAC_VERSION:
            p = p[MAC_HDR.size:]
        for rec in R.unpack_records(p):
            data = self._reasm.add(rec)
            if data is None:
                continue
            if rec.port == R.PORT_CONTROL:
                self._handle_control(data, f)
                continue
            for cb in list(self._subs.get(rec.port, [])):
                try:
                    cb(data, f)
                except Exception as e:
                    self.log(f"port {rec.port} handler error: {e}")
                    traceback.print_exc()

    def _handle_control(self, data: bytes, f) -> None:
        t, obj = R.parse_ctrl(data)
        if t == R.CTRL_BEACON and isinstance(obj, dict):
            first = self._peer is None
            with self._lock:
                obj["rx_t"] = time.monotonic()
                self._peer = obj
                pb = obj.get("bit")
                if pb is not None:
                    self._peer_bit = int(pb)
                    if self._peer_bit == self._src_bit and int(obj.get("src", 0)) < self.src_id:
                        self._src_bit ^= 1          # both ends picked the same bit: the larger id changes
                        self.log(f"source bit changed to {self._src_bit} to differ from {obj.get('name')}")
                sched = [tuple(s) for s in obj.get("sched", [])]
                if obj.get("sched_id") != self._peer_sched_id:
                    self._peer_sched_id = obj.get("sched_id")
                    self._bt_last_seq = None
                self._peer_sched = sched if obj.get("bt") else self._peer_sched
            if first:
                self.log(f"hearing {obj.get('name', '?')}")
        elif t == R.CTRL_LOADING and obj is not None:
            tid, bits = obj
            try:
                self.demod.set_loading(int(tid), bits)
                self._loading_peer = dict(self._loading_peer)
                self._loading_peer[int(tid)] = bits
            except Exception as e:
                self.log(f"loading table {tid} rejected: {e}")
        elif t == R.CTRL_LINK_REPORT and isinstance(obj, dict):
            with self._lock:
                obj["rx_t"] = time.monotonic()
                self._peer_report = obj
            rec = obj.get("loading")
            if self._auto_loading and rec:
                self._maybe_adopt(np.asarray(rec, dtype=np.uint8))
            self._rate_event(obj)
        for cb in list(self._ctrl_subs.get(t, [])):
            try:
                cb(obj, f)
            except Exception as e:
                self.log(f"control handler error: {e}")

    # ------------------------------------------------------------ housekeeping thread
    def _send_beacon(self) -> None:
        with self._lock:
            m, fec = self._tx_mode
            obj = {"name": self.name, "serial": getattr(self.board, "serial", ""), "rate": self.fs,
                   "src": self.src_id, "bit": self._src_bit,
                   "mod": m, "fec": fec, "bias": self._bias, "rms": self._rms, "bt": self._ber_test,
                   "sched": [list(s) for s in self._schedule] if self._ber_test else [],
                   "sched_id": self._sched_id, "bt_len": self._ber_len,
                   "bt_sent": {f"{s[0]},{s[1]}": n for s, n in self._bt_sent.items()},
                   "table": self._loading[0] if self._loading else 0,
                   "tx_lat_ms": None if math.isnan(self._tx_lat_ms) else round(self._tx_lat_ms, 2)}
        self.send_control(R.CTRL_BEACON, obj)

    def _send_report(self) -> None:
        with self._lock:
            sn = self._snr_ema
            T = self._totals
            ok, bad, hf = T.get("rx_ok", 0), T.get("rx_crc_fail", 0), T.get("rx_header_fail", 0)
            schemes = {f"{s[0]},{s[1]}": [st.frames, st.fer, st.ber_pre, st.ber_post]
                       for s, st in self._schemes.items()}
            obj = {"name": self.name, "ok": ok, "crc_fail": bad, "header_fail": hf,
                   "snr_avg": self._snr_avg if math.isfinite(self._snr_avg) else None,
                   "snr": [round(float(x), 1) for x in sn] if sn is not None else None,
                   "schemes": schemes,
                   "rx_lat_ms": None if math.isnan(self._rx_lat_ema) else round(1e3 * self._rx_lat_ema, 2)}
        if getattr(self.phy, "compute_loading", None) is not None and sn is not None:
            try:
                obj["loading"] = [int(b) for b in self.compute_loading(sn)]
            except Exception:
                pass
        self.send_control(R.CTRL_LINK_REPORT, obj)

    def _housekeeping(self) -> None:
        t_status = t_beacon = t_report = t_loading = t_own = 0.0
        while self._running and not self._stop_evt.is_set():
            now = time.monotonic()
            if now - t_status >= STATUS_PERIOD_S:
                t_status = now
                try:
                    st = self.board.status()
                    with self._lock:
                        self._status = st
                    if self._tx_enabled:
                        q = self.board.tx_queued_s()
                        dev = max(0, st.tx_blocks_in - st.tx_blocks_played) * P.TX_BLOCK_BYTES / self.fs
                        T = self._totals
                        frame = T.get("tx_airtime_s", 0.0) / max(1.0, T.get("tx_frames", 0.0))
                        self._tx_lat_ms = 1e3 * (q + dev + frame)
                except Exception as e:
                    self.log(f"status: {e}")
            self._rate_event()
            if self._tx_enabled:
                if now - t_beacon >= BEACON_PERIOD_S:
                    t_beacon = now
                    self._send_beacon()
                if self._rx_enabled and now - t_report >= REPORT_PERIOD_S and now - self._last_report_rx_t < 2.0:
                    t_report = now
                    self._send_report()
                if self._loading and now - t_loading >= LOADING_PERIOD_S and self._tx_mode[0] == 7:
                    t_loading = now
                    self.send_raw_control(R.ctrl_loading(*self._loading))
                if self._own_loading and now - t_own >= OWN_LOADING_PERIOD_S and self._snr_ema is not None:
                    t_own = now
                    try:
                        self._maybe_adopt(self.compute_loading(self._snr_ema))
                    except Exception as e:
                        self.log(f"own loading: {e}")
            self._reasm.expire(now)
            self._stop_evt.wait(0.05)

    # ------------------------------------------------------------ GUI snapshot
    def snapshot(self) -> NodeSnapshot:
        now = time.monotonic()
        with self._lock:
            def rate(win):
                return 8.0 * sum(b for t, b in win if now - t <= 2.0) / 2.0
            peer = dict(self._peer) if self._peer and now - self._peer.get("rx_t", 0) < 5.0 else None
            rep = dict(self._peer_report) if self._peer_report and now - self._peer_report.get("rx_t", 0) < 5.0 else None
            return NodeSnapshot(
                name=self.name, t=now, tx_enabled=self._tx_enabled, rx_enabled=self._rx_enabled,
                sample_rate=self.fs, tx_mode=self._tx_mode, tx_mode_name=scheme_name(self.phy, self._tx_mode),
                tx_level=(self._bias, self._rms), ber_test=self._ber_test, ber_schedule=list(self._schedule),
                last_tx=self._last_tx, last_rx=self._last_rx,
                schemes={k: v.copy() for k, v in self._schemes.items()}, totals=dict(self._totals),
                tx_bps=rate(self._tx_win), rx_bps=rate(self._rx_win), device_status=self._status,
                device_info=getattr(self.board, "info", None), peer=peer, peer_report=rep,
                loading=self._loading, events=list(self._events), queued=dict(self._qbytes),
                snr_ema_db=None if self._snr_ema is None else self._snr_ema.copy(),
                subcarriers=None if self._subcarriers is None else self._subcarriers.copy(),
                frame_sums=dict(self._fsum), tx_queue_s=self._queue_s("tx_queued_s"),
                rx_queue_s=self._queue_s("rx_queued_s"), demod_stats=self._demod_stats(),
                rx_latency_ms=1e3 * self._rx_lat_ema, tx_latency_ms=self._tx_lat_ms,
                auto_mode="" if self._rate_ctl is None else self._rate_ctl.describe())

    def _queue_s(self, method: str) -> float:
        fn = getattr(self.board, method, None)
        if fn is None:
            return float("nan")
        try:
            return float(fn())
        except Exception:
            return float("nan")

    def _demod_stats(self) -> Dict[str, float]:
        st = getattr(self.demod, "stats", None)
        if not isinstance(st, dict):
            return {}
        out = {}
        for k, v in st.items():
            try:
                out[k] = float(v)
            except (TypeError, ValueError):
                pass
        return out


def code_rate(phy, fec: int) -> float:
    return fec_rate(phy, fec)
