"""matplotlib canvases for the node window (Qt5Agg, no pyplot)."""
from __future__ import annotations

import math
import warnings
from typing import Dict, Optional, Sequence

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PyQt5 import QtCore

from . import theme

warnings.filterwarnings("ignore", message="Tight layout not applied")
theme.apply_matplotlib()


class FastCanvas(FigureCanvasQTAgg):
    """Qt canvas for live data that stays responsive.

    A full matplotlib redraw re-measures every title, tick label and legend. In the running app (the simulated
    boards' DSP threads share Python with the window) that takes 0.3 s for the link view and 2.5 s for the twelve
    metrics panels, and the window refreshes 4 times a second, so the event loop was drawing almost all the time
    and every click waited. This canvas
      - lays the figure out (tight_layout) once per resize instead of on every draw,
      - caches the static part (axes, ticks, labels, legends) and blits only the artists registered with
        animate() when request_render() is called, and
      - when an axis rescales or a title changes, redraws only that panel (and its twin axes), not the figure.
    A resize or a layout change falls back to one full redraw."""

    def __init__(self, fig: Figure):
        fig.set_tight_layout(False)
        super().__init__(fig)
        self._animated = []
        self._bg = None
        self._size = None
        self._ax_sigs = {}
        self._ax_boxes = {}
        self._layout_dirty = True
        self._render_timer = QtCore.QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.timeout.connect(self._render)

    def animate(self, *artists) -> None:
        """Artists that change between frames: drawn on top of the cached background, never into it."""
        for a in artists:
            a.set_animated(True)
            self._animated.append(a)

    def relayout(self) -> None:
        """Recompute the subplot layout at the next full draw (e.g. after tick labels or axis labels changed)."""
        self._layout_dirty = True
        self._bg = None

    def resizeEvent(self, event) -> None:
        self._layout_dirty = True
        self._bg = None
        super().resizeEvent(event)

    @staticmethod
    def _ax_sig(ax):
        return (ax.get_xlim(), ax.get_ylim(), ax.get_xscale(), ax.get_yscale(), ax.get_title(), ax.get_visible(),
                tuple(round(v, 4) for v in ax.get_position().bounds))

    def _size_sig(self):
        return tuple(round(v, 1) for v in self.figure.bbox.bounds)

    def _remember(self, axes, renderer) -> None:
        for ax in axes:
            self._ax_sigs[ax] = self._ax_sig(ax)
            try:
                self._ax_boxes[ax] = ax.get_tightbbox(renderer)
            except Exception:
                self._ax_boxes[ax] = None

    def draw(self) -> None:
        if self._layout_dirty:
            self._layout_dirty = False
            try:
                self.figure.tight_layout()
            except Exception:
                pass
        super().draw()
        if self._animated:
            r = self.get_renderer()
            self._bg = self.copy_from_bbox(self.figure.bbox)
            self._size = self._size_sig()
            self._ax_sigs, self._ax_boxes = {}, {}
            self._remember(self.figure.axes, r)
            self._draw_animated()

    def _draw_animated(self) -> None:
        for a in self._animated:
            if a.get_visible() and a.axes is not None:
                a.axes.draw_artist(a)

    def request_render(self) -> None:
        """Show the current state of the animated artists (coalesced: one render per event-loop pass)."""
        if not self._render_timer.isActive():
            self._render_timer.start(0)

    def _render(self) -> None:
        if not self.isVisible():
            return                   # the cached background stays valid; render when shown and updated again
        if self._bg is None or self._size != self._size_sig() or set(self._ax_sigs) != set(self.figure.axes):
            self.draw_idle()
            return
        changed = [ax for ax in self.figure.axes if self._ax_sigs.get(ax) != self._ax_sig(ax)]
        if changed and not self._redraw_axes(changed):
            self.draw_idle()
            return
        self.restore_region(self._bg)
        self._draw_animated()
        self.blit(self.figure.bbox)

    def _redraw_axes(self, changed) -> bool:
        """Repaint only the panels in `changed` (plus axes sharing their position, e.g. twinx) into the cached
        background. Returns False when that is not safe and a full redraw is needed."""
        from matplotlib.transforms import Bbox
        if any(self._ax_sigs[ax][6] != self._ax_sig(ax)[6] for ax in changed):
            return False                                     # an axes moved: layout changed
        pos = {ax: ax.get_position().bounds for ax in self.figure.axes}
        group = [ax for ax in self.figure.axes if any(np.allclose(pos[ax], pos[c]) for c in changed)]
        r = self.get_renderer()
        boxes = []
        for ax in group:
            old = self._ax_boxes.get(ax)
            if old is None:
                return False
            boxes += [old, ax.get_tightbbox(r)]
        region = Bbox.union(boxes).padded(3)
        others = [self._ax_boxes.get(ax) for ax in self.figure.axes if ax not in group]
        if any(b is not None and b.overlaps(region) for b in others):
            return False                                     # would paint over a neighbour: redraw everything
        self.restore_region(self._bg)
        patch = self.figure.patch
        clip_box, clip_on = patch.get_clip_box(), patch.get_clip_on()
        patch.set_clip_box(region)
        patch.set_clip_on(True)
        patch.draw(r)                                        # erase the panel's old area
        patch.set_clip_box(clip_box)
        patch.set_clip_on(clip_on)
        for ax in group:
            ax.draw(r)                                       # static parts only: animated artists are skipped
        self._bg = self.copy_from_bbox(self.figure.bbox)
        self._remember(group, r)
        return True


