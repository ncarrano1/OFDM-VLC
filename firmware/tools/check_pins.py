#!/usr/bin/env python3
"""Cross-check the firmware pin table (src/board.h) against docs/pinout.md and the KiCad schematic netlist.

  python3 firmware/tools/check_pins.py            # pinout.md + netlist (needs kicad-cli for the netlist part)
  python3 firmware/tools/check_pins.py --no-kicad

Checks, for every row of BOARD_PINS:
  1. pinout.md lists the same signal on the same port/pin, with the same alternate function;
  2. the KiCad netlist connects that MCU pin to the expected net (directly, or through a 33 R series resistor
     for the clock outputs), including the ADC->DCMI bit swap.
Exit status 0 when everything matches.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BOARD_H = ROOT / "firmware" / "src" / "board.h"
PINOUT = ROOT / "docs" / "pinout.md"
SCHEMATIC = ROOT / "hardware" / "ofdm_vlc.kicad_sch"
KICAD_CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"

DCMI_BIT_FOR_ADC_BIT = (5, 6, 7, 9, 4, 8, 3, 2, 1, 0)   # docs/pinout.md, Phase 4 bit swap


def firmware_pins():
    rows = {}
    for m in re.finditer(r"X\((\w+),\s*([A-K]),\s*(\d+),\s*(\w+),\s*(\d+),", BOARD_H.read_text()):
        name, port, pin, mode, af = m.group(1), m.group(2), int(m.group(3)), m.group(4), int(m.group(5))
        rows[name] = (f"P{port}{pin}", mode, af)
    return rows


def pinout_pins():
    """signal -> (port_pin, af or None) from the markdown tables in docs/pinout.md."""
    out = {}
    section_af = None
    for line in PINOUT.read_text().splitlines():
        h = re.match(r"^#+ .*\(AF(\d+)\)", line)
        if line.startswith("#"):
            section_af = int(h.group(1)) if h else None
            continue
        if not line.startswith("|") or "---" in line:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        sig = re.match(r"^([A-Z][A-Z0-9_]*)", cells[0])
        pins = re.match(r"^P([A-K])(\d+)(?:_C)?(?:\.\.P([A-K])(\d+))?$", cells[1])
        if not sig or not pins:
            continue
        af = None
        for c in cells[2:]:
            a = re.search(r"\bAF(\d+)\b", c)
            if a:
                af = int(a.group(1))
                break
        if af is None:
            af = section_af
        name = sig.group(1)
        if pins.group(3):   # a range like DAC_D0..DAC_D7 on PD0..PD7
            base = re.match(r"^([A-Z_]+?)(\d+)\.\.", cells[0])
            first, last = int(pins.group(2)), int(pins.group(4))
            for i, p in enumerate(range(first, last + 1)):
                out[f"{base.group(1)}{int(base.group(2)) + i}"] = (f"P{pins.group(1)}{p}", af)
        else:
            out[name] = (f"P{pins.group(1)}{pins.group(2)}", af)
    return out


def expected_net(name: str) -> str:
    """Net-name suffix each firmware pin must reach (after any series resistor)."""
    m = re.match(r"DCMI_D(\d)$", name)
    if m:
        return f"ADC_D{DCMI_BIT_FOR_ADC_BIT.index(int(m.group(1)))}"
    return {"MCO1": "MCO_24M", "DCMI_PIXCLK": "ADC_CLK", "RX_GATE": "DCMI_VSYNC"}.get(name, name)


def kicad_nets():
    """port_pin -> list of net names reachable from that MCU pin (direct net, and through a 2-pin resistor)."""
    with tempfile.TemporaryDirectory() as td:
        xml = Path(td) / "net.xml"
        subprocess.run([KICAD_CLI, "sch", "export", "netlist", "--format", "kicadxml", "-o", str(xml),
                        str(SCHEMATIC)], check=True, capture_output=True)
        root = ET.parse(xml).getroot()
    pin_net, comp_nets = {}, {}
    for net in root.iter("net"):
        for node in net.iter("node"):
            comp_nets.setdefault(node.get("ref"), {})[node.get("pin")] = net.get("name")
            if node.get("ref") == "U1":
                f = node.get("pinfunction") or ""
                m = re.match(r"P([A-K])(\d+)", f)
                if m:
                    pin_net[f"P{m.group(1)}{m.group(2)}"] = net.get("name")
    reach = {}
    for pp, net in pin_net.items():
        names = [net]
        for ref, pins in comp_nets.items():   # follow a series resistor (R7, R11, R12)
            if ref.startswith("R") and len(pins) == 2 and net in pins.values() and net.startswith("Net-("):
                names += [n for n in pins.values() if n != net]
        reach[pp] = names
    return reach


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-kicad", action="store_true", help="skip the KiCad netlist comparison")
    args = ap.parse_args()

    fw, doc = firmware_pins(), pinout_pins()
    errors = 0
    print(f"{len(fw)} firmware pins, {len(doc)} pins in docs/pinout.md")
    for name, (pp, mode, af) in fw.items():
        if name not in doc:
            print(f"  FAIL {name}: not in docs/pinout.md")
            errors += 1
            continue
        dpp, daf = doc[name]
        if dpp != pp:
            print(f"  FAIL {name}: firmware {pp}, pinout.md {dpp}")
            errors += 1
        if mode == "AF" and daf is not None and daf != af:
            print(f"  FAIL {name}: firmware AF{af}, pinout.md AF{daf}")
            errors += 1
        if mode == "AF" and daf is None:
            print(f"  note {name}: pinout.md gives no AF number for {pp}")
    print("pinout.md:", "OK" if not errors else f"{errors} mismatches")

    if not args.no_kicad:
        if not Path(KICAD_CLI).exists() and not shutil.which("kicad-cli"):
            print("kicad-cli not found: netlist check skipped")
        else:
            reach = kicad_nets()
            nerr = 0
            for name, (pp, mode, af) in fw.items():
                want = expected_net(name)
                nets = reach.get(pp, [])
                if not any(n.split("/")[-1] == want for n in nets):
                    print(f"  FAIL {name} ({pp}): expected net {want}, schematic has {nets or 'nothing'}")
                    nerr += 1
            print("KiCad netlist:", "OK" if not nerr else f"{nerr} mismatches")
            errors += nerr
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
