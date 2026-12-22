"""The node window: one per board (or simulated board)."""
from __future__ import annotations

import math
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets

from .. import protocol as P
from ..apps import bertest, media
from ..apps.chat import ChatApp, ChatMessage
from ..apps.files import FileApp, is_image
from ..apps.tunnel import STREAM_AUDIO, STREAM_VIDEO, UdpTunnel
from ..link.metrics import COUNTERS, METRICS, MetricsRecorder, app_sources
from ..link.phyapi import fec_name, scheme_name
from . import theme
from .plots import CaptureCanvas, FecCanvas, LinkCanvas, MetricsCanvas

RATES_MSPS = ["5.0", "6.0", "8.0", "10.0", "12.0", "15.0", "20.0"]
TAB_NAMES = ["link", "metrics", "chat", "files", "media", "feclab", "bringup", "log"]


def _fmt_rate(bps: float) -> str:
    if bps is None or bps != bps:
        return "-"
    if bps >= 1e6:
        return f"{bps / 1e6:.2f} Mb/s"
    return f"{bps / 1e3:.0f} kb/s"


def _fmt_ber(x) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "-"
    return "0" if x == 0 else f"{x:.2e}"


def _fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return str(n)



def _no_width_push(label: "QtWidgets.QLabel") -> None:
    """A label whose text changes length every refresh must not set the window's minimum width: Qt would widen
    the window, every chart would be resized and redrawn in full (seconds with the simulator running)."""
    label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
    label.setMinimumWidth(0)

def _tilde(path) -> str:
    """'~/Downloads/...' instead of the full home folder path."""
    try:
        return "~/" + str(Path(path).relative_to(Path.home()))
    except ValueError:
        return str(path)