def _nice_step(span: float) -> float:
    raw = span / 5.0
    if not (raw > 0 and math.isfinite(raw)):
        return 1.0
    e = 10.0 ** math.floor(math.log10(raw))
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if raw <= m * e:
            return m * e
    return 10.0 * e


def settle_ylim(ax, lo: float, hi: float, min_span: float = 0.0, bottom: Optional[float] = None,
                top: Optional[float] = None) -> None:
    """Y limits that follow the data with hysteresis and land on round numbers.

    They widen as soon as the data (plus 10 %) leaves the current range and shrink only when the data fills less
    than 40 % of it, so the tick labels, and with them a full canvas redraw, change only now and then.
    Log axes work in decades. bottom/top clamp the result (e.g. a BER axis never above 1)."""
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return
    log = ax.get_yscale() == "log"
    if log:
        lo, hi = math.log10(max(lo, 1e-15)), math.log10(max(hi, 1e-15))
    if hi - lo < min_span:
        mid = 0.5 * (lo + hi)
        lo, hi = mid - 0.5 * min_span, mid + 0.5 * min_span
    span = hi - lo if hi > lo else abs(hi) * 0.2 + (0.5 if log else 1.0)
    need_lo, need_hi = lo - 0.1 * span, hi + 0.1 * span
    cur_lo, cur_hi = ax.get_ylim()
    if log:
        cur_lo, cur_hi = math.log10(max(cur_lo, 1e-15)), math.log10(max(cur_hi, 1e-15))
    if cur_lo <= need_lo and cur_hi >= need_hi and (cur_hi - cur_lo) * 0.4 <= (need_hi - need_lo):
        return
    if log:
        new_lo, new_hi = 10.0 ** math.floor(lo - 0.3), 10.0 ** math.ceil(hi + 0.3)
    else:
        pad = 0.25 * span
        step = _nice_step(span + 2 * pad)
        new_lo, new_hi = math.floor((lo - pad) / step) * step, math.ceil((hi + pad) / step) * step
    if bottom is not None:
        new_lo = max(new_lo, bottom)
    if top is not None:
        new_hi = min(new_hi, top)
    if new_hi > new_lo and (new_lo, new_hi) != tuple(ax.get_ylim()):
        ax.set_ylim(new_lo, new_hi)

BITS_COLOURS = {1: theme.CYAN, 2: theme.GREEN, 4: theme.AMBER, 6: theme.ACCENT}
DARK = "#222222"


