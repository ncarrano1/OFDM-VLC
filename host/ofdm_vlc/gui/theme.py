"""Look of the node window: one dark palette shared by the Qt widgets and the matplotlib charts."""
from __future__ import annotations

BG = "#11141b"        # window
PANEL = "#191e29"     # group boxes, cards, chart background
FIELD = "#222838"     # inputs, buttons
BORDER = "#2c3447"
TEXT = "#e7eaf0"
MUTED = "#8c95a8"
ACCENT = "#ff5a5f"    # the link is red light
CYAN = "#4cc2ff"
AMBER = "#ffb454"
GREEN = "#3ddc97"
VIOLET = "#b58cff"
SERIES = [CYAN, AMBER, GREEN, ACCENT, VIOLET]

QSS = f"""
QWidget {{ color: {TEXT}; font-size: 13px; }}
QMainWindow, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {BG}; }}
QStatusBar {{ background: {BG}; color: {MUTED}; border-top: 1px solid {BORDER}; }}
QStatusBar QLabel {{ color: {MUTED}; font-size: 12px; }}
QToolTip {{ background: {FIELD}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}

QGroupBox {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; margin-top: 20px; padding: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 4px; top: 2px; color: {MUTED}; font-size: 11px;
                    font-weight: 600; letter-spacing: 1px; text-transform: uppercase; }}

QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; background: {PANEL}; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 7px 14px; margin-right: 2px;
                border: none; border-bottom: 2px solid transparent; font-weight: 500; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}

QPushButton {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 10px; }}
QPushButton:hover {{ border-color: {MUTED}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ color: {MUTED}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: #ffffff; font-weight: 600; }}
QPushButton#primary:hover {{ background: #ff7377; }}
QPushButton#primary:pressed {{ background: #e04a4f; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit, QTextBrowser, QTableWidget, QListWidget {{
    background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 3px 6px;
    selection-background-color: {ACCENT}; selection-color: #ffffff; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {CYAN}; }}
QComboBox:disabled {{ color: {MUTED}; background: {PANEL}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{ background: {FIELD}; border: 1px solid {BORDER}; selection-background-color: {ACCENT}; }}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
                        padding: 4px 6px; font-weight: 600; }}
QTableWidget {{ gridline-color: {BORDER}; alternate-background-color: {PANEL}; }}
QTableCornerButton::section {{ background: {PANEL}; border: none; }}

QCheckBox {{ spacing: 7px; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid {MUTED}; border-radius: 4px; background: {FIELD}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QProgressBar {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px; text-align: center;
                color: {TEXT}; min-height: 18px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}

QSlider::groove:horizontal {{ height: 4px; background: {BORDER}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -6px 0; border-radius: 7px; background: {TEXT}; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 5px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; border-radius: 5px; min-width: 24px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QSplitter::handle {{ background: {BORDER}; }}

QFrame#card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QLabel#cardCaption {{ color: {MUTED}; font-size: 10px; font-weight: 600; letter-spacing: 1px; }}
QLabel#cardValue {{ color: {TEXT}; font-size: 16px; font-weight: 600; }}
QLabel#minorName {{ color: {MUTED}; font-size: 12px; }}
QLabel#minorValue {{ font-size: 12px; }}
"""


def _icons() -> dict:
    """Tick and chevron drawn at run time (style sheets take images only from files)."""
    import os
    import tempfile
    from PyQt5 import QtCore, QtGui
    d = tempfile.mkdtemp(prefix="ofdm_vlc_theme_")
    out = {}
    for name, colour, pts in (("check", "#ffffff", [(7, 16), (13, 22), (25, 9)]),
                              ("chevron", MUTED, [(8, 12), (16, 20), (24, 12)]),
                              ("up", MUTED, [(9, 20), (16, 13), (23, 20)]),
                              ("down", MUTED, [(9, 12), (16, 19), (23, 12)])):
        pm = QtGui.QPixmap(32, 32)
        pm.fill(QtCore.Qt.transparent)
        qp = QtGui.QPainter(pm)
        qp.setRenderHint(QtGui.QPainter.Antialiasing)
        pen = QtGui.QPen(QtGui.QColor(colour), 3.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
        qp.setPen(pen)
        qp.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in pts]))
        qp.end()
        path = os.path.join(d, name + ".png")
        pm.save(path)
        out[name] = path.replace("\\", "/")
    return out


def apply_qt(app) -> None:
    from PyQt5 import QtGui, QtWidgets
    app.setStyle(QtWidgets.QStyleFactory.create("Fusion"))
    pal = QtGui.QPalette()
    C = QtGui.QColor
    for role, col in ((pal.Window, BG), (pal.WindowText, TEXT), (pal.Base, FIELD), (pal.AlternateBase, PANEL),
                      (pal.Text, TEXT), (pal.Button, FIELD), (pal.ButtonText, TEXT), (pal.ToolTipBase, FIELD),
                      (pal.ToolTipText, TEXT), (pal.Highlight, ACCENT), (pal.HighlightedText, "#ffffff"),
                      (pal.PlaceholderText, MUTED), (pal.Link, CYAN)):
        pal.setColor(role, C(col))
    pal.setColor(pal.Disabled, pal.Text, C(MUTED))
    pal.setColor(pal.Disabled, pal.ButtonText, C(MUTED))
    app.setPalette(pal)
    ic = _icons()
    app.setStyleSheet(QSS + f"""
QCheckBox::indicator:checked {{{{ image: url({ic['check']}); }}}}
QComboBox::down-arrow {{{{ image: url({ic['chevron']}); width: 12px; height: 12px; margin-right: 6px; }}}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{{{ image: url({ic['up']}); width: 9px; height: 9px; }}}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{{{ image: url({ic['down']}); width: 9px; height: 9px; }}}}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button
    {{{{ border: none; background: transparent; width: 16px; }}}}
""".replace("{{", "{").replace("}}", "}"))


def apply_matplotlib() -> None:
    import matplotlib as mpl
    from cycler import cycler
    mpl.rcParams.update({
        "figure.facecolor": PANEL, "savefig.facecolor": PANEL, "axes.facecolor": BG, "axes.edgecolor": BORDER,
        "axes.labelcolor": MUTED, "axes.titlecolor": TEXT, "axes.titleweight": "semibold", "axes.titlepad": 8,
        "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": 0.8,
        "text.color": TEXT, "xtick.color": MUTED, "ytick.color": MUTED, "grid.color": BORDER, "grid.alpha": 1.0,
        "grid.linewidth": 0.6, "legend.facecolor": PANEL, "legend.edgecolor": BORDER, "legend.framealpha": 0.9,
        "axes.prop_cycle": cycler(color=SERIES), "lines.antialiased": True,
        "font.family": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
    })
