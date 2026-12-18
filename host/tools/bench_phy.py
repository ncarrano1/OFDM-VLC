#!/usr/bin/env python3
"""Throughput of the PHY on this computer: Modulator and Demodulator in mega-samples per second.

Run from host/:  python3 tools/bench_phy.py [--all] [--frames 8] [--bytes 8192] [--preset fast --preset ldpc]
Real time at the board's default rate needs >= 10 MSPS (20 MSPS at the fastest rate). The table also gives the
info bit rate each combination carries at 10 MSPS (8 KB frames, preamble included). --preset measures only the
named PRESETS (e.g. fast = 64-QAM conv 3/4, ldpc = 16-QAM LDPC 1/2).
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ofdm_vlc.phy import (FEC_SCHEMES, MOD_16QAM, MOD_64QAM, MOD_BPSK, MOD_QPSK, MODULATIONS,  # noqa: E402
                          PRESETS, Demodulator, Modulator)

DEFAULT_FEC = ("none", "conv12", "conv34", "ldpc12", "ldpc34", "rsconv")


def run(modulation: int, fec: int, frames: int, nbytes: int, rng) -> tuple:
    mod = Modulator()
    pls = [rng.bytes(nbytes) for _ in range(frames)]
    mod.frame(pls[0], modulation, fec, seq=0)               # warm-up (numba, caches)
    t0 = time.perf_counter()
    parts = [mod.frame(p, modulation, fec, seq=i) for i, p in enumerate(pls)]
    t_mod = time.perf_counter() - t0
    stream = np.concatenate(parts + [mod.idle(5000)])
    rx = np.clip(np.rint(512 - 2.0 * (stream.astype(float) - 128) + rng.randn(stream.size)), 0, 1023).astype(np.int16)
    Demodulator().feed(rx[: min(rx.size, 300000)])          # warm-up (numba, caches)
    best = 1e9
    ok = 0
    for _ in range(2):
        dem = Demodulator()
        t0 = time.perf_counter()
        out = []
        for a in range(0, rx.size, 65536):
            out += dem.feed(rx[a:a + 65536])
        best = min(best, time.perf_counter() - t0)
        ok = sum(f.ok for f in out)
    mbps = 8 * nbytes * frames / (stream.size / 10e6) / 1e6
    return stream.size / t_mod / 1e6, rx.size / best / 1e6, ok, mbps


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="every FEC scheme (default: a representative set)")
    ap.add_argument("--frames", type=int, default=8)
    ap.add_argument("--bytes", type=int, default=8192)
    ap.add_argument("--preset", action="append", choices=sorted(PRESETS), help="only this preset (repeatable)")
    a = ap.parse_args(argv)
    fecs = sorted(FEC_SCHEMES) if a.all else [k for k, v in FEC_SCHEMES.items() if v.short in DEFAULT_FEC]
    if a.preset:
        pairs = [(PRESETS[p], p) for p in a.preset]
    else:
        pairs = [((m, f), "") for m in (MOD_BPSK, MOD_QPSK, MOD_16QAM, MOD_64QAM) for f in fecs]
    rng = np.random.RandomState(0)
    try:
        load = os.getloadavg()[0]
    except OSError:
        load = float("nan")
    print(f"load average {load:.1f} (other work on the machine lowers these numbers)")
    print(f"{'modulation':10s} {'FEC':26s} {'mod MSPS':>9s} {'demod MSPS':>11s} {'Mb/s @10MSPS':>13s}  frames ok")
    for (m, f), name in pairs:
        tm, td, ok, mbps = run(m, f, a.frames, a.bytes, rng)
        flag = "" if td >= 10 else "  < real time at 10 MSPS"
        tag = f"  (preset {name})" if name else ""
        print(f"{MODULATIONS[m]:10s} {FEC_SCHEMES[f].name:26s} {tm:9.1f} {td:11.1f} {mbps:13.2f}  "
              f"{ok}/{a.frames}{flag}{tag}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