class PhotoLabel(QtWidgets.QLabel):
    """Shows a whole photo scaled to the label, and rescales it when the label is resized: a photo can arrive
    while its tab is hidden, before the label has its real size."""

    _photo: Optional["QtGui.QPixmap"] = None

    def set_photo(self, pix: "QtGui.QPixmap") -> None:
        self._photo = pix
        self._fit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        if self._photo is not None:
            r = self.devicePixelRatioF()
            pix = self._photo.scaled(self.size() * r, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
            pix.setDevicePixelRatio(r)
            self.setPixmap(pix)


def _scrollable(page: "QtWidgets.QWidget") -> "QtWidgets.QScrollArea":
    """A tall page scrolls on a short screen instead of setting the window's minimum height."""
    area = QtWidgets.QScrollArea()
    area.setWidget(page)
    area.setWidgetResizable(True)
    area.setFrameShape(QtWidgets.QFrame.NoFrame)
    return area


AUTO_PRESET = "auto (follows the SNR)"
REFRESH_MS = 100     # display refresh; a chart is repainted only when its data changed


class NodeWindow(QtWidgets.QMainWindow):
    def __init__(self, node, title: Optional[str] = None, port_base: int = 5600, out_dir: Optional[str] = None,
                 sim_medium=None, parent=None):
        super().__init__(parent)
        self.node = node
        self.phy = node.phy
        self.sim = sim_medium
        self.setWindowTitle(title or f"OFDM-VLC node {node.name}")
        self.events: "queue.Queue" = queue.Queue()
        self.chat = ChatApp(node)
        self.chat.on_message(lambda m: self.events.put(("chat", m)))
        self.files = FileApp(node, out_dir=out_dir)
        self.files.on_complete(lambda f: self.events.put(("file_done", f)))
        self.metrics = MetricsRecorder(node, period_s=0.25).start()
        app_sources(self.metrics, chat=self.chat, files=self.files)
        self._last_metrics_draw = 0.0
        self.ports = dict(video_in=port_base, video_out=port_base + 1, audio_in=port_base + 2,
                          audio_out=port_base + 3)
        self.video_tunnel: Optional[UdpTunnel] = None
        self.audio_tunnel: Optional[UdpTunnel] = None
        self.procs: Dict[str, media.MediaProcess] = {}
        self._log_n = 0
        self._last_fec_draw = 0.0
        self._last_slow = 0.0
        self._waterfall_proc = None
        self._preview_path: Optional[Path] = None
        self._devices_loaded = False
        n_fft = getattr(node.cfg, "n_fft", 256)
        self.n_fft = int(n_fft)

        central = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(central)
        lay.setContentsMargins(10, 8, 10, 4)
        lay.setSpacing(10)
        side = self._build_side()
        side.setFixedWidth(330)
        scroll = QtWidgets.QScrollArea()          # on a short screen the panel scrolls instead of growing the window
        scroll.setWidget(side)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(330 + self.style().pixelMetric(QtWidgets.QStyle.PM_ScrollBarExtent) + 4)
        lay.addWidget(scroll)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self._build_link_tab(), "Link")
        self.tabs.addTab(self._build_metrics_tab(), "Metrics")
        self.tabs.addTab(self._build_chat_tab(), "Chat")
        self.tabs.addTab(self._build_files_tab(), "Files && photos")
        self.tabs.addTab(_scrollable(self._build_media_tab()), "Audio && video")
        self.tabs.addTab(_scrollable(self._build_fec_tab()), "FEC lab")
        self.tabs.addTab(_scrollable(self._build_bringup_tab()), "Bring-up")
        self.tabs.addTab(self._build_log_tab(), "Log")
        self.tabs.currentChanged.connect(lambda _i: self.refresh(force=True))
        right = QtWidgets.QVBoxLayout()
        right.addWidget(self.tabs, 1)
        right.addWidget(self._build_link_stats())
        lay.addLayout(right, 1)
        self.setCentralWidget(central)
        self._fit_to_screen()
        self.status_lbl = QtWidgets.QLabel("")
        _no_width_push(self.status_lbl)
        self.statusBar().addWidget(self.status_lbl, 1)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(REFRESH_MS)
        self._sync_tx_controls()
        self._sync_loading_combo()

    # ================================================================ side panel
    def _build_side(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)

        g = QtWidgets.QGroupBox("Board")
        f = QtWidgets.QFormLayout(g)
        self.lbl_board = QtWidgets.QLabel("-")
        self.lbl_board.setWordWrap(True)
        f.addRow("Board", self.lbl_board)
        row = QtWidgets.QHBoxLayout()
        self.cmb_rate = QtWidgets.QComboBox()
        self.cmb_rate.setEditable(True)
        self.cmb_rate.addItems(RATES_MSPS)
        self.cmb_rate.setCurrentText(f"{self.node.fs / 1e6:.1f}")
        btn = QtWidgets.QPushButton("Set")
        btn.clicked.connect(self._on_rate)
        row.addWidget(self.cmb_rate)
        row.addWidget(QtWidgets.QLabel("MSPS"))
        row.addWidget(btn)
        f.addRow("Sample rate", row)
        self.lbl_power = QtWidgets.QLabel("-")
        f.addRow("USB power", self.lbl_power)
        self.bar_light = QtWidgets.QProgressBar()
        self.bar_light.setRange(0, 1000)
        self.bar_light.setTextVisible(True)
        self.bar_light.setFormat("-")
        f.addRow("Light (aim)", self.bar_light)
        self.lbl_signal = QtWidgets.QLabel("-")
        f.addRow("RX signal", self.lbl_signal)
        if self.sim is not None:
            self._build_sim_controls(f)
        v.addWidget(g)

        g = QtWidgets.QGroupBox("Transmit")
        f = QtWidgets.QFormLayout(g)
        self.chk_tx = QtWidgets.QCheckBox("Transmitter on")
        self.chk_tx.toggled.connect(self._on_tx_toggle)
        f.addRow(self.chk_tx)
        self.cmb_preset = QtWidgets.QComboBox()
        self.cmb_preset.addItem("(custom)")
        self.cmb_preset.addItem(AUTO_PRESET)
        self.cmb_preset.setToolTip("auto: modulation and code follow the far end's reported SNR and frame errors, like "
                                   "Wi-Fi's rate adaptation. Needs both directions on (duplex).")
        for name in (getattr(self.phy, "PRESETS", {}) or {}):
            self.cmb_preset.addItem(name)
        self.cmb_preset.currentTextChanged.connect(self._on_preset)
        f.addRow("Preset", self.cmb_preset)
        self.lbl_auto = QtWidgets.QLabel("")
        self.lbl_auto.setWordWrap(True)
        self.lbl_auto.setObjectName("minorName")
        self.lbl_auto.setVisible(False)
        self._auto_shown = False
        f.addRow(self.lbl_auto)
        self.cmb_mod = QtWidgets.QComboBox()
        for k, name in sorted(self.phy.MODULATIONS.items()):
            self.cmb_mod.addItem(str(name), k)
        f.addRow("Modulation", self.cmb_mod)
        self.cmb_fec = QtWidgets.QComboBox()
        for k in sorted(self.phy.FEC_SCHEMES):
            self.cmb_fec.addItem(fec_name(self.phy, k), k)
        f.addRow("FEC", self.cmb_fec)
        self.spn_bias = QtWidgets.QSpinBox()
        self.spn_bias.setRange(0, 255)
        self.spn_bias.setValue(int(self.node.cfg.bias_code))
        self.spn_rms = QtWidgets.QDoubleSpinBox()
        self.spn_rms.setRange(1.0, 90.0)
        self.spn_rms.setValue(float(self.node.cfg.rms_codes))
        lvl = QtWidgets.QHBoxLayout()
        lvl.addWidget(QtWidgets.QLabel("bias"))
        lvl.addWidget(self.spn_bias)
        lvl.addWidget(QtWidgets.QLabel("rms"))
        lvl.addWidget(self.spn_rms)
        f.addRow("DAC codes", lvl)
        btn = QtWidgets.QPushButton("Apply TX settings")
        btn.clicked.connect(self._on_apply_tx)
        btn.setObjectName("primary")
        f.addRow(btn)
        self.cmb_loading = QtWidgets.QComboBox()
        for label, mode in (("off (fixed modulation)", "off"), ("auto: far end's recommendation", "auto"),
                            ("auto: own measured SNR", "own"), ("from file...", "file")):
            self.cmb_loading.addItem(label, mode)
        self.cmb_loading.activated.connect(self._on_loading_mode)
        f.addRow("Bit loading", self.cmb_loading)
        self.lbl_loading = QtWidgets.QLabel("-")
        self.lbl_loading.setWordWrap(True)
        f.addRow("Table", self.lbl_loading)
        self.chk_ber = QtWidgets.QCheckBox("BER test frames (fill idle time)")
        self.chk_ber.toggled.connect(self._on_ber_toggle)
        f.addRow(self.chk_ber)
        self.chk_force = QtWidgets.QCheckBox("Allow TX below 1.5 A USB power")
        self.chk_force.toggled.connect(lambda on: setattr(self.node, "force_power", on))
        f.addRow(self.chk_force)
        v.addWidget(g)

        g = QtWidgets.QGroupBox("Receive")
        f = QtWidgets.QFormLayout(g)
        self.chk_rx = QtWidgets.QCheckBox("Receiver on")
        self.chk_rx.toggled.connect(self._on_rx_toggle)
        f.addRow(self.chk_rx)
        row = QtWidgets.QHBoxLayout()
        btn = QtWidgets.QPushButton("Reset statistics")
        btn.clicked.connect(self.node.reset_stats)
        row.addWidget(btn)
        btn = QtWidgets.QPushButton("Save measured SNR...")
        btn.setToolTip("Per-subcarrier SNR of the received light, for 'Bit loading: from file' on the transmitting "
                       "computer (one-way links)")
        btn.clicked.connect(self._on_save_snr)
        row.addWidget(btn)
        f.addRow(row)
        v.addWidget(g)

        v.addStretch(1)
        return w

    def _build_link_stats(self) -> QtWidgets.QWidget:
        """Live link numbers, always visible under the tabs: six headline tiles and a line of secondary values."""
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(6)
        self.stat = {}
        cards = QtWidgets.QHBoxLayout()
        cards.setSpacing(8)
        for key, caption in (("snr", "SNR / EVM"), ("ber_pre", "BER BEFORE FEC"), ("ber_post", "BER AFTER FEC"),
                             ("fer", "FRAME ERRORS"), ("phy", "PHY RAW / NET"), ("dsp", "DSP LOAD / LATENCY")):
            card = QtWidgets.QFrame()
            card.setObjectName("card")
            cv = QtWidgets.QVBoxLayout(card)
            cv.setContentsMargins(11, 8, 8, 9)
            cv.setSpacing(2)
            cap = QtWidgets.QLabel(caption)
            cap.setObjectName("cardCaption")
            val = QtWidgets.QLabel("-")
            val.setObjectName("cardValue")
            _no_width_push(val)                   # long values are clipped, never widen the window
            cv.addWidget(cap)
            cv.addWidget(val)
            self.stat[key] = val
            cards.addWidget(card, 1)
        v.addLayout(cards)
        rows = ((("frames", "Frames ok / bad / lost", 2), ("level", "RX level / clip", 2), ("sfo", "Clock offset", 1),
                 ("rates", "Payload TX / RX", 2)),
                (("usb", "Underruns / drops", 1), ("peer", "Far end", 3), ("far", "Far end hears us", 3)))
        minor = QtWidgets.QVBoxLayout()
        minor.setContentsMargins(4, 0, 4, 0)
        minor.setSpacing(3)
        for items in rows:
            h = QtWidgets.QHBoxLayout()
            h.setSpacing(8)
            for key, label, stretch in items:
                name = QtWidgets.QLabel(label)
                name.setObjectName("minorName")
                lab = QtWidgets.QLabel("-")
                lab.setObjectName("minorValue")
                _no_width_push(lab)               # long values are clipped, never widen the window
                self.stat[key] = lab
                h.addWidget(name)
                h.addWidget(lab, stretch)
            minor.addLayout(h)
        v.addLayout(minor)
        return w

    def _fit_to_screen(self) -> None:
        """Open at 1380 x 900 or, on a smaller screen, inside the area left by the menu bar and the Dock."""
        screen = QtWidgets.QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QtCore.QRect(0, 0, 1440, 900)
        if QtWidgets.QApplication.platformName() == "offscreen":      # headless screenshots: no real screen to fit
            avail = QtCore.QRect(0, 0, 1440, 960)
        title_bar = 32                            # the window frame is not part of resize()
        w = min(1380, avail.width() - 8)
        h = min(900, avail.height() - title_bar - 8)
        self.setMinimumSize(900, 520)
        self.resize(w, h)
        self.move(avail.x() + max(0, (avail.width() - w) // 2), avail.y())

    def _build_sim_controls(self, form: QtWidgets.QFormLayout) -> None:
        """Simulation only: live distance to the other board(s) and ambient light."""
        others = [b for b in self.sim.boards if b is not self.node.board]
        d0 = self.sim.distance(self.node.board, others[0]) if others else 1.0
        row = QtWidgets.QHBoxLayout()
        self.sld_dist = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_dist.setRange(10, 500)                 # cm
        self.sld_dist.setValue(int(round(d0 * 100)))
        self.spn_dist = QtWidgets.QDoubleSpinBox()
        self.spn_dist.setRange(0.10, 5.00)
        self.spn_dist.setSingleStep(0.05)
        self.spn_dist.setDecimals(2)
        self.spn_dist.setValue(d0)
        self.sld_dist.valueChanged.connect(lambda cm: self.spn_dist.setValue(cm / 100.0))
        self.spn_dist.valueChanged.connect(self._on_sim_distance)
        row.addWidget(self.sld_dist, 1)
        row.addWidget(self.spn_dist)
        row.addWidget(QtWidgets.QLabel("m"))
        form.addRow("Sim distance", row)
        row = QtWidgets.QHBoxLayout()
        self.spn_amb = QtWidgets.QDoubleSpinBox()
        self.spn_amb.setRange(0.0, 400.0)
        self.spn_amb.setSingleStep(1.0)
        self.spn_amb.setValue(float(getattr(self.node.board, "ambient_ua", 4.0)))
        self.spn_amb.valueChanged.connect(lambda ua: self.node.board.set_ambient(ua))
        row.addWidget(self.spn_amb)
        row.addWidget(QtWidgets.QLabel("uA ambient"))
        self.spn_speed = QtWidgets.QDoubleSpinBox()
        self.spn_speed.setRange(0.02, 1.0)
        self.spn_speed.setSingleStep(0.05)
        self.spn_speed.setValue(float(self.sim.speed))
        self.spn_speed.setToolTip("Simulated time / wall time. Lower it if the DSP load goes above 100 %: "
                                  "both ends and the channel model share this computer.")
        self.spn_speed.valueChanged.connect(lambda v: setattr(self.sim, "speed", float(v)))
        row.addStretch(1)
        form.addRow("Sim light", row)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.spn_speed)
        row.addWidget(QtWidgets.QLabel("x real time"))
        row.addStretch(1)
        form.addRow("Sim speed", row)

    def _on_sim_distance(self, d: float) -> None:
        self.sld_dist.blockSignals(True)
        self.sld_dist.setValue(int(round(d * 100)))
        self.sld_dist.blockSignals(False)
        for b in self.sim.boards:
            if b is not self.node.board:
                self.sim.set_distance(self.node.board, b, d)

    def _on_loading_mode(self, _index: int) -> None:
        mode = self.cmb_loading.currentData()
        src = None
        if mode == "file":
            src, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Bit-loading table or SNR table", "",
                                                           "Tables (*.csv *.txt *.npy);;All files (*)")
            if not src:
                self._sync_loading_combo()
                return
        if self._try(lambda: self.node.set_loading_mode(mode, src), "bit loading"):
            if mode != "off":
                self.statusBar().showMessage("Bit loading on: the modulation switches to 'bit-loaded' as soon as a "
                                             "table is available" + (" (needs the far end's reports: duplex)"
                                                                     if mode == "auto" else ""), 8000)
        self._sync_loading_combo()

    def _sync_loading_combo(self) -> None:
        i = self.cmb_loading.findData(self.node.loading_mode)
        if i >= 0:
            self.cmb_loading.setCurrentIndex(i)

    def _on_save_snr(self) -> None:
        default = str(Path.home() / f"ofdm_vlc_snr_{self.node.name}.csv")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save measured SNR", default, "CSV (*.csv)")
        if path:
            self._try(lambda: self.statusBar().showMessage(
                f"{self.node.save_snr_table(path)} subcarriers written to {path}", 8000), "save SNR")

    def _data_subcarriers(self) -> Optional[np.ndarray]:
        if not hasattr(self, "_data_k"):
            self._data_k = None
            try:
                self._data_k = np.asarray(self.phy.layout(self.node.cfg).data)
            except Exception:
                pass
        return self._data_k

    # ================================================================ tabs
    def _build_link_tab(self) -> QtWidgets.QWidget:
        self.link_canvas = LinkCanvas()
        return self.link_canvas

    def _build_metrics_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Window"))
        self.cmb_window = QtWidgets.QComboBox()
        for sec in ("30", "60", "120", "180"):
            self.cmb_window.addItem(f"{sec} s", float(sec))
        self.cmb_window.setCurrentIndex(1)
        row.addWidget(self.cmb_window)
        b = QtWidgets.QPushButton("Export CSV...")
        b.clicked.connect(self._on_export_csv)
        row.addWidget(b)
        b = QtWidgets.QPushButton("Clear history")
        b.clicked.connect(lambda: self.metrics.history.clear())
        row.addWidget(b)
        self.lbl_metrics = QtWidgets.QLabel("")
        _no_width_push(self.lbl_metrics)
        row.addWidget(self.lbl_metrics, 1)
        v.addLayout(row)
        self.metrics_tabs = QtWidgets.QTabWidget()
        self.metrics_canvas = MetricsCanvas()
        self.metrics_tabs.addTab(self.metrics_canvas, "Time series")
        self.tbl_counters = QtWidgets.QTableWidget(0, 3)
        self.tbl_counters.setHorizontalHeaderLabels(["Metric", "Value", "Unit"])
        self.tbl_counters.horizontalHeader().setStretchLastSection(True)
        self.metrics_tabs.addTab(self.tbl_counters, "All values")
        self.metrics_tabs.currentChanged.connect(lambda _i: self.refresh(force=True))
        v.addWidget(self.metrics_tabs, 1)
        return w

    def _on_export_csv(self) -> None:
        default = str(Path.home() / f"ofdm_vlc_metrics_{self.node.name}_{time.strftime('%Y%m%d_%H%M%S')}.csv")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export metrics", default, "CSV (*.csv)")
        if path:
            n = self.metrics.to_csv(path)
            self.statusBar().showMessage(f"{n} rows written to {path}", 8000)

    def _set_cell(self, i: int, j: int, text: str) -> None:
        """Update a counters-table cell in place (creating items every refresh is slow)."""
        item = self.tbl_counters.item(i, j)
        if item is None:
            self.tbl_counters.setItem(i, j, QtWidgets.QTableWidgetItem(text))
        elif item.text() != text:
            item.setText(text)

    def _refresh_metrics(self, snap) -> None:
        page = self.metrics_tabs.currentIndex()
        win = float(self.cmb_window.currentData() or 60.0)
        if page == 0:
            self.metrics_canvas.update_from(self.metrics, win)
        else:
            row = self.metrics.latest()
            keys = [k for k in METRICS] + list(COUNTERS) + list(self.metrics.app_keys)
            ds = {f"demod.{k}": v for k, v in snap.demod_stats.items()}
            self.tbl_counters.setRowCount(len(keys) + len(ds))
            for i, k in enumerate(keys):
                label, unit, _ = METRICS.get(k, (k.replace("_", " "), "", ""))
                val = row.get(k, float("nan"))
                txt = "-" if val is None or (isinstance(val, float) and math.isnan(val)) else (
                    (f"{val:.2e}" if (k.startswith("ber") or k == "fer") and val else f"{val:,.3f}".rstrip("0").rstrip(".")))
                for j, cell in enumerate((label, txt, unit)):
                    self._set_cell(i, j, cell)
            for i, (k, val) in enumerate(sorted(ds.items()), start=len(keys)):
                for j, cell in enumerate((k, f"{val:,.4g}", "")):
                    self._set_cell(i, j, cell)
        r = self.metrics.latest()
        if r:
            def g(k, fmt):
                x = r.get(k, float("nan"))
                return "-" if x is None or (isinstance(x, float) and math.isnan(x)) else fmt.format(x)
            self.lbl_metrics.setText(f"BER pre {g('ber_pre', '{:.1e}')}  post {g('ber_post', '{:.1e}')}  "
                                     f"FER {g('fer', '{:.1%}')}  SNR {g('snr_db', '{:.1f}')} dB  "
                                     f"goodput {g('rx_goodput_bps', '{:,.0f}')} b/s  DSP {g('dsp_load_pct', '{:.0f}')} %")

    def _build_chat_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Your name"))
        self.txt_name = QtWidgets.QLineEdit(self.node.name)
        self.txt_name.textChanged.connect(lambda t: setattr(self.chat, "name", t or self.node.name))
        top.addWidget(self.txt_name)
        top.addWidget(QtWidgets.QLabel("Repeats"))
        self.spn_repeat = QtWidgets.QSpinBox()
        self.spn_repeat.setRange(1, 10)
        self.spn_repeat.setValue(self.chat.repeats)
        self.spn_repeat.valueChanged.connect(lambda n: setattr(self.chat, "repeats", n))
        top.addWidget(self.spn_repeat)
        top.addStretch(1)
        v.addLayout(top)
        self.chat_view = QtWidgets.QTextBrowser()
        v.addWidget(self.chat_view, 1)
        row = QtWidgets.QHBoxLayout()
        self.txt_msg = QtWidgets.QLineEdit()
        self.txt_msg.setPlaceholderText("Type a message and press Enter")
        self.txt_msg.returnPressed.connect(self._on_chat_send)
        btn = QtWidgets.QPushButton("Send")
        btn.clicked.connect(self._on_chat_send)
        row.addWidget(self.txt_msg, 1)
        row.addWidget(btn)
        v.addLayout(row)
        note = QtWidgets.QLabel("Messages are sent several times (no acknowledgements on a one-way link); "
                                "the receiver drops the duplicates.")
        note.setWordWrap(True)
        v.addWidget(note)
        return w

    def _build_files_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        row = QtWidgets.QHBoxLayout()
        b1 = QtWidgets.QPushButton("Send file...")
        b1.clicked.connect(lambda: self._on_send_file(False))
        b2 = QtWidgets.QPushButton("Send photo...")
        b2.clicked.connect(lambda: self._on_send_file(True))
        row.addWidget(b1)
        row.addWidget(b2)
        row.addWidget(QtWidgets.QLabel("Rounds"))
        self.spn_rounds = QtWidgets.QSpinBox()
        self.spn_rounds.setRange(1, 50)
        self.spn_rounds.setValue(self.files.rounds)
        row.addWidget(self.spn_rounds)
        b3 = QtWidgets.QPushButton("Open received folder")
        b3.clicked.connect(self._on_open_folder)
        row.addWidget(b3)
        row.addStretch(1)
        v.addLayout(row)
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QtWidgets.QLabel("Sending"))
        self.tbl_out = QtWidgets.QTableWidget(0, 5)
        self.tbl_out.setHorizontalHeaderLabels(["File", "Size", "Chunks sent", "Progress", "State"])
        self.tbl_out.horizontalHeader().setStretchLastSection(True)
        lv.addWidget(self.tbl_out)
        lv.addWidget(QtWidgets.QLabel("Receiving"))
        self.tbl_in = QtWidgets.QTableWidget(0, 5)
        self.tbl_in.setHorizontalHeaderLabels(["File", "Size", "Progress", "State", "Saved as"])
        self.tbl_in.horizontalHeader().setStretchLastSection(True)
        self.tbl_in.cellClicked.connect(self._on_incoming_clicked)
        lv.addWidget(self.tbl_in)
        split.addWidget(left)
        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(QtWidgets.QLabel("Photo preview (last received image)"))
        self.preview = PhotoLabel("no image yet")
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.preview.setMinimumSize(320, 240)
        self.preview.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
        self.preview.setStyleSheet(f"background:{theme.BG};color:{theme.MUTED};")
        rv.addWidget(self.preview, 1)
        split.addWidget(right)
        split.setSizes([600, 420])
        v.addWidget(split, 1)
        note = QtWidgets.QLabel(f"Received files are checked against their SHA-256 and saved to {_tilde(self.files.out_dir)}. "
                                "One-way: the whole file is repeated 'Rounds' times. With both directions on, the "
                                "receiver asks for missing chunks only.")
        note.setWordWrap(True)
        v.addWidget(note)
        return w

    def _build_media_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        g = QtWidgets.QGroupBox("UDP ports on this computer")
        h = QtWidgets.QHBoxLayout(g)
        self.spn_ports = {}
        for key, label in (("video_in", "video in"), ("video_out", "video out"), ("audio_in", "audio in"),
                           ("audio_out", "audio out")):
            s = QtWidgets.QSpinBox()
            s.setRange(1024, 65535)
            s.setValue(self.ports[key])
            self.spn_ports[key] = s
            h.addWidget(QtWidgets.QLabel(label))
            h.addWidget(s)
        b = QtWidgets.QPushButton("Refresh camera/mic list")
        b.clicked.connect(self._load_devices)
        h.addWidget(b)
        v.addWidget(g)

        g = QtWidgets.QGroupBox("Send video (H.264 over UDP over light)")
        f = QtWidgets.QFormLayout(g)
        self.cmb_vsrc = QtWidgets.QComboBox()
        self.cmb_vsrc.addItem("Test pattern + tone (no camera)", ("test", None))
        self.cmb_vsrc.addItem("Video file...", ("file", None))
        f.addRow("Source", self.cmb_vsrc)
        hl = QtWidgets.QHBoxLayout()
        self.spn_vwidth = QtWidgets.QSpinBox()
        self.spn_vwidth.setRange(160, 1920)
        self.spn_vwidth.setValue(640)
        self.spn_vbr = QtWidgets.QSpinBox()
        self.spn_vbr.setRange(100, 20000)
        self.spn_vbr.setValue(1200)
        hl.addWidget(QtWidgets.QLabel("width"))
        hl.addWidget(self.spn_vwidth)
        hl.addWidget(QtWidgets.QLabel("kb/s"))
        hl.addWidget(self.spn_vbr)
        f.addRow("Encoding", hl)
        self.btn_vsend = QtWidgets.QPushButton("Start sending video")
        self.btn_vsend.clicked.connect(self._on_video_send)
        f.addRow(self.btn_vsend)
        self.lbl_vsend = QtWidgets.QLabel("-")
        self.lbl_vsend.setWordWrap(True)
        f.addRow(self.lbl_vsend)
        v.addWidget(g)

        g = QtWidgets.QGroupBox("Receive video")
        f = QtWidgets.QFormLayout(g)
        self.btn_vplay = QtWidgets.QPushButton("Start video player")
        self.btn_vplay.clicked.connect(self._on_video_play)
        f.addRow(self.btn_vplay)
        self.lbl_vplay = QtWidgets.QLabel("-")
        self.lbl_vplay.setWordWrap(True)
        f.addRow(self.lbl_vplay)
        v.addWidget(g)

        g = QtWidgets.QGroupBox("Audio")
        f = QtWidgets.QFormLayout(g)
        self.cmb_mic = QtWidgets.QComboBox()
        self.cmb_mic.addItem("Default microphone", "0")
        f.addRow("Microphone", self.cmb_mic)
        self.btn_asend = QtWidgets.QPushButton("Start sending microphone")
        self.btn_asend.clicked.connect(self._on_audio_send)
        self.btn_aplay = QtWidgets.QPushButton("Start audio player")
        self.btn_aplay.clicked.connect(self._on_audio_play)
        hl = QtWidgets.QHBoxLayout()
        hl.addWidget(self.btn_asend)
        hl.addWidget(self.btn_aplay)
        f.addRow(hl)
        self.lbl_audio = QtWidgets.QLabel("-")
        self.lbl_audio.setWordWrap(True)
        f.addRow(self.lbl_audio)
        v.addWidget(g)
        self.lbl_tunnels = QtWidgets.QLabel("Tunnels idle.")
        self.lbl_tunnels.setWordWrap(True)
        v.addWidget(self.lbl_tunnels)
        note = QtWidgets.QLabel("Video and audio use ffmpeg/ffplay: the sender encodes to MPEG-TS over UDP into "
                                "'video in'/'audio in'; the far computer's player listens on its 'video out'/"
                                "'audio out'. The first camera/microphone use asks macOS for permission.")
        note.setWordWrap(True)
        v.addWidget(note)
        v.addStretch(1)
        return w

    def _build_fec_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        g = QtWidgets.QGroupBox("Transmit: cycle BER-test frames through these codes (same channel for all)")
        gl = QtWidgets.QGridLayout(g)
        self.chk_lab_mod = {}
        col = 0
        for k, name in sorted(self.phy.MODULATIONS.items()):
            if k == 7:
                continue
            c = QtWidgets.QCheckBox(str(name))
            c.setChecked(k == 1)
            self.chk_lab_mod[k] = c
            gl.addWidget(c, 0, col)
            col += 1
        self.chk_lab_fec = {}
        for i, k in enumerate(sorted(self.phy.FEC_SCHEMES)):
            c = QtWidgets.QCheckBox(fec_name(self.phy, k))
            c.setChecked(True)
            self.chk_lab_fec[k] = c
            gl.addWidget(c, 1 + i // 4, i % 4)
        row = 2 + (len(self.chk_lab_fec) - 1) // 4
        gl.addWidget(QtWidgets.QLabel("payload bytes"), row, 0)
        self.spn_lab_len = QtWidgets.QSpinBox()
        self.spn_lab_len.setRange(64, 8192)
        self.spn_lab_len.setValue(1024)
        gl.addWidget(self.spn_lab_len, row, 1)
        b = QtWidgets.QPushButton("Start FEC lab")
        b.clicked.connect(self._on_lab_start)
        gl.addWidget(b, row, 2)
        b = QtWidgets.QPushButton("Stop")
        b.clicked.connect(lambda: (self.node.set_ber_test(False), self.chk_ber.setChecked(False)))
        gl.addWidget(b, row, 3)
        v.addWidget(g)

        g = QtWidgets.QGroupBox("Receive: decoder")
        h = QtWidgets.QHBoxLayout(g)
        self.chk_soft = QtWidgets.QCheckBox("Soft-decision decoding")
        self.chk_soft.setChecked(True)
        self.chk_soft.toggled.connect(lambda on: self.node.set_rx_options(soft_decisions=on))
        h.addWidget(self.chk_soft)
        h.addWidget(QtWidgets.QLabel("LDPC iterations"))
        self.spn_ldpc = QtWidgets.QSpinBox()
        self.spn_ldpc.setRange(1, 100)
        self.spn_ldpc.setValue(self.node.ldpc_iterations)
        self.spn_ldpc.editingFinished.connect(lambda: self.node.set_rx_options(ldpc_iterations=self.spn_ldpc.value()))
        h.addWidget(self.spn_ldpc)
        b = QtWidgets.QPushButton("Reset statistics")
        b.clicked.connect(self.node.reset_stats)
        h.addWidget(b)
        h.addStretch(1)
        v.addWidget(g)

        self.tbl_fec = QtWidgets.QTableWidget(0, 8)
        self.tbl_fec.setHorizontalHeaderLabels(["Scheme", "Code rate", "Frames", "FER", "BER before FEC",
                                                "BER after FEC", "SNR dB", "Net Mb/s*"])
        self.tbl_fec.horizontalHeader().setStretchLastSection(True)
        self.tbl_fec.setMinimumHeight(150)
        v.addWidget(self.tbl_fec)
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.fec_canvas = FecCanvas()
        split.addWidget(self.fec_canvas)
        wf = QtWidgets.QWidget()
        wv = QtWidgets.QVBoxLayout(wf)
        wv.setContentsMargins(0, 0, 0, 0)
        hw = QtWidgets.QHBoxLayout()
        self.btn_waterfall = QtWidgets.QPushButton("Offline waterfall (tools/fec_explorer.py)")
        self.btn_waterfall.clicked.connect(self._on_waterfall)
        self.btn_waterfall.setEnabled(bertest.fec_explorer_path() is not None)
        self.cmb_wf_channel = QtWidgets.QComboBox()
        self.cmb_wf_channel.addItem("vs SNR (AWGN)", "awgn")
        self.cmb_wf_channel.addItem("vs distance (optical model)", "optical")
        hw.addWidget(self.btn_waterfall)
        hw.addWidget(self.cmb_wf_channel)
        wv.addLayout(hw)
        self.lbl_waterfall = QtWidgets.QLabel("Simulates every code over AWGN and the optical channel model.")
        self.lbl_waterfall.setWordWrap(True)
        self.lbl_waterfall.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_waterfall.setMinimumSize(300, 200)
        wv.addWidget(self.lbl_waterfall, 1)
        split.addWidget(wf)
        split.setSizes([620, 420])
        v.addWidget(split, 1)
        note = QtWidgets.QLabel("* net payload rate each code would give with the whole airtime. Pre-FEC BER "
                                "counts errors in the hard decisions of the coded bits; FER counts CRC failures and "
                                "frames never detected. Start the lab on the transmitting node; read the results on "
                                "the receiving node.")
        note.setWordWrap(True)
        v.addWidget(note)
        return w

    def _build_bringup_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        g = QtWidgets.QGroupBox("DAC test source (instead of streamed samples)")
        h = QtWidgets.QHBoxLayout(g)
        self.cmb_src = QtWidgets.QComboBox()
        for k in (P.TX_SRC_RAMP, P.TX_SRC_CONST, P.TX_SRC_TONE, P.TX_SRC_SQUARE):
            self.cmb_src.addItem(P.TX_SRC_NAMES[k], k)
        self.spn_src = QtWidgets.QSpinBox()
        self.spn_src.setRange(0, 255)
        self.spn_src.setValue(128)
        self.spn_src.valueChanged.connect(self._update_isense)
        self.cmb_src.currentIndexChanged.connect(self._update_isense)
        b1 = QtWidgets.QPushButton("Start")
        b1.clicked.connect(self._on_src_start)
        b2 = QtWidgets.QPushButton("Stop")
        b2.clicked.connect(self._on_src_stop)
        self.lbl_isense = QtWidgets.QLabel("")
        for x in (QtWidgets.QLabel("source"), self.cmb_src, QtWidgets.QLabel("code / period"), self.spn_src,
                  b1, b2, self.lbl_isense):
            h.addWidget(x)
        h.addStretch(1)
        v.addWidget(g)
        g = QtWidgets.QGroupBox("Timing")
        h = QtWidgets.QHBoxLayout(g)
        self.spn_phase = QtWidgets.QSpinBox()
        self.spn_phase.setRange(0, 46)
        self.spn_phase.setSpecialValueText("auto")
        b = QtWidgets.QPushButton("Set DAC phase")
        b.clicked.connect(self._on_dac_phase)
        self.chk_edge = QtWidgets.QCheckBox("ADC sampled on rising edge")
        self.chk_edge.toggled.connect(lambda on: self._try(lambda: self.node.set_adc_edge(on)))
        self.spn_idle = QtWidgets.QSpinBox()
        self.spn_idle.setRange(0, 255)
        self.spn_idle.setValue(int(self.node.cfg.bias_code))
        b2 = QtWidgets.QPushButton("Set idle code")
        b2.clicked.connect(lambda: self._try(lambda: self.node.board.set_tx_idle(self.spn_idle.value())))
        for x in (QtWidgets.QLabel("DAC phase ticks"), self.spn_phase, b, self.chk_edge,
                  QtWidgets.QLabel("idle code"), self.spn_idle, b2):
            h.addWidget(x)
        h.addStretch(1)
        v.addWidget(g)
        g = QtWidgets.QGroupBox("Capture (raw ADC codes from the receiver)")
        gv = QtWidgets.QVBoxLayout(g)
        h = QtWidgets.QHBoxLayout()
        self.spn_cap = QtWidgets.QSpinBox()
        self.spn_cap.setRange(1024, 262144)
        self.spn_cap.setSingleStep(4096)
        self.spn_cap.setValue(65536)
        b = QtWidgets.QPushButton("Capture")
        b.clicked.connect(self._on_capture)
        self.lbl_cap = QtWidgets.QLabel("Turn the receiver on, then capture.")
        h.addWidget(QtWidgets.QLabel("samples"))
        h.addWidget(self.spn_cap)
        h.addWidget(b)
        h.addWidget(self.lbl_cap, 1)
        gv.addLayout(h)
        self.cap_canvas = CaptureCanvas()
        gv.addWidget(self.cap_canvas, 1)
        v.addWidget(g, 1)
        self.txt_dev = QtWidgets.QPlainTextEdit()
        self.txt_dev.setReadOnly(True)
        self.txt_dev.setMaximumHeight(170)
        font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont)
        self.txt_dev.setFont(font)
        v.addWidget(self.txt_dev)
        self._update_isense()
        return w

    def _build_log_tab(self) -> QtWidgets.QWidget:
        self.txt_log = QtWidgets.QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        return self.txt_log

    # ================================================================ actions
    def _try(self, fn, what: str = "") -> bool:
        try:
            fn()
            return True
        except Exception as e:
            self.node.log(f"{what or 'action'} failed: {e}")
            self.statusBar().showMessage(f"{what or 'Action'} failed: {e}", 8000)
            return False

    def _sync_tx_controls(self) -> None:
        m, f = self.node.tx_mode
        i = self.cmb_mod.findData(m)
        if i >= 0:
            self.cmb_mod.setCurrentIndex(i)
        i = self.cmb_fec.findData(f)
        if i >= 0:
            self.cmb_fec.setCurrentIndex(i)
        self.chk_tx.blockSignals(True)
        self.chk_tx.setChecked(self.node.tx_enabled)
        self.chk_tx.blockSignals(False)
        self.chk_rx.blockSignals(True)
        self.chk_rx.setChecked(self.node.rx_enabled)
        self.chk_rx.blockSignals(False)

    def _on_rate(self) -> None:
        try:
            hz = float(self.cmb_rate.currentText()) * 1e6
        except ValueError:
            return
        self._try(lambda: self.node.set_rate(hz), "set rate")

    def _on_tx_toggle(self, on: bool) -> None:
        if not self._try(lambda: self.node.set_tx_enabled(on), "transmitter"):
            self.chk_tx.blockSignals(True)
            self.chk_tx.setChecked(self.node.tx_enabled)
            self.chk_tx.blockSignals(False)

    def _on_rx_toggle(self, on: bool) -> None:
        if not self._try(lambda: self.node.set_rx_enabled(on), "receiver"):
            self.chk_rx.blockSignals(True)
            self.chk_rx.setChecked(self.node.rx_enabled)
            self.chk_rx.blockSignals(False)

    def _on_preset(self, name: str) -> None:
        self.cmb_mod.setEnabled(name != AUTO_PRESET)
        self.cmb_fec.setEnabled(name != AUTO_PRESET)
        presets = getattr(self.phy, "PRESETS", {}) or {}
        if name in presets:
            m, f = presets[name]
            self.cmb_mod.setCurrentIndex(max(0, self.cmb_mod.findData(m)))
            self.cmb_fec.setCurrentIndex(max(0, self.cmb_fec.findData(f)))

    def _on_apply_tx(self) -> None:
        auto = self.cmb_preset.currentText() == AUTO_PRESET
        for n in getattr(self.sim, "_nodes", []):           # simulated far end: auto too, so its light shows it at work
            if n.auto_mode and not auto:
                n.set_tx_mode(*self._sim_peer_mode)
                n.set_ber_test(True, [n.tx_mode])
            elif auto and not n.auto_mode:
                self._sim_peer_mode = n.tx_mode
                n.set_auto_mode(True)
        if auto:
            if self._try(lambda: self.node.set_auto_mode(True), "automatic mode"):
                self.node.set_tx_level(self.spn_bias.value(), self.spn_rms.value())
            return
        m, f = self.cmb_mod.currentData(), self.cmb_fec.currentData()
        if not self._try(lambda: self.node.set_tx_mode(m, f), "TX settings"):   # e.g. bit-loaded without a table
            self._sync_tx_controls()
            return
        self.node.set_tx_level(self.spn_bias.value(), self.spn_rms.value())
        if self.node.snapshot().ber_test and self.chk_ber.isChecked():
            self.node.set_ber_test(True, [(m, f)])

    def _on_ber_toggle(self, on: bool) -> None:
        self.node.set_ber_test(on, [self.node.tx_mode])

    def _on_chat_send(self) -> None:
        text = self.txt_msg.text().strip()
        if text:
            self.chat.send(text)
            self.txt_msg.clear()

    def _append_chat(self, m: ChatMessage) -> None:
        ts = time.strftime("%H:%M:%S", time.localtime(m.time))
        who = "me" if m.local else m.sender
        colour = theme.CYAN if m.local else theme.GREEN
        text = (m.text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        self.chat_view.append(f'<span style="color:#888">{ts}</span> <b style="color:{colour}">{who}:</b> {text}')

    def _on_send_file(self, photo: bool) -> None:
        filt = "Images (*.jpg *.jpeg *.png *.gif *.bmp *.tif *.tiff *.webp *.heic)" if photo else "All files (*)"
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Send photo" if photo else "Send file", "", filt)
        if path:
            self._try(lambda: self.files.send_file(path, rounds=self.spn_rounds.value()), "send file")

    def _on_open_folder(self) -> None:
        self.files.out_dir.mkdir(parents=True, exist_ok=True)
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, str(self.files.out_dir)])

    def _on_incoming_clicked(self, row: int, col: int) -> None:
        item = self.tbl_in.item(row, 4)
        if item and item.text() and is_image(item.text()):
            self._show_preview(Path(item.text()))

    def _show_preview(self, path: Path) -> None:
        pix = QtGui.QPixmap(str(path))
        if pix.isNull():
            self.preview.setText(f"cannot display {path.name}")
            return
        self._preview_path = path
        self.preview.set_photo(pix)

    # ---- media
    def _ports(self) -> Dict[str, int]:
        return {k: s.value() for k, s in self.spn_ports.items()}

    def _load_devices(self) -> None:
        video, audio = media.list_avfoundation_devices()
        cur_v = self.cmb_vsrc.count()
        for i in range(cur_v - 1, 1, -1):
            self.cmb_vsrc.removeItem(i)
        for idx, name in video:
            self.cmb_vsrc.addItem(f"Camera: {name}", ("camera", str(idx)))
        self.cmb_mic.clear()
        for idx, name in audio:
            self.cmb_mic.addItem(name, str(idx))
        if not audio:
            self.cmb_mic.addItem("Default microphone", "0")
        self._devices_loaded = True

    def _tunnel(self, which: str) -> UdpTunnel:
        p = self._ports()
        if which == "video":
            if self.video_tunnel is None:
                self.video_tunnel = UdpTunnel(self.node, p["video_in"], p["video_out"], STREAM_VIDEO).start()
                app_sources(self.metrics, tunnels=[self.video_tunnel])
            return self.video_tunnel
        if self.audio_tunnel is None:
            self.audio_tunnel = UdpTunnel(self.node, p["audio_in"], p["audio_out"], STREAM_AUDIO).start()
            app_sources(self.metrics, tunnels=[self.audio_tunnel])
        return self.audio_tunnel

    def _toggle_proc(self, key: str, cmd_fn, button: QtWidgets.QPushButton, start_text: str, stop_text: str) -> None:
        proc = self.procs.get(key)
        if proc is not None and proc.running:
            proc.stop()
            button.setText(start_text)
            return
        try:
            cmd = cmd_fn()
            if cmd is None:
                return
            self.procs[key] = media.MediaProcess(cmd, key).start()
            button.setText(stop_text)
        except Exception as e:
            self.statusBar().showMessage(f"{key}: {e}", 8000)

    def _on_video_send(self) -> None:
        def cmd():
            self._tunnel("video")
            kind, dev = self.cmb_vsrc.currentData()
            port = self._ports()["video_in"]
            if kind == "test":
                return media.test_pattern_cmd(port, bitrate_kbps=self.spn_vbr.value(), width=self.spn_vwidth.value(),
                                              height=int(self.spn_vwidth.value() * 9 / 16) // 2 * 2)
            if kind == "file":
                path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Video file", "", "Video (*.mp4 *.mov *.mkv *.avi *.ts);;All files (*)")
                if not path:
                    return None
                return media.file_cmd(path, port, bitrate_kbps=self.spn_vbr.value(), width=self.spn_vwidth.value())
            return media.camera_cmd(port, device=dev, width=self.spn_vwidth.value(), bitrate_kbps=self.spn_vbr.value())
        self._toggle_proc("video-send", cmd, self.btn_vsend, "Start sending video", "Stop sending video")

    def _on_video_play(self) -> None:
        def cmd():
            self._tunnel("video")
            return media.video_player_cmd(self._ports()["video_out"], f"ofdm_vlc video received by {self.node.name}")
        self._toggle_proc("video-play", cmd, self.btn_vplay, "Start video player", "Stop video player")

    def _on_audio_send(self) -> None:
        def cmd():
            self._tunnel("audio")
            return media.mic_cmd(self._ports()["audio_in"], device=self.cmb_mic.currentData() or "0")
        self._toggle_proc("audio-send", cmd, self.btn_asend, "Start sending microphone", "Stop sending microphone")

    def _on_audio_play(self) -> None:
        def cmd():
            self._tunnel("audio")
            return media.audio_player_cmd(self._ports()["audio_out"])
        self._toggle_proc("audio-play", cmd, self.btn_aplay, "Start audio player", "Stop audio player")

    # ---- FEC lab
    def lab_schemes(self) -> List[tuple]:
        mods = [k for k, c in self.chk_lab_mod.items() if c.isChecked()]
        fecs = [k for k, c in self.chk_lab_fec.items() if c.isChecked()]
        return [(m, f) for m in mods for f in fecs]

    def _on_lab_start(self) -> None:
        schemes = self.lab_schemes()
        if not schemes:
            self.statusBar().showMessage("Pick at least one modulation and one code", 5000)
            return
        if not self.node.tx_enabled:
            self._try(lambda: self.node.set_tx_enabled(True), "transmitter")
            self._sync_tx_controls()
        self.node.set_ber_test(True, schemes, payload_len=self.spn_lab_len.value())

    def _on_waterfall(self) -> None:
        if self._waterfall_proc is not None and self._waterfall_proc.poll() is None:
            return
        mods = [k for k, c in self.chk_lab_mod.items() if c.isChecked()] or [1]
        mod_name = str(self.phy.MODULATIONS.get(mods[0], "QPSK"))
        fecs = [k for k, c in self.chk_lab_fec.items() if c.isChecked()]
        channel = self.cmb_wf_channel.currentData()
        out_dir = tempfile.mkdtemp(prefix="ofdm_vlc_waterfall_")
        out = bertest.waterfall_png(channel, mod_name, out_dir)
        try:
            self._waterfall_proc = bertest.run_waterfall(channel, mod_name, fecs, out_dir)
        except Exception as e:
            self.lbl_waterfall.setText(str(e))
            return
        self.lbl_waterfall.setText(f"running fec_explorer.py {channel} {mod_name} ({len(fecs)} codes) ... "
                                   "this can take a few minutes")

        def wait(proc=self._waterfall_proc):
            text = proc.communicate()[0] if proc.stdout else ""
            self.events.put(("waterfall", (proc.returncode, out, text)))
        threading.Thread(target=wait, daemon=True).start()

    # ---- bring-up
    def _update_isense(self) -> None:
        src = self.cmb_src.currentData()
        if src == P.TX_SRC_CONST:
            c = self.spn_src.value()
            self.lbl_isense.setText(f"expect {float(P.led_current_ma(c)):.1f} mA/LED, "
                                    f"TP5 ISENSE {float(P.isense_mv(c)):.0f} mV")
        elif src == P.TX_SRC_RAMP:
            self.lbl_isense.setText(f"TP5 sawtooth {float(P.isense_mv(0)):.0f}..{float(P.isense_mv(255)):.0f} mV")
        elif src == P.TX_SRC_TONE:
            self.lbl_isense.setText("period = code/period value, rounded to a power of 2 (4..128)")
        else:
            self.lbl_isense.setText("DAC bus toggles every sample (timing check)")

    def _on_src_start(self) -> None:
        self._try(lambda: self.node.start_test_source(self.cmb_src.currentData(), self.spn_src.value()),
                  "test source")
        self._sync_tx_controls()

    def _on_src_stop(self) -> None:
        self._try(self.node.stop_test_source, "test source")

    def _on_dac_phase(self) -> None:
        self._try(lambda: self.node.board.set_dac_phase(self.spn_phase.value()), "DAC phase")

    def _on_capture(self) -> None:
        if not self.node.rx_enabled:
            self.lbl_cap.setText("The receiver is off: turn it on first.")
            return
        codes = self.node.last_samples(self.spn_cap.value())
        st = self.cap_canvas.show_capture(codes, self.node.fs)
        if st:
            self.lbl_cap.setText(f"{len(codes)} samples: mean {st['mean']:.1f}, rms {st['rms']:.1f} codes, "
                                 f"min {st['min']:.0f}, max {st['max']:.0f}, clipped {100 * st['clip']:.2f} %, "
                                 f"strongest tone {st['peak_hz'] / 1e6:.3f} MHz at {st['snr_db']:.1f} dB SNR")

    # ================================================================ periodic refresh
    def refresh(self, force: bool = False) -> None:
        try:
            self._refresh(force)
        except Exception as e:   # never let one bad update stop the timer
            self.statusBar().showMessage(f"display update error: {e}", 5000)

    def _refresh(self, force: bool) -> None:
        snap = self.node.snapshot()
        now = time.monotonic()
        self._refresh_side(snap)
        tab = TAB_NAMES[self.tabs.currentIndex()]
        if tab == "link":
            self.link_canvas.update_link(snap, snap.sample_rate, self.n_fft, self.phy.MODULATIONS)
            self.link_canvas.update_loading(snap.loading, self._data_subcarriers(), snap.sample_rate, self.n_fft,
                                            self.metrics.latest().get("net_rate_bps", float("nan")),
                                            snap.tx_mode[0] == 7)
        if tab == "metrics" and (force or now - self._last_metrics_draw > 0.24):
            self._last_metrics_draw = now
            self._refresh_metrics(snap)
        if tab == "feclab" and (force or now - self._last_fec_draw > 1.0):
            self._last_fec_draw = now
            self._refresh_fec(snap)
        while True:
            try:
                kind, obj = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "chat":
                self._append_chat(obj)
            elif kind == "file_done":
                if obj.is_image and obj.path:
                    self._show_preview(obj.path)
            elif kind == "waterfall":
                rc, out, text = obj
                if rc == 0 and Path(out).exists():
                    pix = QtGui.QPixmap(str(out))
                    self.lbl_waterfall.setPixmap(pix.scaled(self.lbl_waterfall.size(), QtCore.Qt.KeepAspectRatio,
                                                            QtCore.Qt.SmoothTransformation))
                else:
                    self.lbl_waterfall.setText(f"fec_explorer.py failed ({rc}):\n{text[-600:]}")
        if force or now - self._last_slow > 0.5:
            self._last_slow = now
            self._refresh_files()
            self._refresh_media()
            if tab == "bringup":
                self._refresh_device_text(snap)
        if len(snap.events) != self._log_n:
            new = snap.events[self._log_n:] if len(snap.events) > self._log_n else snap.events[-50:]
            for line in new:
                self.txt_log.appendPlainText(line)
            self._log_n = len(snap.events)
        sim = ""
        if self.sim is not None:
            sim = f"SIMULATED ({self.sim.mode} channel) speed x{self.sim.speed:g}"
            if self.sim.realtime:
                sim += f", effective x{self.sim.effective_speed:.2f}"
            sim += " | "
        st = snap.device_status
        dev = ""
        if st is not None:
            dev = (f"TX underruns {st.tx_underruns}, RX dropped {st.rx_blocks_dropped}, "
                   f"uptime {st.uptime_ms / 1000:.0f} s")
        if getattr(self, "_dsp_slow", False):
            dev = "RECEIVER SLOWER THAN REAL TIME (see DSP load) | " + dev
        own = int(snap.totals.get("rx_own", 0))
        if own:
            dev += f" | own frames ignored {own}"
        self.status_lbl.setText(sim + dev)

    def _refresh_side(self, snap) -> None:
        info = snap.device_info
        if info is not None:
            self.lbl_board.setText(f"{getattr(self.node.board, 'serial', '?')}\n{info.speed_name}, "
                                   f"{snap.sample_rate / 1e6:.3f} MSPS")
        st = snap.device_status
        if st is not None:
            self.lbl_power.setText(f"{P.PWR_NAMES.get(st.power_class, st.power_class)}")
            ua = st.photocurrent_ua
            pos = 0 if ua <= 0.1 else min(1000, int(1000 * math.log10(ua / 0.1) / 3.0))   # 0.1 .. 100 uA
            self.bar_light.setValue(pos)
            self.bar_light.setFormat(f"{ua:.2f} uA ({st.pd_dc_mv} mV)")
        rx = snap.last_rx
        if rx is not None:
            self.lbl_signal.setText(f"{rx.rx_level_dbfs:.1f} dBFS, SNR {rx.snr_avg_db:.1f} dB")
        T = snap.totals
        ok, bad, lost = int(T.get("rx_ok", 0)), int(T.get("rx_crc_fail", 0)), \
            int(T.get("rx_header_fail", 0) + T.get("rx_bt_missed", 0))
        self.stat["frames"].setText(f"{ok} / {bad} / {lost}")
        tot = ok + bad + lost
        self.stat["fer"].setText(f"{100.0 * (bad + lost) / tot:.2f} %" if tot else "-")
        bits_pre = sum(s.bits_pre for s in snap.schemes.values())
        err_pre = sum(s.errors_pre for s in snap.schemes.values())
        bits_post = sum(s.bits_post for s in snap.schemes.values())
        err_post = sum(s.errors_post for s in snap.schemes.values())
        self.stat["ber_pre"].setText(_fmt_ber(err_pre / bits_pre if bits_pre else float("nan")))
        self.stat["ber_post"].setText(_fmt_ber(err_post / bits_post if bits_post else float("nan"))
                                      + ("" if bits_post else " (BER test only)"))
        if rx is not None:
            self.stat["snr"].setText(f"{rx.snr_avg_db:.1f} / {rx.evm_db:.1f} dB")
            self.stat["level"].setText(f"{rx.rx_level_dbfs:.1f} dBFS / {100 * rx.clip_fraction:.2f} %")
            self.stat["sfo"].setText(f"{rx.sfo_ppm:+.1f} ppm")
        self.stat["rates"].setText(f"{_fmt_rate(snap.tx_bps)} / {_fmt_rate(snap.rx_bps)}")
        r = self.metrics.latest()
        phy, net = r.get("phy_rate_bps", float("nan")), r.get("net_rate_bps", float("nan"))
        self.stat["phy"].setText("-" if math.isnan(phy) else f"{phy / 1e6:.2f} / {net / 1e6:.2f} Mb/s")
        load, lat = r.get("dsp_load_pct", float("nan")), r.get("latency_ms", float("nan"))
        self.stat["dsp"].setText(("-" if math.isnan(load) else f"{load:.0f} %") + " / " +
                                 ("-" if math.isnan(lat) else f"{lat:.0f} ms"))
        slow = not math.isnan(load) and load > 100.0
        if self.sim is not None:  # simulated boards: the wall-clock budget is signal time / simulation speed
            slow = bool(self.sim.realtime) and not math.isnan(load) and load * self.sim.speed > 100.0
        if slow != getattr(self, "_dsp_slow", None):   # restyling a widget is slow: only when the state flips
            self.stat["dsp"].setStyleSheet(f"color:{theme.ACCENT};" if slow else "")
            self.stat["dsp"].setToolTip("Receiver DSP time / signal time. Above 100 % the receiver cannot keep up at "
                                        "this sample rate: lower the rate, use a lighter modulation/FEC (64-QAM, LDPC "
                                        "and RS are the heaviest), or run one node per computer." if slow else
                                        "Receiver DSP time / signal time (below 100 % keeps up in real time).")
        self._dsp_slow = slow
        if st is not None:
            self.stat["usb"].setText(f"{st.tx_underruns} / {st.rx_blocks_dropped}"
                                     + (f" (+{st.rx_dcmi_overruns} DCMI)" if st.rx_dcmi_overruns else ""))
        if snap.peer:
            p = snap.peer
            name = scheme_name(self.phy, (int(p.get("mod", 0)), int(p.get("fec", 0))))
            self.stat["peer"].setText(f"{p.get('name')} sends {name}" + (" + BER test" if p.get("bt") else ""))
        else:
            self.stat["peer"].setText("not heard")
        rep = snap.peer_report
        if rep:
            snr = rep.get("snr_avg")
            self.stat["far"].setText(f"SNR {snr:.1f} dB, {rep.get('ok', 0)} ok / {rep.get('crc_fail', 0)} bad"
                                     if snr is not None else f"{rep.get('ok', 0)} frames ok")
        else:
            self.stat["far"].setText("no report (one-way)")
        if snap.tx_enabled != self.chk_tx.isChecked() or snap.rx_enabled != self.chk_rx.isChecked():
            self._sync_tx_controls()
        if snap.loading is not None:
            tid, bits = snap.loading
            used = "in use" if snap.tx_mode[0] == 7 else "loaded, not in use"
            self.lbl_loading.setText(f"#{tid}: {int(np.sum(bits))} bits/symbol over {int(np.count_nonzero(bits))} "
                                     f"subcarriers ({used}); net {_fmt_rate(r.get('net_rate_bps', float('nan')))}"
                                     if snap.tx_mode[0] == 7 else f"#{tid}: {int(np.sum(bits))} bits/symbol ({used})")
        else:
            self.lbl_loading.setText({"off": "none", "auto": "waiting for the far end's report",
                                      "own": "waiting for received frames (SNR)",
                                      "file": "-"}.get(self.node.loading_mode, "-"))
        auto = bool(snap.auto_mode)
        if auto != self._auto_shown:                               # switched by Apply, the command line or bit loading
            self._auto_shown = auto
            self.lbl_auto.setVisible(auto)
            if auto or self.cmb_preset.currentText() == AUTO_PRESET:
                self.cmb_preset.setCurrentIndex(self.cmb_preset.findText(AUTO_PRESET) if auto else 0)
        if auto:
            text = snap.auto_mode[0].upper() + snap.auto_mode[1:]
            if text != self.lbl_auto.text():
                self.lbl_auto.setText(text)
        if snap.tx_mode != getattr(self, "_shown_mode", None):     # the node changed mode itself (auto, bit loading)
            self._shown_mode = snap.tx_mode
            for cmb, val in ((self.cmb_mod, snap.tx_mode[0]), (self.cmb_fec, snap.tx_mode[1])):
                i = cmb.findData(val)
                if i >= 0:
                    cmb.setCurrentIndex(i)

    def _refresh_fec(self, snap) -> None:
        rows = bertest.table_rows(snap, self.phy)
        self.tbl_fec.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r["name"], f"{r['rate']:.3f}", str(r["frames"]),
                    "-" if math.isnan(r["fer"]) else f"{100 * r['fer']:.2f} %", _fmt_ber(r["ber_pre"]),
                    _fmt_ber(r["ber_post"]), "-" if math.isnan(r["snr"]) else f"{r['snr']:.1f}",
                    "-" if math.isnan(r["goodput"]) else f"{r['goodput'] / 1e6:.2f}"]
            for j, val in enumerate(vals):
                self.tbl_fec.setItem(i, j, QtWidgets.QTableWidgetItem(val))
        self.tbl_fec.resizeColumnsToContents()
        self.fec_canvas.update_rows(rows)

    def _refresh_files(self) -> None:
        with self.files._lock:
            outs = list(self.files.outgoing.values())
            ins = [f for f in self.files.incoming.values() if f.have_meta]
        self.tbl_out.setRowCount(len(outs))
        for i, f in enumerate(outs):
            for j, val in enumerate([f.name, _fmt_size(len(f.data)), str(f.chunks_sent),
                                     f"{100 * f.progress:.0f} %", f.state]):
                self.tbl_out.setItem(i, j, QtWidgets.QTableWidgetItem(val))
        self.tbl_in.setRowCount(len(ins))
        for i, f in enumerate(ins):
            for j, val in enumerate([f.name, _fmt_size(f.size), f"{100 * f.progress:.0f} %", f.state,
                                     str(f.path) if f.path else ""]):
                self.tbl_in.setItem(i, j, QtWidgets.QTableWidgetItem(val))

    def _refresh_media(self) -> None:
        for key, lbl in (("video-send", self.lbl_vsend), ("video-play", self.lbl_vplay)):
            p = self.procs.get(key)
            lbl.setText(p.describe() if p else "-")
        parts = [self.procs[k].describe() for k in ("audio-send", "audio-play") if k in self.procs]
        self.lbl_audio.setText("; ".join(parts) or "-")
        tun = [t.describe() for t in (self.video_tunnel, self.audio_tunnel) if t is not None]
        self.lbl_tunnels.setText("Video tunnel: " + tun[0] if tun else "Tunnels idle.")
        if len(tun) > 1:
            self.lbl_tunnels.setText(self.lbl_tunnels.text() + "\nAudio tunnel: " + tun[1])

    def _refresh_device_text(self, snap) -> None:
        lines = []
        if snap.device_info is not None:
            lines += snap.device_info.describe()
        if snap.device_status is not None:
            lines += [""] + snap.device_status.describe()
        self.txt_dev.setPlainText("\n".join(lines))

    # ================================================================ screenshots and shutdown
    def save_screenshot(self, path: str, tab: Optional[str] = None) -> None:
        """tab: one of TAB_NAMES, or 'metrics-values' for the Metrics tab's table page."""
        if tab is not None:
            main, _, sub = tab.partition("-")
            self.tabs.setCurrentIndex(TAB_NAMES.index(main))
            if main == "metrics":
                self.metrics_tabs.setCurrentIndex({"": 0, "values": 1}[sub])
        self.refresh(force=True)
        for c in (self.link_canvas, self.fec_canvas, self.cap_canvas, self.metrics_canvas):
            c.draw()
        QtWidgets.QApplication.processEvents()
        self.grab().save(str(path))

    def shutdown(self) -> None:
        self.timer.stop()
        self.metrics.stop()
        for p in self.procs.values():
            p.stop()
        for t in (self.video_tunnel, self.audio_tunnel):
            if t is not None:
                t.stop()
        self.files.close()

    def closeEvent(self, ev) -> None:
        self.shutdown()
        super().closeEvent(ev)
