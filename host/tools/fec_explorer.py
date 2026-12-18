#!/usr/bin/env python3
"""FEC explorer: BER and FER vs SNR (or distance) for every FEC scheme of the ofdm_vlc PHY.

Two channels:
  awgn     the chosen constellation over additive white Gaussian noise. The x axis is the per-subcarrier SNR
           (Es/N0, dB), the same number the receiver GUI shows for a live link, so you can read off which code
           works at the SNR you measure.
  optical  the full system: Modulator -> LED/optical/receiver channel model (sim/channel.py) -> Demodulator,
           with BER-test frames, swept over distance.

Examples (run from host/):
  python3 tools/fec_explorer.py awgn --mod QPSK --schemes all --snr=-2:12:1 --out fec_out
  python3 tools/fec_explorer.py awgn --mod 16-QAM --schemes conv12,ldpc12,rsconv --snr 4:16:0.5 --hard
  python3 tools/fec_explorer.py optical --mod QPSK --schemes conv12,ldpc12 --distance 1.0:3.0:0.25 --out fec_out

Writes <out>/<channel>_<mod>.csv and <out>/<channel>_<mod>.png.
Import simulate_awgn / simulate_optical / plot_results from a GUI: they take progress(fraction) and a stop Event.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import threading
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from ofdm_vlc.phy import (FEC_SCHEMES, FLAG_BERTEST, MOD_BITS, MODULATIONS, Demodulator, Modulator,  # noqa: E402
                          PhyConfig, prbs_payload)
from ofdm_vlc.phy.qam import demap, map_bits  # noqa: E402

Row = Dict[str, float]


def _scheme_ids(spec: str) -> List[int]:
    if spec in ("all", ""):
        return sorted(FEC_SCHEMES)
    out = []
    for tok in spec.split(","):
        tok = tok.strip()
        if tok.isdigit():
            out.append(int(tok))
            continue
        hit = [k for k, v in FEC_SCHEMES.items() if tok.lower() in (v.short, v.name.lower())]
        if not hit:
            raise SystemExit(f"unknown FEC scheme '{tok}'; choose from "
                             + ", ".join(f"{v.short} ({k})" for k, v in FEC_SCHEMES.items()))
        out += hit
    return out


def _mod_id(name: str) -> int:
    for k, v in MODULATIONS.items():
        if name.lower() in (v.lower(), str(k)) and k in MOD_BITS:
            return k
    raise SystemExit(f"unknown modulation '{name}'; choose from BPSK, QPSK, 16-QAM, 64-QAM")


def _range(spec: str) -> np.ndarray:
    a, b, step = (float(x) for x in spec.split(":"))
    return np.round(np.arange(a, b + step / 2, step), 6)


def simulate_awgn(fec: int, modulation: int, snr_db: Sequence[float], info_bytes: int = 256,
                  max_frames: int = 200, min_frame_errors: int = 40, hard: bool = False, iterations: int = 50,
                  seed: int = 1, progress: Optional[Callable[[float], None]] = None,
                  stop: Optional[threading.Event] = None) -> List[Row]:
    """BER/FER of one FEC scheme on one constellation over AWGN, at the given per-subcarrier SNRs (Es/N0)."""
    sch = FEC_SCHEMES[fec]
    bps = MOD_BITS[modulation]
    rng = np.random.RandomState(seed)
    k = 8 * info_bytes
    rows: List[Row] = []
    for i, snr in enumerate(snr_db):
        sigma2 = 10 ** (-snr / 10)
        frames = ferr = bits_pre = err_pre = bits_post = err_post = 0
        while frames < max_frames and (ferr < min_frame_errors or frames < 10):
            if stop is not None and stop.is_set():
                return rows
            info = rng.randint(0, 2, k).astype(np.uint8)
            coded = sch.encode(info)
            n = coded.size
            padded = np.concatenate([coded, rng.randint(0, 2, (-n) % bps).astype(np.uint8)])
            s = map_bits(padded, bps)
            z = s + np.sqrt(sigma2 / 2) * (rng.randn(s.size) + 1j * rng.randn(s.size))
            llr = demap(z, bps, np.full(s.size, 1.0 / sigma2)).ravel()[:n]
            dec = sch.decode(llr, k, hard=hard, iterations=iterations)
            e = int(np.count_nonzero(dec != info))
            frames += 1
            ferr += e > 0
            err_post += e
            bits_post += k
            err_pre += int(np.count_nonzero((llr < 0) != coded))
            bits_pre += n
        rows.append({"snr_db": float(snr), "ber_pre": err_pre / max(bits_pre, 1),
                     "ber_post": err_post / max(bits_post, 1), "fer": ferr / max(frames, 1), "frames": frames,
                     "bits": bits_post, "ebn0_db": float(snr - 10 * np.log10(bps * sch.rate))})
        if progress:
            progress((i + 1) / len(snr_db))
    return rows


def simulate_optical(fec: int, modulation: int, distances: Sequence[float], fs: float = 10e6, frames: int = 20,
                     info_bytes: int = 1024, fidelity: str = "fast", ppm: float = 0.0, ambient_ua: float = 4.0,
                     rms_codes: float = 36.0, seed: int = 1, progress: Optional[Callable[[float], None]] = None,
                     stop: Optional[threading.Event] = None) -> List[Row]:
    """Full chain with the LED/optical/receiver model, BER-test frames, swept over distance."""
    from ofdm_vlc.sim.channel import Link
    cfg = PhyConfig(rms_codes=rms_codes)
    mod = Modulator(cfg)
    rows: List[Row] = []
    for i, d in enumerate(distances):
        if stop is not None and stop.is_set():
            return rows
        dem = Demodulator(cfg)
        link = Link(fs, distance_m=float(d), ppm=ppm, ambient_ua=ambient_ua, fidelity=fidelity, seed=seed + i)
        parts = [mod.idle(8000)]
        for s in range(frames):
            parts.append(mod.frame(prbs_payload(s, info_bytes), modulation, fec, seq=s, flags=FLAG_BERTEST))
            parts.append(mod.idle(500))
        parts.append(mod.idle(4000))
        out = []
        stream = np.concatenate(parts)
        for a in range(0, stream.size, 1 << 16):
            out += dem.feed(link.process(stream[a:a + (1 << 16)]))
        got = [f for f in out if f.header_ok and f.flags & FLAG_BERTEST]
        bp = sum(f.bits_pre for f in got)
        ep = sum(f.errors_pre for f in got)
        bq = sum(f.bits_post for f in got)
        eq = sum(f.errors_post for f in got)
        missed = frames - len(got)
        okc = sum(1 for f in got if f.ok)
        rows.append({"distance_m": float(d), "snr_db": float(np.mean([f.snr_avg_db for f in got])) if got else np.nan,
                     "ber_pre": ep / bp if bp else np.nan,
                     "ber_post": (eq + missed * 8 * info_bytes * 0.5) / max(bq + missed * 8 * info_bytes, 1),
                     "fer": 1.0 - okc / frames, "frames": frames, "bits": bq})
        if progress:
            progress((i + 1) / len(distances))
    return rows


def plot_results(results: Dict[int, List[Row]], x_key: str, title: str, path: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(13, 5))
    floor = 1e-7
    palette = list(plt.cm.tab20.colors[::2]) + list(plt.cm.tab20.colors[1::2])
    for fec, rows in results.items():
        if not rows:
            continue
        x = [r[x_key] for r in rows]
        name = FEC_SCHEMES[fec].name
        line, = a1.semilogy(x, [max(r["ber_post"], floor) for r in rows], "o-", label=name, ms=4,
                            color=palette[fec % len(palette)])
        if fec != 0:
            a1.semilogy(x, [max(r["ber_pre"], floor) for r in rows], ":", color=line.get_color(), lw=1)
        a2.semilogy(x, [max(r["fer"], 1e-4) for r in rows], "o-", label=name, ms=4, color=line.get_color())
    xl = "per-subcarrier SNR Es/N0 (dB)" if x_key == "snr_db" else "distance (m)"
    a1.set(xlabel=xl, ylabel="bit error rate", title="BER after FEC (solid) and before (dotted)", ylim=(floor, 1))
    a2.set(xlabel=xl, ylabel="frame error rate", title="FER", ylim=(1e-4, 1.5))
    for a in (a1, a2):
        a.grid(True, which="both", alpha=0.3)
    a2.legend(fontsize=8, loc="lower left" if x_key == "snr_db" else "upper left")
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def write_csv(results: Dict[int, List[Row]], modulation: int, path: str) -> None:
    keys = None
    with open(path, "w", newline="") as fh:
        w = None
        for fec, rows in results.items():
            for r in rows:
                rec = {"fec_id": fec, "fec": FEC_SCHEMES[fec].name, "modulation": MODULATIONS[modulation], **r}
                if w is None:
                    keys = list(rec)
                    w = csv.DictWriter(fh, fieldnames=keys)
                    w.writeheader()
                w.writerow(rec)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("channel", choices=["awgn", "optical"])
    ap.add_argument("--mod", default="QPSK", help="BPSK, QPSK, 16-QAM or 64-QAM")
    ap.add_argument("--schemes", default="all", help="comma list of short names or ids, e.g. conv12,ldpc12,rsconv")
    ap.add_argument("--snr", default="-2:14:1", help="AWGN sweep start:stop:step in dB; write --snr=-2:14:1 when it starts with a minus")
    ap.add_argument("--distance", default="0.8:3.0:0.2", help="optical sweep start:stop:step (m)")
    ap.add_argument("--frames", type=int, default=0, help="frames per point (default 200 awgn, 20 optical)")
    ap.add_argument("--bytes", type=int, default=0, help="info bytes per frame (default 256 awgn, 1024 optical)")
    ap.add_argument("--hard", action="store_true", help="hard-decision decoding (AWGN only)")
    ap.add_argument("--iterations", type=int, default=50, help="LDPC iterations (max; stops early)")
    ap.add_argument("--fs", type=float, default=10e6, help="sample rate for the optical channel")
    ap.add_argument("--ppm", type=float, default=0.0, help="clock offset for the optical channel")
    ap.add_argument("--fidelity", choices=["fast", "high"], default="fast")
    ap.add_argument("--out", default="fec_out")
    a = ap.parse_args(argv)
    modulation = _mod_id(a.mod)
    schemes = _scheme_ids(a.schemes)
    os.makedirs(a.out, exist_ok=True)
    results: Dict[int, List[Row]] = {}
    tag = f"{a.channel}_{MODULATIONS[modulation].replace('-', '')}"
    for fec in schemes:
        print(f"{FEC_SCHEMES[fec].name} ...", flush=True)
        if a.channel == "awgn":
            rows = simulate_awgn(fec, modulation, _range(a.snr), info_bytes=a.bytes or 256,
                                 max_frames=a.frames or 200, hard=a.hard, iterations=a.iterations)
        else:
            rows = simulate_optical(fec, modulation, _range(a.distance), fs=a.fs, frames=a.frames or 20,
                                    info_bytes=a.bytes or 1024, fidelity=a.fidelity, ppm=a.ppm)
        results[fec] = rows
        for r in rows:
            x = r["snr_db"] if a.channel == "awgn" else r["distance_m"]
            print(f"   {x:6.2f}  BER pre {r['ber_pre']:.2e}  post {r['ber_post']:.2e}  FER {r['fer']:.3f}")
    csv_path = os.path.join(a.out, tag + ".csv")
    png_path = os.path.join(a.out, tag + ".png")
    write_csv(results, modulation, csv_path)
    title = (f"{MODULATIONS[modulation]} over AWGN{' (hard decisions)' if a.hard else ''}" if a.channel == "awgn"
             else f"{MODULATIONS[modulation]} over the optical channel model ({a.fs / 1e6:g} MSPS)")
    plot_results(results, "snr_db" if a.channel == "awgn" else "distance_m", title, png_path)
    print(f"wrote {csv_path} and {png_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
