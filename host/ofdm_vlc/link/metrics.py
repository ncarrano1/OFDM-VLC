"""Live metrics: a rolling history of everything measurable about a node, sampled a few times per second.

MetricsRecorder samples Node.snapshot(), the board's status counters, the demodulator's statistics and any app
sources (chat, files, tunnels register a callable returning a dict of numbers). Rates and error ratios are computed
over each sampling interval from cumulative counters, so the curves show what is happening now (BER of the last
0.25 s, not since start). The history covers `horizon_s` and exports to CSV.

Optional PHY fields (DESIGN.md "Live metrics") are read with getattr and show as NaN when absent.
"""
from __future__ import annotations

import collections
import csv
import math
import threading
import time
from typing import Callable, Deque, Dict, List, Optional, Sequence, Tuple

import numpy as np

NAN = float("nan")

# key: (label, unit, group). Groups decide which time-series plot a metric goes to.
METRICS: Dict[str, Tuple[str, str, str]] = {
    "ber_pre": ("BER before FEC", "", "errors"),
    "ber_post": ("BER after FEC", "", "errors"),
    "fer": ("frame error rate", "", "errors"),
    "snr_db": ("SNR (average)", "dB", "signal"),
    "evm_db": ("EVM", "dB", "signal"),
    "header_snr_db": ("header SNR", "dB", "signal"),
    "rx_level_dbfs": ("RX level", "dBFS", "level"),
    "clip_pct": ("ADC clipping", "%", "level"),
    "dc_offset": ("RX DC offset", "codes", "level"),
    "peak_to_rms_db": ("RX peak/RMS", "dB", "level"),
    "light_ua": ("received light (PD_DC)", "uA", "light"),
    "sfo_ppm": ("clock offset (SFO)", "ppm", "sync"),
    "timing_offset": ("timing offset", "samples", "sync"),
    "sync_metric": ("sync metric", "", "sync"),
    "rx_goodput_bps": ("RX goodput", "b/s", "rates"),
    "tx_goodput_bps": ("TX goodput", "b/s", "rates"),
    "phy_rate_bps": ("PHY raw rate (TX mode)", "b/s", "rates"),
    "net_rate_bps": ("PHY net rate after FEC", "b/s", "rates"),
    "frames_ok_s": ("frames ok", "1/s", "frames"),
    "frames_crc_s": ("CRC failures", "1/s", "frames"),
    "frames_hdr_s": ("header failures", "1/s", "frames"),
    "frames_lost_s": ("frames lost (BER test)", "1/s", "frames"),
    "fec_corrected_s": ("bits corrected by FEC", "1/s", "frames"),
    "dsp_load_pct": ("DSP load (processing / signal time)", "%", "host"),
    "dsp_cpu_pct": ("DSP CPU (demodulator thread CPU / signal time)", "%", "host"),
    "decode_ms": ("decode time per frame", "ms", "host"),
    "latency_ms": ("one-way latency estimate", "ms", "latency"),
    "tx_latency_ms": ("TX path latency", "ms", "latency"),
    "rx_latency_ms": ("RX path latency", "ms", "latency"),
    "tx_queue_ms": ("TX host queue", "ms", "latency"),
    "rx_queue_ms": ("RX host queue", "ms", "latency"),
    "underruns_s": ("TX underruns", "1/s", "usb"),
    "rx_drops_s": ("RX blocks dropped", "1/s", "usb"),
    "dcmi_ovr_s": ("DCMI overruns", "1/s", "usb"),
    "gaps_s": ("RX gaps", "1/s", "usb"),
    "dma_err_s": ("DMA errors", "1/s", "usb"),
}

# Cumulative counters kept as columns too (handy in the CSV)
COUNTERS = ("frames_ok", "frames_crc", "frames_hdr", "frames_lost", "bits_pre", "errors_pre", "bits_post",
            "errors_post", "rx_bytes", "tx_bytes", "tx_frames", "underruns", "rx_drops", "dcmi_ovr", "gaps")

GROUPS = {
    "errors": ("Error rates (per interval)", "log"),
    "signal": ("SNR / EVM [dB]", "linear"),
    "level": ("RX level, clipping, DC", "linear"),
    "light": ("Received light [uA]", "linear"),
    "sync": ("Sync: SFO [ppm], timing [samples]", "linear"),
    "rates": ("Rates [Mb/s]", "linear"),
    "frames": ("Frames per second", "linear"),
    "host": ("Host DSP", "linear"),
    "latency": ("Latency and queues [ms]", "linear"),
    "usb": ("USB / capture events per second", "linear"),
    "apps": ("Applications", "linear"),
}


def _num(x, default=NAN) -> float:
    try:
        v = float(x)
        return v
    except (TypeError, ValueError):
        return default