def ideal_grid(bps: int) -> np.ndarray:
    """Every point of a unit-average-power BPSK / square-QAM constellation."""
    if bps <= 1:
        return np.array([-1.0, 1.0], dtype=np.complex64)
    m = 2 ** (bps // 2)
    lv = np.arange(-(m - 1), m, 2, dtype=float)
    pts = (lv[:, None] + 1j * lv[None, :]).ravel()
    return (pts / np.sqrt(np.mean(np.abs(pts) ** 2))).astype(np.complex64)


MOD_BPS = {0: 1, 1: 2, 2: 4, 3: 6}


def _dominant_bps(bpp: Optional[np.ndarray], modulation: int) -> int:
    if bpp is not None and len(bpp):
        vals, counts = np.unique(np.asarray(bpp), return_counts=True)
        return int(vals[np.argmax(counts)])
    return MOD_BPS.get(int(modulation), 2)


MAX_POINTS = 1500     # constellation points drawn per frame (more only costs drawing time)


class LinkCanvas(FastCanvas):
    """RX constellation | SNR per subcarrier (with the bit-loading table when one is active).

    The TX constellation and TX spectrum panels were removed: they show what was sent, not how the link is
    doing. The TX line under the constellation keeps the numbers that matter (modulation, clipping, PAPR)."""

    def __init__(self, parent=None):
        self.fig = Figure(figsize=(9, 4.6), dpi=90)
        super().__init__(self.fig)
        self.setParent(parent)
        self.ax_rx, self.ax_snr = self.fig.subplots(1, 2)
        ax = self.ax_rx
        ax.set_title("RX constellation (received, equalized)", fontsize=10)
        ax.set_xlim(-1.6, 1.6)
        ax.set_ylim(-1.6, 1.6)
        ax.set_aspect("equal", adjustable="box")
        ax.axhline(0, color=theme.BORDER, lw=0.8)
        ax.axvline(0, color=theme.BORDER, lw=0.8)
        ax.set_xlabel("I", fontsize=8)
        ax.set_ylabel("Q", fontsize=8)
        ax.tick_params(labelsize=7)
        # Line2D markers, one line per bits-per-symbol value: several times faster to draw than a scatter
        self.rx_lines = {b: ax.plot([], [], ".", ms=3.5, color=c, alpha=0.55)[0] for b, c in BITS_COLOURS.items()}
        (self.rx_grid,) = ax.plot([], [], "+", ms=8, mew=1.2, color="#ffffff")
        self.rx_text = ax.text(0.02, 0.98, "", transform=ax.transAxes, va="top", fontsize=8)
        self.tx_text = ax.text(0.02, 0.02, "", transform=ax.transAxes, va="bottom", fontsize=8, color=theme.MUTED)
        self.ax_snr.set_title("SNR per subcarrier (received)", fontsize=10)
        self.ax_snr.set_xlabel("frequency [MHz]", fontsize=8)
        self.ax_snr.set_ylabel("SNR [dB]", fontsize=8)
        self.ax_snr.tick_params(labelsize=7)
        self.ax_snr.set_ylim(-5, 40)
        self.ax_snr.grid(True)
        (self.snr_line,) = self.ax_snr.plot([], [], ".", ms=3.5, color=theme.CYAN, label="last frame")
        (self.snr_avg,) = self.ax_snr.plot([], [], "-", lw=1.8, color=theme.AMBER, label="average")
        self.ax_snr.legend(fontsize=7, loc="lower left")
        self.ax_bits = self.ax_snr.twinx()
        self.ax_bits.set_ylim(0, 7)
        self.ax_bits.set_ylabel("bits / subcarrier", fontsize=8)
        self.ax_bits.tick_params(labelsize=7)
        (self.bits_line,) = self.ax_bits.step([], [], where="mid", lw=1.2, color=theme.VIOLET, label="bit loading")
        self.ax_bits.set_visible(False)
        # after the legend exists: legend handles copy the 'animated' flag when they are created
        self.animate(*self.rx_lines.values(), self.rx_grid, self.rx_text, self.tx_text,
                     self.snr_line, self.snr_avg, self.bits_line)
        self._loading_key = None
        self._tx_key = None
        self._rx_key = None
        self._idle = None

    def update_loading(self, loading, data_k: Optional[np.ndarray], fs: float, n_fft: int, net_bps: float,
                       active: bool) -> None:
        """Bits per data subcarrier of the active table (purple steps, right axis), net rate in the title."""
        key = (None if loading is None else int(loading[0]), active, round(net_bps or 0, -3) if net_bps == net_bps else 0)
        if key == self._loading_key:
            return
        self._loading_key = key
        self.request_render()
        show = loading is not None and active
        if show != self.ax_bits.get_visible():
            self.ax_bits.set_visible(show)
            self.relayout()                      # the right-hand axis appears or goes: lay out again
        if not show:
            self.bits_line.set_data([], [])
            self.ax_snr.set_title("SNR per subcarrier (received)", fontsize=10)
            return
        bits = np.asarray(loading[1], dtype=float)
        k = data_k if data_k is not None and len(data_k) == len(bits) else np.arange(len(bits)) + 3
        self.bits_line.set_data(np.asarray(k) * fs / n_fft / 1e6, bits)
        rate = "" if not net_bps == net_bps else f", net {net_bps / 1e6:.2f} Mb/s"
        self.ax_snr.set_title(f"SNR + bit loading (table {int(loading[0])}, {int(bits.sum())} bits/symbol{rate})",
                              fontsize=9)

    def update_link(self, snap, fs: float, n_fft: int, modulation_names: Dict[int, str]) -> None:
        before = (self._tx_key, self._rx_key, self.tx_text.get_text(), self.rx_text.get_text())
        tx = snap.last_tx
        if tx is not None and getattr(tx, "points", None) is not None and len(tx.points):
            key = (getattr(tx, "seq", None), len(tx.points))
            if key != self._tx_key:
                self._tx_key = key
                self.tx_text.set_text(f"TX: {modulation_names.get(int(tx.modulation), tx.modulation)}  seq {tx.seq}   "
                                      f"clip {100 * float(getattr(tx, 'clip_fraction', 0)):.2f} %   "
                                      f"PAPR {float(getattr(tx, 'papr_db', float('nan'))):.1f} dB")
        else:
            self.tx_text.set_text("TX: off" if not snap.tx_enabled else "TX: idle (no frames yet)")
        rx = snap.last_rx
        if rx is not None and getattr(rx, "points", None) is not None:
            key = (rx.seq, getattr(rx, "start_index", 0))
            if key != self._rx_key:
                self._rx_key = key
                pts = np.asarray(rx.points)
                bpp = getattr(rx, "bits_per_point", None)
                if bpp is not None and len(bpp) != len(pts):
                    bpp = None
                dom = _dominant_bps(bpp, rx.modulation)
                if len(pts) > MAX_POINTS:
                    sel = np.linspace(0, len(pts) - 1, MAX_POINTS).astype(int)
                    pts = pts[sel]
                    bpp = None if bpp is None else np.asarray(bpp)[sel]
                mixed = bpp is not None and len(np.unique(bpp)) > 1
                for b, ln in self.rx_lines.items():
                    if mixed:
                        m = np.asarray(bpp) == b
                        ln.set_data(pts.real[m], pts.imag[m])
                    elif b == 1:                 # one colour (blue) when every subcarrier has the same modulation
                        ln.set_data(pts.real, pts.imag)
                    else:
                        ln.set_data([], [])
                grid = ideal_grid(dom)
                self.rx_grid.set_data(grid.real, grid.imag)
                ok = "CRC ok" if rx.ok else "CRC FAIL"
                self.rx_text.set_text(f"{modulation_names.get(int(rx.modulation), rx.modulation)}  seq {rx.seq}  {ok}\n"
                                      f"SNR {rx.snr_avg_db:.1f} dB   EVM {rx.evm_db:.1f} dB")
                if getattr(rx, "snr_db", None) is not None and len(rx.snr_db):
                    k = np.asarray(rx.subcarriers)
                    f = k * fs / n_fft / 1e6
                    self.snr_line.set_data(f, rx.snr_db)
                    xr = (0.0, fs / 2 / 1e6)
                    if tuple(self.ax_snr.get_xlim()) != xr:
                        self.ax_snr.set_xlim(*xr)
                    if snap.snr_ema_db is not None and len(snap.snr_ema_db) == len(k):
                        self.snr_avg.set_data(f, snap.snr_ema_db)
                    # at least -5..40 dB, in 5 dB steps, so the axis (and a panel redraw) rarely changes
                    top = 5.0 * math.ceil(max(40.0, float(np.nanmax(rx.snr_db)) + 5) / 5.0)
                    bot = 5.0 * math.floor(min(-5.0, float(np.nanmin(rx.snr_db)) - 3) / 5.0)
                    if (bot, top) != tuple(self.ax_snr.get_ylim()):
                        self.ax_snr.set_ylim(bot, top)
        elif not snap.rx_enabled:
            self.rx_text.set_text("receiver off")
        else:
            self.rx_text.set_text("waiting for frames")
        if (self._tx_key, self._rx_key, self.tx_text.get_text(), self.rx_text.get_text()) != before \
                or self._bg is None:
            self.request_render()


_SHORT = (("convolutional", "conv"), ("repetition-3", "rep-3"), ("Hamming(7,4)", "Ham(7,4)"),
          ("RS(255,223) + conv r=1/2", "RS+conv"), (" r=", " "))


def short_scheme(name: str, with_mod: bool) -> str:
    mod, _, fec = name.partition(" / ")
    for a, b in _SHORT:
        fec = fec.replace(a, b)
    return f"{mod} {fec}" if with_mod else fec


class FecCanvas(FastCanvas):
    """FEC lab: pre-FEC BER, post-FEC BER and FER per scheme (log scale)."""

    FLOOR = 1e-7

    def __init__(self, parent=None):
        self.fig = Figure(figsize=(7, 3.4), dpi=90)
        super().__init__(self.fig)
        self.setParent(parent)
        self.ax = self.fig.add_subplot(111)
        self._rows_key = None
        self._names = None

    def update_rows(self, rows: Sequence[dict]) -> None:
        key = tuple((r["name"], r.get("ber_pre"), r.get("ber_post"), r.get("fer"), r.get("bits_post")) for r in rows)
        if key == self._rows_key:
            return                      # nothing new: skip the (full) redraw
        self._rows_key = key
        names = tuple(r["name"] for r in rows)
        if names != self._names:        # new tick labels: lay the figure out again
            self._names = names
            self.relayout()
        ax = self.ax
        ax.clear()
        ax.set_yscale("log")
        ax.set_ylim(self.FLOOR / 2, 1.0)
        ax.set_ylabel("error rate", fontsize=8)
        ax.set_title("FEC lab: same channel, every code", fontsize=10)
        ax.grid(True, axis="y")
        ax.set_axisbelow(True)          # grid behind the bars
        ax.tick_params(labelsize=7)
        if not rows:
            ax.text(0.5, 0.5, "no BER-test frames received yet", ha="center", va="center", transform=ax.transAxes)
            self.draw_idle()
            return
        x = np.arange(len(rows))
        w = 0.27

        def val(v):
            return self.FLOOR if (v is None or math.isnan(v) or v <= 0) else v
        pre = [val(r["ber_pre"]) for r in rows]
        post = [val(r["ber_post"]) for r in rows]
        fer = [val(r["fer"]) for r in rows]
        ax.bar(x - w, pre, w, label="BER before FEC", color=theme.AMBER)
        ax.bar(x, post, w, label="BER after FEC", color=theme.GREEN)
        ax.bar(x + w, fer, w, label="frame error rate", color=theme.ACCENT)
        for i, r in enumerate(rows):
            if r["ber_post"] == 0 and r["bits_post"]:
                ax.text(x[i], self.FLOOR * 1.5, f"0 in\n{r['bits_post']:.0e}", ha="center", fontsize=6)
        ax.set_xticks(x)
        mods = {r["name"].split(" / ")[0] for r in rows}
        ax.set_xticklabels([short_scheme(r["name"], len(mods) > 1) for r in rows], fontsize=7, rotation=35,
                           ha="right")
        ax.legend(fontsize=7, loc="upper right")
        self.draw_idle()


class CaptureCanvas(FastCanvas):
    """Bring-up capture: raw ADC codes and their spectrum."""

    def __init__(self, parent=None):
        self.fig = Figure(figsize=(7, 4.5), dpi=90)
        super().__init__(self.fig)
        self.setParent(parent)
        self.ax_t, self.ax_f = self.fig.subplots(2, 1)

    def show_capture(self, codes: np.ndarray, fs: float) -> Dict[str, float]:
        x = np.asarray(codes, dtype=float)
        self.relayout()                 # axis labels come and go with clear(): lay out again (user-triggered)
        self.ax_t.clear()
        self.ax_f.clear()
        if len(x) < 16:
            self.ax_t.text(0.5, 0.5, "no samples (turn the receiver on)", ha="center", transform=self.ax_t.transAxes)
            self.draw_idle()
            return {}
        n_show = min(len(x), 2000)
        t = np.arange(n_show) / fs * 1e6
        self.ax_t.plot(t, x[:n_show], lw=0.7)
        self.ax_t.set_xlabel("time [us]", fontsize=8)
        self.ax_t.set_ylabel("ADC code", fontsize=8)
        self.ax_t.set_ylim(-20, 1043)
        self.ax_t.grid(True)
        self.ax_t.tick_params(labelsize=7)
        xs = x - x.mean()
        win = np.hanning(len(xs))
        spec = np.abs(np.fft.rfft(xs * win)) ** 2
        f = np.fft.rfftfreq(len(xs), 1 / fs)
        sdb = 10 * np.log10(spec / spec.max() + 1e-15)
        self.ax_f.plot(f / 1e6, sdb, lw=0.7, color=theme.GREEN)
        self.ax_f.set_xlabel("frequency [MHz]", fontsize=8)
        self.ax_f.set_ylabel("dB (rel. peak)", fontsize=8)
        self.ax_f.set_ylim(-100, 5)
        self.ax_f.grid(True)
        self.ax_f.tick_params(labelsize=7)
        self.draw_idle()
        return capture_stats(codes, fs)


def capture_stats(codes: np.ndarray, fs: float) -> Dict[str, float]:
    """Mean, RMS, clipping, strongest tone and its SNR (tone power / everything else above 20 kHz)."""
    x = np.asarray(codes, dtype=float)
    if len(x) < 16:
        return {}
    xs = x - x.mean()
    win = np.hanning(len(xs))
    spec = np.abs(np.fft.rfft(xs * win)) ** 2
    f = np.fft.rfftfreq(len(xs), 1 / fs)
    band = f > 20e3
    k = int(np.argmax(np.where(band, spec, 0)))
    lo, hi = max(0, k - 4), k + 5
    sig = spec[lo:hi].sum()
    noise = spec[band].sum() - sig
    return dict(mean=float(x.mean()), rms=float(xs.std()), min=float(x.min()), max=float(x.max()),
                clip=float(np.mean((x <= 0) | (x >= 1023))), peak_hz=float(f[k]),
                snr_db=float(10 * np.log10(sig / noise)) if noise > 0 else float("inf"))


# ---------------------------------------------------------------- live metrics
# The four panels that say whether the link works and whether this computer keeps up. Every other series
# (levels, light, sync, queues, USB events, media, files) is still recorded: see the "All values" page and the CSV.
SERIES_PANELS = [
    ("Error rates (per 0.25 s)", "log", [("ber_pre", "BER before FEC"), ("ber_post", "BER after FEC"), ("fer", "FER")]),
    ("SNR / EVM [dB]", "lin", [("snr_db", "SNR"), ("evm_db", "EVM")]),
    ("Rates [Mb/s]", "mbps", [("rx_goodput_bps", "RX goodput"), ("tx_goodput_bps", "TX goodput"),
                              ("net_rate_bps", "PHY net")]),
    ("Host DSP load [%] (100 % = real time) / latency [ms]", "lin", [("dsp_load_pct", "DSP load %"),
                                                                     ("latency_ms", "one-way latency ms")]),
]


class MetricsCanvas(FastCanvas):
    """Live time-series panels fed by a MetricsRecorder."""

    def __init__(self, parent=None):
        self.fig = Figure(figsize=(10, 5.6), dpi=85)
        super().__init__(self.fig)
        self.setParent(parent)
        self.axes = self.fig.subplots(2, 2).ravel()
        self.lines = []
        for ax, (title, scale, keys) in zip(self.axes, SERIES_PANELS):
            ax.set_title(title, fontsize=9)
            ax.tick_params(labelsize=7)
            ax.grid(True)
            if scale == "log":
                ax.set_yscale("log")
            ls = []
            for key, label in keys:
                (ln,) = ax.plot([], [], lw=1.2, label=label)
                ls.append((key, ln))
            ax.legend(fontsize=7, loc="upper left", ncol=3)
            self.lines.append((ax, scale, ls))
            ax.set_xlim(-60.0, 0.0)
        for ax in self.axes[:-2]:                 # shared time axis: tick labels on the bottom row only
            ax.tick_params(labelbottom=False)
        for ax in self.axes[-2:]:
            ax.set_xlabel("seconds ago", fontsize=7)
        for _ax, _scale, ls in self.lines:    # after the legends (their handles copy the flag)
            self.animate(*(ln for _k, ln in ls))

    def update_from(self, rec, window_s: float = 60.0) -> None:
        for ax, scale, ls in self.lines:
            ys = []
            for key, ln in ls:
                t, v = rec.series(key, window_s)
                if scale == "mbps":
                    v = v / 1e6
                if scale == "log":
                    v = np.where(v > 0, v, np.nan)
                ln.set_data(t, v)
                ys.append(v[np.isfinite(v)])
            if tuple(ax.get_xlim()) != (-window_s, 0.0):
                ax.set_xlim(-window_s, 0.0)
            vals = np.concatenate(ys) if ys else np.zeros(0)
            if vals.size:
                lo, hi = float(vals.min()), float(vals.max())
                if scale == "log":
                    settle_ylim(ax, lo, hi, bottom=1e-9, top=1.0)
                else:
                    settle_ylim(ax, lo, hi)
        self.request_render()
