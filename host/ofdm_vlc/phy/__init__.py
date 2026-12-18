"""DCO-OFDM physical layer for the ofdm_vlc boards (see host/DESIGN.md).

Public API: PhyConfig, Modulator, TxSnapshot, Demodulator, RxFrame, prbs_payload, compute_loading,
MODULATIONS, MOD_BITS, FEC_SCHEMES, FecScheme, PRESETS, FLAG_BERTEST, the MOD_* and FEC_* ids, layout().
"""
from .bitloading import compute_loading, loading_throughput, required_snr_db, uncoded_ber
from .demodulator import Demodulator, RxFrame
from .fec import (FEC_CONV12, FEC_CONV23, FEC_CONV34, FEC_HAMMING74, FEC_LDPC12, FEC_LDPC23, FEC_LDPC34,
                  FEC_LDPC56, FEC_NONE, FEC_REP3, FEC_RS_CONV, FEC_SCHEMES, FecScheme)
from .framing import prbs_payload
from .modulator import Modulator, TxSnapshot
from .params import (FLAG_BERTEST, LOADING_BITS, MOD_16QAM, MOD_64QAM, MOD_BITS, MOD_BPSK, MOD_LOADED, MOD_QPSK,
                     MODULATIONS, PRESETS, Layout, PhyConfig, layout)
from .qam import constellation

__all__ = [
    "PhyConfig", "Layout", "layout", "Modulator", "TxSnapshot", "Demodulator", "RxFrame", "prbs_payload",
    "compute_loading", "loading_throughput", "required_snr_db", "uncoded_ber", "constellation",
    "MODULATIONS", "MOD_BITS", "MOD_BPSK", "MOD_QPSK", "MOD_16QAM", "MOD_64QAM", "MOD_LOADED", "LOADING_BITS",
    "FEC_SCHEMES", "FecScheme", "FEC_NONE", "FEC_REP3", "FEC_HAMMING74", "FEC_CONV12", "FEC_CONV23", "FEC_CONV34",
    "FEC_LDPC12", "FEC_LDPC23", "FEC_LDPC34", "FEC_LDPC56", "FEC_RS_CONV", "PRESETS", "FLAG_BERTEST",
]