def phy_rates(node, snap) -> Tuple[float, float]:
    """(raw PHY bit rate, net rate after FEC) of the node's TX mode, from the TxSnapshot when available."""
    tx = snap.last_tx
    raw = _num(getattr(tx, "phy_rate_bps", None)) if tx is not None else NAN
    net = _num(getattr(tx, "net_rate_bps", None)) if tx is not None else NAN
    if not math.isnan(raw) and not math.isnan(net):
        return raw, net
    cfg = node.cfg
    n_data = int(getattr(cfg, "k_last", 116) - getattr(cfg, "k_first", 3) + 1 - getattr(cfg, "n_pilots", 9))
    try:
        lay = node.phy.layout(cfg) if hasattr(node.phy, "layout") else None
        if lay is not None:
            n_data = int(lay.n_data)
    except Exception:
        pass
    bits = {0: 1, 1: 2, 2: 4, 3: 6}.get(snap.tx_mode[0], 4)
    if snap.tx_mode[0] == 7 and snap.loading is not None:
        per_sym = float(np.sum(snap.loading[1]))
    else:
        per_sym = float(n_data * bits)
    sym_rate = snap.sample_rate / (getattr(cfg, "n_fft", 256) + getattr(cfg, "n_cp", 32))
    s = node.phy.FEC_SCHEMES.get(snap.tx_mode[1])
    rate = _num(getattr(s, "rate", 1.0), 1.0)
    return per_sym * sym_rate, per_sym * sym_rate * rate


