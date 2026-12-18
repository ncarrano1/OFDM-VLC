"""PHY parameters, subcarrier layout, modulation ids and presets."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, Tuple

import numpy as np

# ---------------------------------------------------------------- modulation ids (header field, 3 bits)
MOD_BPSK = 0
MOD_QPSK = 1
MOD_16QAM = 2
MOD_64QAM = 3
MOD_LOADED = 7
MODULATIONS: Dict[int, str] = {MOD_BPSK: "BPSK", MOD_QPSK: "QPSK", MOD_16QAM: "16-QAM", MOD_64QAM: "64-QAM",
                               MOD_LOADED: "bit-loaded"}
MOD_BITS: Dict[int, int] = {MOD_BPSK: 1, MOD_QPSK: 2, MOD_16QAM: 4, MOD_64QAM: 6}
LOADING_BITS = (0, 1, 2, 4, 6)          # allowed bits per subcarrier in a bit-loading table
MOD_FOR_BITS = {1: MOD_BPSK, 2: MOD_QPSK, 4: MOD_16QAM, 6: MOD_64QAM}

# ---------------------------------------------------------------- header flags (4 bits)
FLAG_BERTEST = 0x1   # payload is prbs_payload(seq, length): the receiver measures pre/post-FEC BER
FLAG_LINK_SRC = 0x8  # reserved for the link layer: the sending node's source bit (link/node.py FLAG_SRC)

HEADER_VERSION = 1
MAX_LENGTH = (1 << 14) - 1   # header length field is 14 bits


@dataclass
class PhyConfig:
    n_fft: int = 256
    n_cp: int = 32
    k_first: int = 3          # lowest used subcarrier (3 * fs/256 = 117 kHz at 10 MSPS; AC coupling below)
    k_last: int = 116         # highest used subcarrier (4.53 MHz at 10 MSPS)
    n_pilots: int = 9
    bias_code: int = 128      # DCO bias (DAC code)
    rms_codes: float = 36.0   # RMS of the OFDM waveform in DAC codes (clipped at 0 and 255)
    max_payload: int = 8192   # bytes per frame

    def key(self) -> Tuple[int, int, int, int, int]:
        return (self.n_fft, self.n_cp, self.k_first, self.k_last, self.n_pilots)


class Layout:
    """Everything derived from a PhyConfig that both ends must agree on."""

    def __init__(self, n_fft: int, n_cp: int, k_first: int, k_last: int, n_pilots: int):
        if n_fft % 4 or not (1 <= k_first < k_last < n_fft // 2):
            raise ValueError("bad subcarrier band")
        self.n_fft, self.n_cp = n_fft, n_cp
        self.sym_len = n_fft + n_cp
        self.used = np.arange(k_first, k_last + 1)
        self.n_used = self.used.size
        if n_pilots:
            lo, hi = k_first + 4, k_last - 5
            self.pilots = np.unique(np.round(np.linspace(lo, hi, n_pilots)).astype(int))
        else:
            self.pilots = np.zeros(0, int)
        self.data = np.setdiff1d(self.used, self.pilots)
        self.n_data = self.data.size
        self.pilot_pos = np.searchsorted(self.used, self.pilots)     # index into `used`
        self.data_pos = np.searchsorted(self.used, self.data)
        # STF: every 4th subcarrier -> period n_fft/4 in time; 5 periods long
        self.stf_k = self.used[self.used % 4 == 0]
        self.stf_period = n_fft // 4
        self.stf_len = 5 * self.stf_period
        self.ltf_cp = 2 * n_cp
        self.ltf_len = self.ltf_cp + 2 * n_fft
        self.n_sig_sym = 2
        self.sig_len = self.n_sig_sym * self.sym_len
        self.preamble_len = self.stf_len + self.ltf_len + self.sig_len
        # FFT window starts this many samples early, inside the cyclic prefix
        self.backoff = min(6, n_cp // 4)
        # time-domain normalisation: irfft of unit-power subcarriers on all used bins has this RMS
        self.sigma_ref = np.sqrt(2.0 * self.n_used) / n_fft
        # Schmidl-Cox detector
        self.sc_lag = self.stf_period
        self.sc_win = 2 * self.stf_period


@lru_cache(maxsize=8)
def layout_for(key: Tuple[int, int, int, int, int]) -> Layout:
    return Layout(*key)


def layout(cfg: PhyConfig) -> Layout:
    return layout_for(cfg.key())


# ---------------------------------------------------------------- presets: name -> (modulation, fec)
# FEC ids are defined in phy/fec/__init__.py; repeated here as plain ints to avoid an import cycle.
PRESETS: Dict[str, Tuple[int, int]] = {
    "max-range": (MOD_BPSK, 3),     # BPSK, convolutional r=1/2
    "robust": (MOD_QPSK, 3),        # QPSK, convolutional r=1/2
    "balanced": (MOD_16QAM, 3),     # 16-QAM, convolutional r=1/2
    "fast": (MOD_64QAM, 5),         # 64-QAM, convolutional r=3/4
    "ldpc": (MOD_16QAM, 6),         # 16-QAM, LDPC r=1/2
    "uncoded": (MOD_QPSK, 0),       # QPSK, no FEC
}
