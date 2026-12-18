"""matplotlib canvases for the node window (Qt5Agg, no pyplot)."""
from __future__ import annotations

import math
import warnings
from typing import Dict, Optional, Sequence

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PyQt5 import QtCore

warnings.filterwarnings("ignore", message="Tight layout not applied")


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

BITS_COLOURS = {1: "#1f77b4", 2: "#2ca02c", 4: "#ff7f0e", 6: "#d62728"}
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


class LinkCanvas(FastCanvas):
    """TX ideal constellation | RX received constellation / per-subcarrier SNR | TX spectrum."""

    def __init__(self, parent=None):
        self.fig = Figure(figsize=(9, 7), dpi=90)
        super().__init__(self.fig)
        self.setParent(parent)
        a = self.fig.subplots(2, 2)
        self.ax_tx, self.ax_rx, self.ax_snr, self.ax_spec = a[0, 0], a[0, 1], a[1, 0], a[1, 1]
        for ax, title in ((self.ax_tx, "TX constellation (ideal points sent)"),
                          (self.ax_rx, "RX constellation (received, equalized)")):
            ax.set_title(title, fontsize=10)
            ax.set_xlim(-1.6, 1.6)
            ax.set_ylim(-1.6, 1.6)
            ax.set_aspect("equal")
            ax.axhline(0, color="#bbbbbb", lw=0.6)
            ax.axvline(0, color="#bbbbbb", lw=0.6)
            ax.set_xlabel("I", fontsize=8)
            ax.set_ylabel("Q", fontsize=8)
            ax.tick_params(labelsize=7)
        self.tx_grid = self.ax_tx.scatter([], [], s=70, facecolors="none", edgecolors="#999999", lw=0.8)
        self.tx_pts = self.ax_tx.scatter([], [], s=14, c="#1f77b4")
        self.rx_pts = self.ax_rx.scatter([], [], s=4, c="#1f77b4", alpha=0.35)
        self.rx_grid = self.ax_rx.scatter([], [], s=40, marker="+", c="#d62728", lw=1.0)
        self.tx_text = self.ax_tx.text(0.02, 0.98, "", transform=self.ax_tx.transAxes, va="top", fontsize=8)
        self.rx_text = self.ax_rx.text(0.02, 0.98, "", transform=self.ax_rx.transAxes, va="top", fontsize=8)
        self.ax_snr.set_title("SNR per subcarrier (received)", fontsize=10)
        self.ax_snr.set_xlabel("frequency [MHz]", fontsize=8)
        self.ax_snr.set_ylabel("SNR [dB]", fontsize=8)
        self.ax_snr.tick_params(labelsize=7)
        self.ax_snr.set_ylim(-5, 40)
        self.ax_snr.grid(True, alpha=0.3)
        (self.snr_line,) = self.ax_snr.plot([], [], ".", ms=3, color="#1f77b4", label="last frame")
        (self.snr_avg,) = self.ax_snr.plot([], [], "-", lw=1.5, color="#ff7f0e", label="average")
        self.ax_snr.legend(fontsize=7, loc="lower left")
        self.ax_spec.set_title("TX spectrum (per subcarrier)", fontsize=10)
        self.ax_spec.set_xlabel("frequency [MHz]", fontsize=8)
        self.ax_spec.set_ylabel("power [dB]", fontsize=8)
        self.ax_spec.tick_params(labelsize=7)
        self.ax_spec.grid(True, alpha=0.3)
        (self.spec_line,) = self.ax_spec.plot([], [], "-", lw=1.2, color="#2ca02c", label="TX power")
        self.ax_bits = self.ax_spec.twinx()
        self.ax_bits.set_ylim(0, 7)
        self.ax_bits.set_ylabel("bits / subcarrier", fontsize=8)
        self.ax_bits.tick_params(labelsize=7)
        (self.bits_line,) = self.ax_bits.step([], [], where="mid", lw=1.2, color="#9467bd", label="bit loading")
        # after the legend exists: legend handles copy the 'animated' flag when they are created
        self.animate(self.tx_grid, self.tx_pts, self.rx_pts, self.rx_grid, self.tx_text, self.rx_text,
                     self.snr_line, self.snr_avg, self.spec_line, self.bits_line)
        self._loading_key = None
        self._tx_key = None
        self._rx_key = None
        self._idle_mod = None

    def update_loading(self, loading, data_k: Optional[np.ndarray], fs: float, n_fft: int, net_bps: float,
                       active: bool) -> None:
        """Bits per data subcarrier of the active table (purple steps), net rate in the title."""
        key = (None if loading is None else int(loading[0]), active, round(net_bps or 0, -3) if net_bps == net_bps else 0)
        if key == self._loading_key:
            return
        self._loading_key = key
        self.request_render()
        if loading is None or not active:
            self.bits_line.set_data([], [])
            self.ax_spec.set_title("TX spectrum (per subcarrier)", fontsize=10)
            return
        bits = np.asarray(loading[1], dtype=float)
        k = data_k if data_k is not None and len(data_k) == len(bits) else np.arange(len(bits)) + 3
        self.bits_line.set_data(np.asarray(k) * fs / n_fft / 1e6, bits)
        self.ax_spec.set_xlim(0, fs / 2 / 1e6)
        rate = "" if not net_bps == net_bps else f", net {net_bps / 1e6:.2f} Mb/s"
        self.ax_spec.set_title(f"TX spectrum + bit loading (table {int(loading[0])}, {int(bits.sum())} bits/symbol{rate})",
                               fontsize=9)

    def update_link(self, snap, fs: float, n_fft: int, modulation_names: Dict[int, str]) -> None:
        before = (self._tx_key, self._rx_key, self._idle_mod, self.tx_text.get_text(), self.rx_text.get_text())
        tx = snap.last_tx
        mod = snap.tx_mode[0]
        if tx is not None and getattr(tx, "points", None) is not None and len(tx.points):
            key = (getattr(tx, "seq", None), len(tx.points))
            if key != self._tx_key:
                self._tx_key = key
                bpp = getattr(tx, "bits_per_point", None)
                pts = np.asarray(tx.points)
                self.tx_pts.set_offsets(np.c_[pts.real, pts.imag])
                if bpp is not None and len(bpp) == len(pts):
                    self.tx_pts.set_color([BITS_COLOURS.get(int(b), "#1f77b4") for b in bpp])
                bps = _dominant_bps(bpp, tx.modulation)
                grid = ideal_grid(bps)
                self.tx_grid.set_offsets(np.c_[grid.real, grid.imag])
                self.tx_text.set_text(f"{modulation_names.get(int(tx.modulation), tx.modulation)}  seq {tx.seq}\n"
                                      f"clip {100 * float(getattr(tx, 'clip_fraction', 0)):.2f} %   "
                                      f"PAPR {float(getattr(tx, 'papr_db', float('nan'))):.1f} dB")
                spec = getattr(tx, "spectrum_db", None)
                if spec is not None and len(spec):
                    k = np.arange(len(spec)) + (snap.subcarriers[0] if snap.subcarriers is not None else 3)
                    f = k * fs / n_fft / 1e6
                    self.spec_line.set_data(f, spec)
                    self.ax_spec.set_xlim(0, fs / 2 / 1e6)
                    settle_ylim(self.ax_spec, float(np.min(spec)), float(np.max(spec)), min_span=10.0)
        else:
            self._idle_mod = mod
            grid = ideal_grid(MOD_BPS.get(mod, 2))
            self.tx_grid.set_offsets(np.c_[grid.real, grid.imag])
            self.tx_text.set_text("not transmitting" if not snap.tx_enabled else "idle (no frames yet)")
        rx = snap.last_rx
        if rx is not None and getattr(rx, "points", None) is not None:
            key = (rx.seq, getattr(rx, "start_index", 0))
            if key != self._rx_key:
                self._rx_key = key
                pts = np.asarray(rx.points)
                self.rx_pts.set_offsets(np.c_[pts.real, pts.imag] if len(pts) else np.zeros((0, 2)))
                bpp = getattr(rx, "bits_per_point", None)
                if bpp is not None and len(bpp) == len(pts) and len(np.unique(bpp)) > 1:
                    self.rx_pts.set_color([BITS_COLOURS.get(int(b), "#1f77b4") for b in bpp])
                else:
                    self.rx_pts.set_color("#1f77b4")
                grid = ideal_grid(_dominant_bps(bpp, rx.modulation))
                self.rx_grid.set_offsets(np.c_[grid.real, grid.imag])
                ok = "CRC ok" if rx.ok else "CRC FAIL"
                self.rx_text.set_text(f"{modulation_names.get(int(rx.modulation), rx.modulation)}  seq {rx.seq}  {ok}\n"
                                      f"SNR {rx.snr_avg_db:.1f} dB   EVM {rx.evm_db:.1f} dB")
                if getattr(rx, "snr_db", None) is not None and len(rx.snr_db):
                    k = np.asarray(rx.subcarriers)
                    f = k * fs / n_fft / 1e6
                    self.snr_line.set_data(f, rx.snr_db)
                    self.ax_snr.set_xlim(0, fs / 2 / 1e6)
                    if snap.snr_ema_db is not None and len(snap.snr_ema_db) == len(k):
                        self.snr_avg.set_data(f, snap.snr_ema_db)
                    # at least -5..40 dB, in 5 dB steps, so the axis (and a full redraw) rarely changes
                    top = 5.0 * math.ceil(max(40.0, float(np.nanmax(rx.snr_db)) + 5) / 5.0)
                    bot = 5.0 * math.floor(min(-5.0, float(np.nanmin(rx.snr_db)) - 3) / 5.0)
                    if (bot, top) != tuple(self.ax_snr.get_ylim()):
                        self.ax_snr.set_ylim(bot, top)
        elif not snap.rx_enabled:
            self.rx_text.set_text("receiver off")
        else:
            self.rx_text.set_text("waiting for frames")
        if (self._tx_key, self._rx_key, self._idle_mod, self.tx_text.get_text(),
                self.rx_text.get_text()) != before or self._bg is None:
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
        ax.grid(True, axis="y", alpha=0.3)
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
        ax.bar(x - w, pre, w, label="BER before FEC", color="#ff7f0e")
        ax.bar(x, post, w, label="BER after FEC", color="#2ca02c")
        ax.bar(x + w, fer, w, label="frame error rate", color="#d62728")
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
        self.ax_t.grid(True, alpha=0.3)
        self.ax_t.tick_params(labelsize=7)
        xs = x - x.mean()
        win = np.hanning(len(xs))
        spec = np.abs(np.fft.rfft(xs * win)) ** 2
        f = np.fft.rfftfreq(len(xs), 1 / fs)
        sdb = 10 * np.log10(spec / spec.max() + 1e-15)
        self.ax_f.plot(f / 1e6, sdb, lw=0.7, color="#2ca02c")
        self.ax_f.set_xlabel("frequency [MHz]", fontsize=8)
        self.ax_f.set_ylabel("dB (rel. peak)", fontsize=8)
        self.ax_f.set_ylim(-100, 5)
        self.ax_f.grid(True, alpha=0.3)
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
SERIES_PANELS = [
    ("Error rates (per 0.25 s)", "log", [("ber_pre", "BER before FEC"), ("ber_post", "BER after FEC"), ("fer", "FER")]),
    ("SNR / EVM [dB]", "lin", [("snr_db", "SNR"), ("evm_db", "EVM"), ("header_snr_db", "header SNR")]),
    ("Rates [Mb/s]", "mbps", [("rx_goodput_bps", "RX goodput"), ("tx_goodput_bps", "TX goodput"),
                              ("phy_rate_bps", "PHY raw"), ("net_rate_bps", "PHY net")]),
    ("Frames per second", "lin", [("frames_ok_s", "ok"), ("frames_crc_s", "CRC fail"), ("frames_hdr_s", "header fail"),
                                  ("frames_lost_s", "lost")]),
    ("RX level [dBFS] / clipping [%]", "lin", [("rx_level_dbfs", "level"), ("clip_pct", "clip %"),
                                               ("peak_to_rms_db", "peak/RMS dB")]),
    ("Received light [uA] / DC [codes]", "lin", [("light_ua", "PD_DC uA"), ("dc_offset", "DC offset")]),
    ("Sync", "lin", [("sfo_ppm", "SFO ppm"), ("timing_offset", "timing [samples]"), ("sync_metric", "sync metric")]),
    ("Host DSP [%] (100 % = real time)", "lin", [("dsp_load_pct", "load (wall)"), ("dsp_cpu_pct", "CPU"),
                                                 ("decode_ms", "decode ms/frame")]),
    ("Latency / queues [ms]", "lin", [("latency_ms", "one-way est."), ("tx_latency_ms", "TX path"),
                                      ("rx_latency_ms", "RX path"), ("tx_queue_ms", "TX queue"),
                                      ("rx_queue_ms", "RX queue")]),
    ("USB / capture events per s", "lin", [("underruns_s", "TX underruns"), ("rx_drops_s", "RX drops"),
                                           ("dcmi_ovr_s", "DCMI overruns"), ("gaps_s", "gaps"), ("dma_err_s", "DMA err")]),
    ("Media datagrams per s / loss %", "lin", [("video_in_s", "video in"), ("video_out_s", "video out"),
                                              ("video_loss_pct", "video loss %"), ("audio_in_s", "audio in"),
                                              ("audio_out_s", "audio out"), ("audio_loss_pct", "audio loss %")]),
    ("Chat / files", "lin", [("files_rx_chunks_s", "file chunks rx/s"), ("files_tx_chunks_s", "file chunks tx/s"),
                             ("files_rx_progress_pct", "rx progress %"), ("chat_received_s", "chat msgs/s")]),
]


