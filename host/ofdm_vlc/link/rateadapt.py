"""Automatic modulation and coding (rate adaptation), like Wi-Fi's MCS selection.

A ladder of modes, slowest to fastest, each with the SNR it needs. The transmitter climbs or descends it from what
the far end reports about our light once a second (LINK_REPORT, so the link must be duplex):

  - SNR picks the rung: the fastest mode whose threshold is below the reported average SNR. Climbing needs UP_MARGIN_DB
    on two reports in a row, descending happens at once below DOWN_MARGIN_DB. The gap stops flapping at a boundary.
  - Frame errors correct the SNR table (outer loop): real channels differ from the one the thresholds were measured on.
    Losing over 10 % of the frames steps down and raises every threshold by 1 dB; clean reports slowly take that back.
    A rung that failed soon after climbing to it is left alone for 10 s, then 20, 40, 80.
  - Silence means the far end cannot hear us (or cannot answer): one rung down every 2 s, to the most robust mode.

Thresholds: average subcarrier SNR for about 1..5 % loss of 2 KB frames over the simulated optical channel at 10 MSPS
(tools/fec_explorer.py optical). LDPC beats the convolutional code of the same rate by 1 to 2 dB, so the ladder uses it.
At low SNR long frames are lost to timing drift rather than to the modulation, so the lowest rungs send short frames."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

Scheme = Tuple[int, int]

UP_MARGIN_DB = 1.5
DOWN_MARGIN_DB = 0.3
UP_REPORTS = 2
BAD_FER = 0.10
GOOD_FER = 0.01
MIN_FRAMES = 5           # frames in this mode since the last report before its loss counts
SILENCE_S = 4.0
SILENCE_STEP_S = 2.0
HOLD_S, HOLD_MAX_S = 10.0, 80.0
OFFSET_MAX = 6.0


@dataclass(frozen=True)
class Rung:
    mod: int
    fec: int
    snr_db: float
    max_payload: int = 8192

    @property
    def scheme(self) -> Scheme:
        return self.mod, self.fec


LDPC_LADDER = (
    Rung(0, 6, 2.8, 512),        # BPSK    LDPC 1/2
    Rung(1, 6, 5.0, 1024),       # QPSK    LDPC 1/2
    Rung(1, 8, 6.0, 2048),       # QPSK    LDPC 3/4
    Rung(2, 6, 8.2),             # 16-QAM  LDPC 1/2
    Rung(2, 7, 10.8),            # 16-QAM  LDPC 2/3
    Rung(2, 8, 11.8),            # 16-QAM  LDPC 3/4
    Rung(3, 7, 15.8),            # 64-QAM  LDPC 2/3
    Rung(3, 8, 17.6),            # 64-QAM  LDPC 3/4
    Rung(3, 9, 19.2),            # 64-QAM  LDPC 5/6
)
CONV_LADDER = (                  # for a PHY without LDPC
    Rung(0, 3, 3.5, 512), Rung(1, 3, 5.1, 1024), Rung(1, 5, 7.3, 2048), Rung(2, 3, 10.9), Rung(2, 5, 13.6),
    Rung(3, 5, 19.6))


def ladder_for(phy) -> List[Rung]:
    for lad in (LDPC_LADDER, CONV_LADDER):
        if all(r.fec in phy.FEC_SCHEMES and r.mod in phy.MODULATIONS for r in lad):
            return list(lad)
    raise RuntimeError("the PHY has none of the codes automatic mode needs")


class RateController:
    """Pure logic (no threads, clock passed in). on_report() and tick() return the new rung index or None."""

    def __init__(self, ladder: List[Rung], start: Scheme, now: float):
        self.ladder = list(ladder)
        # start on the matching rung, or low: 16-QAM r=1/2 at most until the first report
        self.i = next((k for k, r in enumerate(self.ladder) if r.scheme == start), 1)
        self.offset_db = 0.0
        self.snr_db = float("nan")
        self.reason = "waiting for the far end's report"
        self._ups = 0
        self._counts: Dict[str, Tuple[float, float]] = {}    # "mod,fec" -> frames, frames lost (far end totals)
        self._seen = False
        self._last_report = now
        self._last_step = now
        self._climbed_at = -math.inf
        self._hold: Dict[int, Tuple[float, float]] = {}     # rung -> (not before, last hold length)

    @property
    def rung(self) -> Rung:
        return self.ladder[self.i]

    def _best(self, margin: float, now: float, skip_held: bool) -> int:
        """Fastest rung the reported SNR supports with this margin (0 if none does)."""
        best = 0
        for k, r in enumerate(self.ladder):
            if skip_held and k > self.i and now < self._hold.get(k, (0.0, 0.0))[0]:
                break
            if self.snr_db >= r.snr_db + self.offset_db + margin:
                best = k
        return best

    def _move(self, k: int, now: float, reason: str) -> Optional[int]:
        k = max(0, min(k, len(self.ladder) - 1))
        self._ups = 0
        self.reason = reason
        if k == self.i:
            return None
        if k > self.i:
            self._climbed_at = now
        self.i, self._last_step = k, now
        return k

    def _loss(self, report: dict) -> Optional[float]:
        """Frame loss of the current mode since the previous report, or None when too few frames were seen."""
        out = None
        for key, v in (report.get("schemes") or {}).items():
            fer = float(v[1]) if v[1] is not None else float("nan")
            if not math.isfinite(fer):
                continue
            n, bad = float(v[0]), float(v[0]) * fer
            first = key not in self._counts
            n0, bad0 = self._counts.get(key, (0.0, 0.0))
            self._counts[key] = (n, bad)
            if key != f"{self.rung.mod},{self.rung.fec}" or n < n0 or (first and not self._seen):
                continue                              # other mode, statistics reset, or history from before we started
            if n - n0 >= MIN_FRAMES:
                out = min(1.0, max(0.0, bad - bad0) / (n - n0))
        self._seen = True
        return out

    def on_report(self, report: dict, now: float) -> Optional[int]:
        self._last_report = now
        fer = self._loss(report)
        snr = report.get("snr_avg")
        if snr is None or not math.isfinite(float(snr)):
            return None
        self.snr_db = float(snr)
        if fer is not None and fer > BAD_FER:
            if now - self._climbed_at < 10.0:         # this rung failed soon after climbing: wait longer each time
                last = self._hold.get(self.i, (0.0, 0.0))[1]
                hold = min(HOLD_MAX_S, 2 * last if last else HOLD_S)
                self._hold[self.i] = (now + hold, hold)
            self.offset_db = min(OFFSET_MAX, self.offset_db + 1.0)
            k = min(self.i - 1, self._best(DOWN_MARGIN_DB, now, False))
            return self._move(k, now, f"{100 * fer:.0f} % of the frames lost")
        if fer is not None and fer < GOOD_FER:
            self.offset_db = max(0.0, self.offset_db - 0.05)     # only undoes earlier penalties
        k = self._best(DOWN_MARGIN_DB, now, False)
        if k < self.i:
            return self._move(k, now, "SNR fell")
        k = self._best(UP_MARGIN_DB, now, True)
        if k > self.i:
            self._ups += 1
            self.reason = "about to step up"
            if self._ups >= UP_REPORTS:
                return self._move(k, now, "SNR allows more")
        else:
            self._ups = 0
            self.reason = "steady"
        return None

    def pause(self, now: float) -> None:
        """The transmitter is off: no reports are expected."""
        self._last_report = now

    def tick(self, now: float) -> Optional[int]:
        """Call regularly: steps down while the far end is silent."""
        if now - self._last_report > SILENCE_S and now - self._last_step > SILENCE_STEP_S:
            return self._move(self.i - 1, now, "no report from the far end")
        return None

    def describe(self) -> str:
        if not math.isfinite(self.snr_db):
            return self.reason
        s = f"far end SNR {self.snr_db:.1f} dB, {self.reason}"
        if self.i + 1 < len(self.ladder):
            s += f"; next step at {self.ladder[self.i + 1].snr_db + self.offset_db + UP_MARGIN_DB:.1f} dB"
        return s
