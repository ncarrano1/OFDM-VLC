"""BER test and FEC lab.

BER test: the transmitting node sends PRBS frames (PHY flag BERTEST, payload = prbs_payload(seq, length)); the
receiving node knows the payload from the sequence number and measures pre-FEC BER (hard decisions of the coded
bits), post-FEC BER and frame error rate (CRC failures + frames never detected).

FEC lab: the same frames, cycling round-robin through several (modulation, FEC) pairs, so every code sees the
same channel at the same moment. The receiver's table compares them: pre-FEC BER, post-FEC BER, FER, SNR and the
net rate each would give with the whole airtime. `run_waterfall()` launches tools/fec_explorer.py (offline
BER/FER-vs-SNR curves over AWGN and the optical channel model) when it exists.
"""
from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from ..link.phyapi import fec_rate, scheme_name

Scheme = Tuple[int, int]
TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"


def default_lab_schemes(phy) -> List[Scheme]:
    """Every FEC scheme the PHY offers, on QPSK (or the first modulation)."""
    mod = 1 if 1 in phy.MODULATIONS else sorted(phy.MODULATIONS)[0]
    return [(mod, fid) for fid in sorted(phy.FEC_SCHEMES)]


def parse_scheme(text: str, phy) -> Scheme:
    """'QPSK/conv r=1/2', '1,3', 'qpsk:3' -> (modulation, fec)."""
    t = text.strip()
    for sep in (",", ":", "/"):
        if sep in t:
            a, b = t.split(sep, 1)
            break
    else:
        raise ValueError(f"scheme {text!r}: use MOD,FEC (ids or names)")

    def pick(tok: str, table: Dict[int, object], what: str) -> int:
        tok = tok.strip()
        if tok.isdigit():
            if int(tok) in table:
                return int(tok)
            raise ValueError(f"no {what} id {tok}")
        low = tok.lower().replace(" ", "")
        for k, v in table.items():
            name = str(getattr(v, "name", v)).lower().replace(" ", "")
            if name == low or name.startswith(low):
                return int(k)
        raise ValueError(f"unknown {what} {tok!r}")
    return pick(a, phy.MODULATIONS, "modulation"), pick(b, phy.FEC_SCHEMES, "FEC")


def table_rows(snapshot, phy, bertest_only: bool = True) -> List[dict]:
    """One row per (modulation, FEC) seen; by default only schemes that carried BER-test frames."""
    rows = []
    for scheme, st in sorted(snapshot.schemes.items()):
        if bertest_only and not (st.bt_frames or st.frames_missed):
            continue
        rows.append(dict(scheme=scheme, name=scheme_name(phy, scheme), rate=fec_rate(phy, scheme[1]),
                         frames=st.frames, ok=st.frames_ok, crc_fail=st.frames_crc_fail, missed=st.frames_missed,
                         fer=st.fer, ber_pre=st.ber_pre, ber_post=st.ber_post, snr=st.snr_db,
                         goodput=st.goodput_full_bps, bits_post=st.bits_post))
    return rows


def _fmt(x: float, kind: str) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "-"
    if kind == "ber":
        return "0" if x == 0 else f"{x:.2e}"
    if kind == "pct":
        return f"{100 * x:.1f}%"
    if kind == "db":
        return f"{x:.1f}"
    if kind == "mbps":
        return f"{x / 1e6:.2f}"
    return str(x)


def format_table(rows: Sequence[dict]) -> str:
    head = f"{'scheme':32s} {'rate':>5s} {'frames':>7s} {'FER':>7s} {'BER pre':>9s} {'BER post':>9s} {'SNR dB':>7s} {'Mb/s*':>6s}"
    lines = [head, "-" * len(head)]
    for r in rows:
        lines.append(f"{r['name'][:32]:32s} {r['rate']:5.2f} {r['frames']:7d} {_fmt(r['fer'], 'pct'):>7s} "
                     f"{_fmt(r['ber_pre'], 'ber'):>9s} {_fmt(r['ber_post'], 'ber'):>9s} {_fmt(r['snr'], 'db'):>7s} "
                     f"{_fmt(r['goodput'], 'mbps'):>6s}")
    lines.append("* net payload rate with the whole airtime")
    return "\n".join(lines)


def fec_explorer_path() -> Optional[Path]:
    p = TOOLS_DIR / "fec_explorer.py"
    return p if p.exists() else None


def waterfall_cmd(channel: str, modulation: str, fec_ids: Sequence[int], out_dir: str,
                  python: str = sys.executable, frames: int = 0) -> List[str]:
    """Command line for tools/fec_explorer.py: BER/FER vs SNR (awgn) or vs distance (optical) for the given codes.
    It writes <out_dir>/<channel>_<modulation>.png and .csv."""
    p = fec_explorer_path()
    if p is None:
        raise FileNotFoundError("tools/fec_explorer.py is not available")
    cmd = [python, str(p), channel, "--mod", modulation, "--out", str(out_dir)]
    if fec_ids:
        cmd += ["--schemes", ",".join(str(int(i)) for i in fec_ids)]
    if frames:
        cmd += ["--frames", str(int(frames))]
    return cmd


def waterfall_png(channel: str, modulation: str, out_dir: str) -> Path:
    return Path(out_dir) / f"{channel}_{modulation}.png"


def run_waterfall(channel: str, modulation: str, fec_ids: Sequence[int], out_dir: str,
                  python: str = sys.executable, frames: int = 0) -> subprocess.Popen:
    """Start tools/fec_explorer.py in the background."""
    cmd = waterfall_cmd(channel, modulation, fec_ids, out_dir, python, frames)
    return subprocess.Popen(cmd, cwd=str(fec_explorer_path().parent.parent), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
