"""Finds the PHY API (DESIGN.md names) wherever the phy package defines it.

The link layer, apps and GUI only use the names listed in REQUIRED / OPTIONAL. `load_phy()` returns them as one
namespace, looking in `ofdm_vlc.phy` first and then in its submodules. Tests pass a fake namespace instead.
"""
from __future__ import annotations

import importlib
import pkgutil
from types import SimpleNamespace
from typing import Dict, Optional, Tuple

REQUIRED = ("Modulator", "Demodulator", "PhyConfig", "prbs_payload", "FLAG_BERTEST", "MODULATIONS", "FEC_SCHEMES")
OPTIONAL = ("PRESETS", "compute_loading", "RxFrame", "TxSnapshot")

_cache: Optional[SimpleNamespace] = None


def load_phy(refresh: bool = False) -> SimpleNamespace:
    global _cache
    if _cache is not None and not refresh:
        return _cache
    pkg = importlib.import_module("ofdm_vlc.phy")
    found: Dict[str, object] = {}
    for name in REQUIRED + OPTIONAL:
        if hasattr(pkg, name):
            found[name] = getattr(pkg, name)
    missing = [n for n in REQUIRED + OPTIONAL if n not in found]
    if missing and hasattr(pkg, "__path__"):
        for info in pkgutil.iter_modules(pkg.__path__):
            try:
                mod = importlib.import_module(f"ofdm_vlc.phy.{info.name}")
            except Exception:
                continue
            for name in list(missing):
                if hasattr(mod, name):
                    found[name] = getattr(mod, name)
                    missing.remove(name)
            if not missing:
                break
    still = [n for n in REQUIRED if n not in found]
    if still:
        raise ImportError(f"ofdm_vlc.phy does not provide {', '.join(still)} yet")
    found.setdefault("PRESETS", {})
    found.setdefault("compute_loading", None)
    _cache = SimpleNamespace(**found)
    return _cache


def phy_available() -> bool:
    try:
        load_phy()
        return True
    except Exception:
        return False


def modulation_name(phy: SimpleNamespace, modulation: int) -> str:
    return str(phy.MODULATIONS.get(modulation, f"mod{modulation}"))


def fec_name(phy: SimpleNamespace, fec: int) -> str:
    s = phy.FEC_SCHEMES.get(fec)
    if s is None:
        return f"fec{fec}"
    return str(getattr(s, "name", s))


def scheme_name(phy: SimpleNamespace, scheme: Tuple[int, int]) -> str:
    return f"{modulation_name(phy, scheme[0])} / {fec_name(phy, scheme[1])}"


def fec_rate(phy: SimpleNamespace, fec: int) -> float:
    s = phy.FEC_SCHEMES.get(fec)
    try:
        return float(getattr(s, "rate"))
    except Exception:
        return 1.0