class MetricsRecorder:
    def __init__(self, node, period_s: float = 0.25, horizon_s: float = 180.0):
        self.node = node
        self.period_s = float(period_s)
        self.history: Deque[Dict[str, float]] = collections.deque(maxlen=int(horizon_s / period_s) + 1)
        self._sources: Dict[str, Callable[[], Dict[str, float]]] = {}
        self._prev: Optional[Dict[str, float]] = None
        self._t0 = time.monotonic()
        self._wall0 = time.time()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self.app_keys: List[str] = []

    # ---- sources and lifecycle
    def add_source(self, name: str, fn: Callable[[], Dict[str, float]]) -> None:
        """fn() returns {key: number}; cumulative keys ending in '_total' also get a per-second rate '<key>_s'."""
        self._sources[name] = fn

    def start(self) -> "MetricsRecorder":
        if not self._running:
            self._running = True
            self._thread = threading.Thread(target=self._loop, name=f"{self.node.name}-metrics", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def _loop(self) -> None:
        nxt = time.monotonic()
        while self._running:
            try:
                self.sample()
            except Exception as e:
                self.node.log(f"metrics: {e}")
            nxt += self.period_s
            time.sleep(max(0.0, nxt - time.monotonic()))

    # ---- sampling
    def _cumulative(self, snap) -> Dict[str, float]:
        T = snap.totals
        c = dict(frames_ok=T.get("rx_ok", 0.0), frames_crc=T.get("rx_crc_fail", 0.0),
                 frames_hdr=T.get("rx_header_fail", 0.0), frames_lost=T.get("rx_bt_missed", 0.0),
                 bits_pre=float(sum(s.bits_pre for s in snap.schemes.values())),
                 errors_pre=float(sum(s.errors_pre for s in snap.schemes.values())),
                 bits_post=float(sum(s.bits_post for s in snap.schemes.values())),
                 errors_post=float(sum(s.errors_post for s in snap.schemes.values())),
                 rx_bytes=T.get("rx_bytes", 0.0), tx_bytes=T.get("tx_bytes", 0.0), tx_frames=T.get("tx_frames", 0.0),
                 gaps=T.get("rx_gaps", 0.0), rx_samples=T.get("rx_samples", 0.0), proc_s=T.get("rx_proc_s", 0.0),
                 cpu_s=T.get("rx_proc_cpu_s", 0.0),
                 fec_corr=T.get("rx_fec_corrected", 0.0))
        fs = snap.frame_sums or {}
        for k, v in fs.items():
            c[f"fsum_{k}"] = float(v)
        st = snap.device_status
        if st is not None:
            c.update(underruns=float(st.tx_underruns), rx_drops=float(st.rx_blocks_dropped),
                     dcmi_ovr=float(st.rx_dcmi_overruns), dma_err=float(st.dma_errors))
        return c

    def sample(self) -> Dict[str, float]:
        node = self.node
        snap = node.snapshot()
        now = time.monotonic()
        cum = self._cumulative(snap)
        row: Dict[str, float] = {"t": now - self._t0, "wall": time.time()}
        prev = self._prev
        dt = (now - prev["_t"]) if prev else NAN

        def d(key: str) -> float:
            if prev is None or key not in cum or key not in prev:
                return NAN
            return cum[key] - prev[key]

        def rate(key: str) -> float:
            v = d(key)
            return v / dt if prev is not None and dt > 0 and not math.isnan(v) else NAN

        def ratio(num: str, den: str) -> float:
            n, m = d(num), d(den)
            return n / m if (m and not math.isnan(m) and m > 0) else NAN

        row["ber_pre"] = ratio("errors_pre", "bits_pre")
        row["ber_post"] = ratio("errors_post", "bits_post")
        bad = sum(d(k) for k in ("frames_crc", "frames_hdr", "frames_lost"))
        tot = bad + d("frames_ok")
        row["fer"] = bad / tot if tot and not math.isnan(tot) and tot > 0 else NAN
        row["frames_ok_s"] = rate("frames_ok")
        row["frames_crc_s"] = rate("frames_crc")
        row["frames_hdr_s"] = rate("frames_hdr")
        row["frames_lost_s"] = rate("frames_lost")
        row["fec_corrected_s"] = rate("fec_corr")
        row["rx_goodput_bps"] = 8.0 * rate("rx_bytes")
        row["tx_goodput_bps"] = 8.0 * rate("tx_bytes")
        row["phy_rate_bps"], row["net_rate_bps"] = phy_rates(node, snap) if snap.tx_enabled else (NAN, NAN)
        sig = d("rx_samples") / snap.sample_rate if snap.sample_rate else NAN
        row["dsp_load_pct"] = 100.0 * d("proc_s") / sig if sig and not math.isnan(sig) and sig > 0 else NAN
        row["dsp_cpu_pct"] = (100.0 * d("cpu_s") / sig if sig and not math.isnan(sig) and sig > 0
                              and "rx_proc_cpu_s" in snap.totals else NAN)
        for k in ("underruns", "rx_drops", "dcmi_ovr", "gaps", "dma_err"):
            row[{"underruns": "underruns_s", "rx_drops": "rx_drops_s", "dcmi_ovr": "dcmi_ovr_s",
                 "gaps": "gaps_s", "dma_err": "dma_err_s"}[k]] = rate(k)
        # per-frame averages over the interval (cumulative sums kept by the node)
        for key, out in (("snr", "snr_db"), ("evm", "evm_db"), ("level", "rx_level_dbfs"), ("clip", "clip_pct"),
                         ("sfo", "sfo_ppm"), ("timing", "timing_offset"), ("sync", "sync_metric"),
                         ("dc", "dc_offset"), ("hsnr", "header_snr_db"), ("p2r", "peak_to_rms_db"),
                         ("decode", "decode_ms"), ("rxlat", "rx_latency_ms")):
            num = d(f"fsum_{key}")
            cnt = d(f"fsum_{key}_n")
            row[out] = num / cnt if cnt and not math.isnan(cnt) and cnt > 0 else NAN
        if not math.isnan(row["clip_pct"]):
            row["clip_pct"] *= 100.0
        if not math.isnan(row["decode_ms"]):
            row["decode_ms"] *= 1e3
        if not math.isnan(row["rx_latency_ms"]):
            row["rx_latency_ms"] *= 1e3
        st = snap.device_status
        row["light_ua"] = st.photocurrent_ua if st is not None else NAN
        txq = _num(getattr(snap, "tx_queue_s", NAN))
        rxq = _num(getattr(snap, "rx_queue_s", NAN))
        row["tx_queue_ms"] = 1e3 * txq
        row["rx_queue_ms"] = 1e3 * rxq
        dev_ms = NAN
        if st is not None and snap.tx_enabled:
            dev_ms = 1e3 * max(0, st.tx_blocks_in - st.tx_blocks_played) * 16384 / max(1.0, snap.sample_rate)
        frame_ms = 1e3 * _num(snap.totals.get("tx_airtime_s", 0)) / max(1.0, snap.totals.get("tx_frames", 0) or 1.0)
        tx_lat = (txq * 1e3 if not math.isnan(txq) else 0.0) + (dev_ms if not math.isnan(dev_ms) else 0.0) + frame_ms
        row["tx_latency_ms"] = tx_lat if snap.tx_enabled else NAN
        peer_rx = _num((snap.peer_report or {}).get("rx_lat_ms"))
        peer_tx = _num((snap.peer or {}).get("tx_lat_ms"))
        if snap.tx_enabled and not math.isnan(peer_rx):
            row["latency_ms"] = tx_lat + peer_rx                  # our light, measured at the far end
        elif not math.isnan(peer_tx) and not math.isnan(row["rx_latency_ms"]):
            row["latency_ms"] = peer_tx + row["rx_latency_ms"]    # the far end's light, measured here
        else:
            row["latency_ms"] = NAN
        for k in COUNTERS:
            row[k] = cum.get(k, NAN)
        # app sources: values as-is; '*_total' counters also as per-second rates
        keys = []
        for name, fn in list(self._sources.items()):
            try:
                vals = fn() or {}
            except Exception:
                vals = {}
            for k, v in vals.items():
                key = f"{name}_{k}"
                row[key] = _num(v)
                keys.append(key)
                if k.endswith("_total"):
                    cum[key] = _num(v)
                    rk = key[:-len("_total")] + "_s"
                    row[rk] = rate(key)
                    keys.append(rk)
        cum["_t"] = now
        self._prev = cum
        with self._lock:
            self.app_keys = sorted(set(keys))
            self.history.append(row)
        return row

    # ---- access
    def latest(self) -> Dict[str, float]:
        with self._lock:
            return dict(self.history[-1]) if self.history else {}

    def series(self, key: str, window_s: float = 60.0) -> Tuple[np.ndarray, np.ndarray]:
        with self._lock:
            rows = list(self.history)
        if not rows:
            return np.zeros(0), np.zeros(0)
        t_end = rows[-1]["t"]
        rows = [r for r in rows if t_end - r["t"] <= window_s]
        t = np.array([r["t"] - t_end for r in rows])
        v = np.array([_num(r.get(key)) for r in rows])
        return t, v

    def columns(self) -> List[str]:
        with self._lock:
            rows = list(self.history)
        keys = ["t", "wall"] + [k for k in METRICS] + list(COUNTERS)
        extra = sorted({k for r in rows for k in r} - set(keys))
        return keys + extra

    def to_csv(self, path) -> int:
        cols = self.columns()
        with self._lock:
            rows = list(self.history)
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time_s", "unix_time"] + cols[2:])
            for r in rows:
                w.writerow([f"{r['t']:.3f}", f"{r['wall']:.3f}"] +
                           ["" if math.isnan(_num(r.get(c))) else f"{_num(r.get(c)):.6g}" for c in cols[2:]])
        return len(rows)


def describe(row: Dict[str, float], keys: Sequence[str]) -> str:
    """One compact text line for the CLI."""
    parts = []
    for k in keys:
        label, unit, _ = METRICS.get(k, (k, "", ""))
        v = _num(row.get(k))
        if math.isnan(v):
            s = "-"
        elif k.startswith("ber") or k == "fer":
            s = "0" if v == 0 else f"{v:.1e}"
        elif unit == "b/s":
            s = f"{v / 1e6:.2f}M"
        else:
            s = f"{v:.1f}"
        parts.append(f"{k}={s}")
    return "  ".join(parts)


def app_sources(recorder: MetricsRecorder, chat=None, files=None, tunnels: Sequence = ()) -> None:
    """Register the standard per-app metrics."""
    if chat is not None:
        recorder.add_source("chat", lambda: {
            "sent_total": sum(1 for m in chat.history if m.local),
            "received_total": sum(1 for m in chat.history if not m.local),
            "duplicates_total": chat.duplicates})
    if files is not None:
        def fstats():
            with files._lock:
                ins = [f for f in files.incoming.values() if f.have_meta]
                outs = list(files.outgoing.values())
                active_in = [f for f in ins if f.state == "receiving"]
                return {"rx_chunks_total": sum(len(f.chunks) if f.state == "receiving" else f.n_chunks for f in ins),
                        "rx_duplicates_total": sum(f.duplicates for f in ins),
                        "rx_missing": sum(f.n_chunks - len(f.chunks) for f in active_in),
                        "rx_progress_pct": 100.0 * (sum(f.progress for f in active_in) / len(active_in)) if active_in else NAN,
                        "rx_complete_total": sum(1 for f in ins if f.state == "complete"),
                        "tx_chunks_total": sum(f.chunks_sent for f in outs),
                        "tx_progress_pct": 100.0 * (sum(f.progress for f in outs if f.state in ("sending", "repairing"))
                                                    / max(1, sum(1 for f in outs if f.state in ("sending", "repairing"))))
                        if any(f.state in ("sending", "repairing") for f in outs) else NAN}
        recorder.add_source("files", fstats)
    for t in tunnels:
        if t is None:
            continue
        name = "video" if getattr(t, "stream_id", 0) == 0 else "audio"
        recorder.add_source(name, lambda t=t: {
            "in_total": t.tx_datagrams, "out_total": t.rx_datagrams, "lost_total": t.rx_lost,
            "in_kbytes_total": t.tx_bytes / 1e3, "out_kbytes_total": t.rx_bytes / 1e3,
            "loss_pct": 100.0 * t.rx_lost / max(1, t.rx_lost + t.rx_datagrams), "dropped_total": t.dropped})
