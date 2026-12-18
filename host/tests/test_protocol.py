"""protocol.py must mirror firmware/src/protocol.h exactly, and the RX sample format must match docs/pinout.md."""
import re
import struct
from pathlib import Path

import numpy as np
import pytest

from ofdm_vlc import protocol as P

ROOT = Path(__file__).resolve().parents[2]
HEADER = (ROOT / "firmware" / "src" / "protocol.h").read_text()


def header_defines():
    out = {}
    for name, val in re.findall(r"^#define\s+OVLC_(\w+)\s+\(?(0x[0-9A-Fa-f]+|\d+)u?\)?", HEADER, re.M):
        out[name] = int(val, 0)
    return out


def test_every_define_matches():
    defs = header_defines()
    assert len(defs) >= 54
    missing = [n for n in defs if not hasattr(P, n)]
    assert not missing, f"protocol.py lacks {missing}"
    wrong = {n: (v, getattr(P, n)) for n, v in defs.items() if getattr(P, n) != v}
    assert not wrong, f"values differ (header, python): {wrong}"


C_TYPES = {"uint8_t": ("B", 1), "uint16_t": ("H", 2), "int16_t": ("h", 2), "uint32_t": ("I", 4), "char": ("s", 1)}


def c_struct_codes(name):
    body = re.search(r"typedef struct __attribute__\(\(packed\)\) \{([^{}]*)\}\s*" + name + ";", HEADER).group(1)
    codes = ""
    for ctype, field, count in re.findall(r"^\s*(\w+)\s+(\w+)(?:\[(\d+)\])?;", body, re.M):
        code, _ = C_TYPES[ctype]
        n = int(count) if count else 1
        codes += f"{n}s" if code == "s" else code * n
    return codes


def expand(fmt):
    out = ""
    for count, code in re.findall(r"(\d*)([a-zA-Z])", fmt.lstrip("<")):
        if code == "s":
            out += f"{count}s"
        else:
            out += code * (int(count) if count else 1)
    return out


@pytest.mark.parametrize("cname, fmt, size", [("ovlc_info_t", P._INFO_FMT, P.INFO_SIZE),
                                              ("ovlc_status_t", P._STATUS_FMT, P.STATUS_SIZE)])
def test_struct_layouts_match(cname, fmt, size):
    assert expand(fmt) == c_struct_codes(cname)
    assert struct.calcsize(fmt) == size


def test_bit_map_matches_pinout_doc():
    doc = (ROOT / "docs" / "pinout.md").read_text()
    row = re.search(r"^\| DCMI bit\s*\|(.*)\|\s*$", doc, re.M).group(1)
    assert tuple(int(x) for x in row.split("|")) == P.DCMI_BIT_FOR_ADC_BIT
    # and the host LUT one-liner printed in pinout.md gives the same table
    lut = [sum(((w >> m) & 1) << k for k, m in enumerate([5, 6, 7, 9, 4, 8, 3, 2, 1, 0])) for w in range(1024)]
    assert np.array_equal(P.ADC_FROM_DCMI, np.array(lut))


def test_luts_are_inverse_permutations():
    w = np.arange(1024)
    assert np.array_equal(P.DCMI_FROM_ADC[P.ADC_FROM_DCMI[w]], w)
    assert sorted(P.ADC_FROM_DCMI.tolist()) == list(range(1024))


def test_rx_block_round_trip_and_gaps():
    rng = np.random.default_rng(1)
    blocks = [rng.integers(0, 1024, P.RX_BLOCK_SAMPLES) for _ in range(4)]
    raw = np.concatenate([P.encode_rx_block(blocks[0], 30), P.encode_rx_block(blocks[1], 31),
                          P.encode_rx_block(blocks[2], 3),                        # jump: 0..2 lost
                          P.encode_rx_block(blocks[3], 4, discontinuity=True)])
    codes, gaps, nxt = P.decode_rx_blocks(raw, 30)
    assert np.array_equal(codes, np.concatenate(blocks))
    assert gaps == [False, False, True, True]
    assert nxt == 5
    assert raw[1] >> 10 == 0  # only the first sample of a block carries a tag


def test_info_status_round_trip():
    info = P.DeviceInfo(P.INFO_MAGIC, 1, 0x0100, (1, 2, 3), 0x450, 0x2003, 480_000_000, 240_000_000, 60_000_000, 2,
                        12, 48, 0x17, 16384, 16384, 8, 16, "2026-12-18")
    assert P.DeviceInfo.unpack(info.pack()) == info
    assert info.serial == "000000010000000200000003"
    st = P.DeviceStatus(*range(20))
    assert P.DeviceStatus.unpack(st.pack()) == st


def test_led_current_model():
    assert P.led_current_ma(0) == pytest.approx(2.0)
    assert P.led_current_ma(255) == pytest.approx(53.2)
    assert float(P.led_current_ma(255)) < 60.0  # never above the LED's 60 mA rating
    assert P.isense_mv(128) == pytest.approx(277, abs=1)
