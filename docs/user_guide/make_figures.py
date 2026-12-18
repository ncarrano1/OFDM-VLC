#!/usr/bin/env python3
"""Figures for the user guide, computed with the real host modem and channel model (no hardware needed).

Run with the host's Python:  /opt/anaconda3/bin/python3 docs/user_guide/make_figures.py
Writes docs/user_guide/img/{dco_ofdm,constellations,snr_vs_distance,channel}.png
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "host"))

from ofdm_vlc.phy import MODULATIONS, Demodulator, Modulator  # noqa: E402
from ofdm_vlc.sim.channel import OpticalPath, Resampler, RxFrontEnd, TxFrontEnd  # noqa: E402

IMG = HERE / "img"
IMG.mkdir(exist_ok=True)
FS = 10e6
RED, GREY, BLUE = "#c0392b", "#7f8c8d", "#2c6fbb"
plt.rcParams.update({"font.size": 9, "axes.titlesize": 10, "axes.grid": True, "grid.alpha": 0.3,
                     "savefig.dpi": 200, "savefig.bbox": "tight"})


def through_channel(codes, distance=1.0, ppm=15.0, seed=1):
    tx, path, rs, rx = TxFrontEnd(FS), OpticalPath(distance), Resampler(ppm), RxFrontEnd(FS, seed=seed)
    return rx.process(rs.process(path.process(tx.process(codes)))), rx


def link(modulation, fec, distance=1.0, n=2, nbytes=1200, seed=1):
    """Send n frames over the simulated link; return (tx snapshot of the last frame, ok frames)."""
    mod, dem = Modulator(), Demodulator()
    rng = np.random.default_rng(seed)
    parts, snap = [mod.idle(4000)], None
    for i in range(n):
        parts += [mod.frame(rng.integers(0, 256, nbytes, dtype=np.uint8).tobytes(), modulation, fec, seq=i),
                  mod.idle(2000)]
        snap = mod.last_tx
    adc, _ = through_channel(np.concatenate(parts), distance, seed=seed)
    frames = dem.feed(adc) + dem.feed(np.full(4000, 512, np.int16))
    return snap, [f for f in frames if f.ok]


def fig_dco():
    mod = Modulator()
    codes = np.concatenate([mod.idle(300), mod.frame(bytes(range(256)) * 4, 1, 3, seq=0)])
    t = (np.arange(codes.size) - 300) / FS * 1e6
    fig, ax = plt.subplots(figsize=(7.2, 2.7))
    ax.plot(t, codes, lw=0.6, color=RED)
    ax.axhline(mod.bias_code, color=BLUE, lw=1, ls="--", label=f"DC bias = idle level, code {mod.bias_code}")
    ax.axhline(0, color=GREY, lw=1)
    ax.axhline(255, color=GREY, lw=1, label="DAC limits 0 / 255 (clipping)")
    edges = [0, 320, 896, 1472]
    names = ["detection\npreamble", "training (LTF x2)", "header (2 symbols)"]
    for (a, b), n, c in zip(zip(edges[:-1], edges[1:]), names, ("#2c6fbb", "#27ae60", "#8e44ad")):
        ax.axvspan(a / FS * 1e6, b / FS * 1e6, color=c, alpha=0.08)
        ax.text((a + b) / 2 / FS * 1e6, 245, n, ha="center", va="top", fontsize=7, color=c)
    ax.text(240, 245, "data symbols (QPSK, 28.8 us each)", ha="center", va="top", fontsize=7, color=RED)
    ax.set_xlim(-30, 330)
    ax.set_ylim(-10, 262)
    ax.set_xlabel("time from frame start (us) at 10 MSPS")
    ax.set_ylabel("DAC code")
    ax.set_title("Start of a DCO-OFDM frame as sent to the DAC")
    ax.legend(loc="lower right", fontsize=7, ncol=2)
    fig.savefig(IMG / "dco_ofdm.png")
    plt.close(fig)


def fig_constellations():
    cases = [(1, 3, 1.0), (2, 3, 1.0), (3, 5, 0.8)]
    fig, axes = plt.subplots(2, 3, figsize=(7.2, 4.9))
    for col, (m, f, d) in enumerate(cases):
        snap, ok = link(m, f, distance=d)
        tx_pts = snap.points
        ax = axes[0, col]
        ax.scatter(tx_pts.real, tx_pts.imag, s=10, color=BLUE)
        ax.set_title(f"TX ideal: {MODULATIONS[m]}")
        ax = axes[1, col]
        if ok:
            fr = ok[-1]
            p = fr.points
            ax.scatter(p.real, p.imag, s=1.5, color=RED, alpha=0.5)
            ax.scatter(tx_pts.real, tx_pts.imag, s=6, color="k", marker="+", linewidths=0.6)
            ax.set_title(f"RX at {d:.1f} m: SNR {fr.snr_avg_db:.1f} dB, EVM {fr.evm_db:.1f} dB", fontsize=8)
        for a in (axes[0, col], axes[1, col]):
            lim = 1.6 if m < 3 else 1.45
            a.set_xlim(-lim, lim)
            a.set_ylim(-lim, lim)
            a.set_aspect("equal")
            a.tick_params(labelsize=7)
    fig.suptitle("Constellations: ideal points sent (top) and equalised points received through the "
                 "simulated optical link (bottom)", fontsize=9)
    fig.tight_layout()
    fig.savefig(IMG / "constellations.png")
    plt.close(fig)


def fig_snr_distance():
    dists = np.arange(0.6, 3.21, 0.2)
    measured = []
    for d in dists:
        _, ok = link(1, 3, distance=float(d), n=3, nbytes=600, seed=int(d * 10))
        measured.append(np.mean([f.snr_avg_db for f in ok]) if ok else np.nan)
    notes_d = np.array([0.8, 1.0, 1.2, 1.5, 1.7, 2.0, 2.5, 3.0])
    notes_snr = np.array([28.4, 24.5, 21.4, 17.5, 15.3, 12.5, 8.6, 5.4])
    fig, ax = plt.subplots(figsize=(7.2, 3.2))
    ax.plot(notes_d, notes_snr, "o--", color=GREY, label="design notes (OFDM rms = DC/3)")
    ax.plot(dists, measured, "s-", color=RED, label="full modem + channel model, default TX level (rms 36 codes)")
    for snr, name in ((5, "QPSK r=1/2"), (11, "16-QAM r=1/2"), (17, "64-QAM r=3/4")):
        ax.axhline(snr, color=BLUE, lw=0.8, ls=":")
        ax.text(0.62, snr + 0.4, f"~{name}", ha="left", fontsize=7, color=BLUE)
    ax.set_xlabel("distance between the boards (m)")
    ax.set_ylabel("average subcarrier SNR (dB)")
    ax.set_title("Link SNR vs distance at 10 MSPS (no optics), with rough minimum SNR per mode")
    ax.legend(fontsize=7, loc="upper right")
    fig.savefig(IMG / "snr_vs_distance.png")
    plt.close(fig)


def fig_channel():
    _, ok = link(2, 3, distance=1.0)
    fr = ok[-1]
    f_mhz = fr.subcarriers * FS / 256 / 1e6
    fig, ax = plt.subplots(figsize=(7.2, 2.8))
    ax.plot(f_mhz, fr.snr_db, color=RED, label="SNR per subcarrier")
    ch = getattr(fr, "channel_db", None)
    if ch is not None and len(ch) == len(f_mhz):
        ax2 = ax.twinx()
        ax2.plot(f_mhz, ch - np.max(ch), color=BLUE, lw=1, label="|H| (relative)")
        ax2.set_ylabel("|H| relative (dB)", color=BLUE)
        ax2.grid(False)
    ax.set_xlabel("subcarrier frequency (MHz) at 10 MSPS")
    ax.set_ylabel("SNR (dB)", color=RED)
    ax.set_title("What the receiver measures per subcarrier at 1.0 m (simulated)")
    fig.savefig(IMG / "channel.png")
    plt.close(fig)


if __name__ == "__main__":
    fig_dco()
    fig_constellations()
    fig_channel()
    fig_snr_distance()
    print("figures written to", IMG)