class MetricsCanvas(FastCanvas):
    """Twelve live time-series panels fed by a MetricsRecorder."""

    def __init__(self, parent=None):
        self.fig = Figure(figsize=(10, 8.5), dpi=80)
        super().__init__(self.fig)
        self.setParent(parent)
        self.axes = self.fig.subplots(4, 3).ravel()
        self.lines = []
        for ax, (title, scale, keys) in zip(self.axes, SERIES_PANELS):
            ax.set_title(title, fontsize=8)
            ax.tick_params(labelsize=6)
            ax.grid(True, alpha=0.3)
            if scale == "log":
                ax.set_yscale("log")
            ls = []
            for key, label in keys:
                (ln,) = ax.plot([], [], lw=1.1, label=label)
                ls.append((key, ln))
            ax.legend(fontsize=5.5, loc="upper left", ncol=2)
            self.lines.append((ax, scale, ls))
            ax.set_xlim(-60.0, 0.0)
        for ax in self.axes[:-3]:                 # shared time axis: tick labels on the bottom row only
            ax.tick_params(labelbottom=False)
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


class ChannelCanvas(FastCanvas):
    """Per-subcarrier view of the last received frame: |H|, phase, noise, SNR and EVM."""

    def __init__(self, parent=None):
        self.fig = Figure(figsize=(10, 7), dpi=80)
        super().__init__(self.fig)
        self.setParent(parent)
        a = self.fig.subplots(2, 2)
        self.ax_h, self.ax_p, self.ax_n, self.ax_s = a[0, 0], a[0, 1], a[1, 0], a[1, 1]
        for ax, title, yl in ((self.ax_h, "Channel response |H|", "dB"), (self.ax_p, "Channel phase", "rad"),
                              (self.ax_n, "Noise per subcarrier", "dB"), (self.ax_s, "SNR and EVM per subcarrier", "dB")):
            ax.set_title(title, fontsize=9)
            ax.set_xlabel("frequency [MHz]", fontsize=7)
            ax.set_ylabel(yl, fontsize=7)
            ax.tick_params(labelsize=7)
            ax.grid(True, alpha=0.3)
        (self.l_h,) = self.ax_h.plot([], [], "-", lw=1.2)
        (self.l_p,) = self.ax_p.plot([], [], ".", ms=3)
        (self.l_n,) = self.ax_n.plot([], [], "-", lw=1.2, color="#d62728")
        (self.l_snr,) = self.ax_s.plot([], [], "-", lw=1.2, label="SNR")
        (self.l_evm,) = self.ax_s.plot([], [], "-", lw=1.2, label="EVM")
        self.ax_s.legend(fontsize=7)
        self.notes = [ax.text(0.5, 0.5, "", ha="center", va="center", transform=ax.transAxes, fontsize=8, color="#888")
                      for ax in (self.ax_h, self.ax_p, self.ax_n, self.ax_s)]
        self.animate(self.l_h, self.l_p, self.l_n, self.l_snr, self.l_evm, *self.notes)
        self._key = None

    @staticmethod
    def _set(ax, line, note, f, y, unwrap=False) -> None:
        if y is None or f is None or len(np.asarray(y)) != len(f):
            line.set_data([], [])
            note.set_text("not reported by the PHY" if y is None else "")
            return
        y = np.asarray(y, dtype=float)
        if unwrap:
            y = np.unwrap(y)
        note.set_text("")
        line.set_data(f, y)
        ok = np.isfinite(y)
        if ok.any():
            settle_ylim(ax, float(np.min(y[ok])), float(np.max(y[ok])), min_span=1.0)
        xr = (0.0, float(np.max(f)) * 1.05 if len(f) else 1.0)
        if tuple(ax.get_xlim()) != xr:
            ax.set_xlim(*xr)

    def update_frame(self, rx, fs: float, n_fft: int) -> None:
        if rx is None:
            for n in self.notes:
                n.set_text("no frame received yet")
            self.request_render()
            return
        key = (rx.seq, getattr(rx, "start_index", 0))
        if key == self._key:
            return
        self._key = key
        f = np.asarray(getattr(rx, "subcarriers", [])) * fs / n_fft / 1e6
        self._set(self.ax_h, self.l_h, self.notes[0], f, getattr(rx, "channel_db", None))
        self._set(self.ax_p, self.l_p, self.notes[1], f, getattr(rx, "channel_phase", None), unwrap=True)
        self._set(self.ax_n, self.l_n, self.notes[2], f, getattr(rx, "noise_db", None))
        self._set(self.ax_s, self.l_snr, self.notes[3], f, getattr(rx, "snr_db", None))
        evm = getattr(rx, "evm_per_sc_db", None)
        if evm is not None and len(np.asarray(evm)) == len(f):
            self.l_evm.set_data(f, np.asarray(evm, dtype=float))
            ys = np.concatenate([np.asarray(rx.snr_db, float), np.asarray(evm, float)])
            ys = ys[np.isfinite(ys)]
            if ys.size:
                settle_ylim(self.ax_s, float(ys.min()), float(ys.max()), min_span=6.0)
        else:
            self.l_evm.set_data([], [])
        self.request_render()
