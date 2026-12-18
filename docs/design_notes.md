# ofdm_vlc design notes

## Phase 1: parts and stock (2026-12-17)

Stock and prices come from the KiCad MCP server's **local JLCPCB snapshot database**, not a live API lookup.
Re-check stock on jlcpcb.com right before ordering.
Need per part: 2 boards (×4 for the LEDs), plus a few for attrition.

| # | Ref | Part | LCSC | Type | Stock | Unit $ (1+) | Need |
|---|---|---|---|---|---|---|---|
| 1 | U1 | STM32H750VBT6 LQFP-100 | C404010 | Extended | 1,408 | 7.99 | 2 |
| 2 | U2 | USB3300-EZK-TR QFN-32 | C108383 | Extended | 16,576 | 1.47 | 2 |
| 3 | Y1 | TAXM24M4RFBCCT2T 24 MHz 3225, 12 pF, 30 Ω, ±10 ppm | C164058 | Extended | 70,917 | 0.07 | 2 |
| 4 | U3 | MS9708 TSSOP-28 | C1509022 | Extended | 1,780 | 1.60 | 2 |
| 5 | U4 | MS9280 SSOP-28 | C1509021 | Extended | 802 | 1.55 | 2 |
| 6 | U5 | OPA2365AIDR SOIC-8 | C130011 | Extended | 6,255 | 1.39 | 2 |
| 7 | D1-D4 | JNJ-LTJR0106W15 red 2835 15° | C7500163 | Extended | 38,045 | 0.08 | 8 |
| 8 | D5 | BPW 34 S | C2900590 | Extended | 2,614 | 0.93 | 2 |
| 9 | J1 | HRO TYPE-C-31-M-12, 16-pin USB-C | C165948 | Extended | 367,975 | 0.19 | 2 |
| 10 | J2 | PZ127VS-12-10-H10-A38, 2x5 1.27 mm SMD male | C2935458 | Extended | 46,511 | 0.16 | 2 |
| — | Q1 | MMBT2222A | C8512 | Basic | 589,927 | 0.02 | 2 |
| — | U6, U7 | AMS1117-3.3 | C6186 | Basic | 1,139,974 | 0.21 | 4 |

Extended-part count: **10** (limit 10). No second crystal is needed (see pinout.md, open question 1).

### Why these picks
- **Crystal:** JLCPCB has **no Basic 24 MHz crystal**. The Basic crystals are 8, 12, 16 and 25 MHz plus 32.768 kHz,
  and the USB3300 only accepts 24 MHz. C164058 was the cheapest 3225 part with deep stock.
  Its 12 pF load and 30 Ω ESR give the H750 HSE oscillator good gain margin.
  Load caps ≈ 2 × (12 pF − ~3 pF stray) ≈ 18 pF. Pick the nearest Basic value in Phase 3.
- **USB-C:** C165948 is the most common 16-pin USB 2.0 receptacle at JLCPCB: 368k in stock, $0.19.
  JLCPCB lists it as SMD. Its four shell tabs go into plated slots and are reflow-soldered.
  This is how JLCPCB assembles it on Economic PCBA, but it does need plated slots in the board.
- **SWD header:** C2935458 is the cheapest 2x5 1.27 mm SMD **male** vertical header, with 46k in stock.
  It is unshrouded, so pin 1 must be clear on the silkscreen.
  A keyed shrouded alternative is X1270WVS-2x05B-9TV01 (C2962219, $0.62).

### Cost check vs bom_targets.csv (per board, 1+ pricing)
The ten extended parts (four LEDs) come to $15.67, against a $16.15 target. The crystal ($0.07 vs $0.20), header ($0.16 vs $0.50)
and USB-C ($0.19 vs $0.20) all came in under target. Add $30 of extended-part setup fees per order
(10 × $3, shared by both boards).

## Phase 2: spec issues found before simulation (2026-12-17)

### Issue A: one MMBT2222A cannot meet the 150 mW limit
LED forward voltage (datasheet): 1.8 V typ / 2.4 V max at 20 mA, 2.0 V typ / 2.6 V max at 60 mA.
For the driver to stay linear at 240 mA (Vce ≥ 0.6 V) with VBUS = 4.6 V at the board and VF max,
the total series resistance (Rdrop + Rsense + Rballast/4) can be at most **5.6 Ω**.
With that resistance, a single transistor dissipates:

| Case | P_Q at 120 mA bias | P_Q max over 0–240 mA |
|---|---|---|
| VBUS 5.0 V, typ VF | 293 mW | 384 mW |
| VBUS 5.25 V, low VF | 335 mW | 468 mW |

A larger dropping resistor lowers the dissipation, but then the worst-case LED saturates the transistor
before 240 mA, so the two requirements conflict. The only Basic power NPN is the D882
(SOT-89, 500 mW, fT 50 MHz, large Cob), which puts the 5 MHz bandwidth at risk.
**Proposed fix:** one MMBT2222A per LED (4 × C8512, Basic), each with its own emitter sense resistor.
The op-amp drives all four bases through small base resistors, and the emitter resistors replace the ballast resistors.
Each transistor then carries 30 mA at bias: about 85 mW typical, about 120 mW worst case.

### Issue B: the optical link budget is about 13 dB short of the CLAUDE.md range targets
- LED datasheet: **20 cd typ at 60 mA** (14 min), 8 cd at 20 mA, 15° beam, 620 nm.
  The "95 cd" in the JLCPCB part description does not match the datasheet.
  The range targets in CLAUDE.md (16 Mbps at 1.7 m with 64-QAM) are consistent with 95 cd.
- At 30 mA bias: about 11 cd per LED, so 44 cd for four LEDs. At 620 nm, V(λ) ≈ 0.38, so this is about 0.17 W/sr.
- BPW34S: 7.02 mm², 0.62 A/W at 850 nm, about 0.38 A/W at 620 nm (estimated from the relative-sensitivity curve).
- Received DC photocurrent: **156 nA at 1.7 m** and 24 nA at 4.3 m.
  OFDM AC rms is about bias/3, so **52 nA rms at 1.7 m** and 8 nA rms at 4.3 m.
- TIA noise with Rf = 4.7 k, Ci ≈ 38 pF, OPA365 en = 4.5 nV/√Hz and 4 µA of ambient light, integrated over 5 MHz:
  Rf thermal 1.9 pA/√Hz, ambient shot 1.1 pA/√Hz, en·ωCi averaged ≈ 3.1 pA/√Hz.
  The total is ≈ 3.8 pA/√Hz, or **≈ 8.5 nA rms**.
- Electrical SNR ≈ **16 dB at 1.7 m** and falls 12 dB per doubling of distance.
  That is about 25 dB at 1.0 m, 13 dB at 2.0 m, 9 dB at 2.5 m and 6 dB at 3.0 m.
- Rough modulation reach (±3 dB): 64-QAM to ~1.1 m, 16-QAM to ~1.6 m, QPSK to ~2.3 m, BPSK to ~2.6 m.

### Issue C: the TIA output alone is far too small for the MS9280
- TIA output at 1.7 m: 52 nA × 4.7 k ≈ **0.24 mV rms**. TIA noise ≈ 40 µV rms.
- MS9280: SNR 49 dB typ. In 1 Vpp mode the ADC noise is ≈ 1.25 mV rms and 1 LSB ≈ 1 mV.
  With no gain between the TIA and the ADC, the ADC noise swamps the signal (SNR < 0 dB).
- Needed: **≈ 40 dB (×100) of gain with ≥ 5 MHz bandwidth** after the TIA, so that TIA noise dominates.
  - OPA365 GBW is 50 MHz. Three ×4.6 stages give ≈ 5.5 MHz.
  - That takes two more OPA2365 packages (same LCSC C130011, so **no new extended part type**, +$2.78/board).
  - A faster op-amp would be a new extended part, which would exceed the 10-part limit.

### Decisions (Nick, 2026-12-17)
- Issue A: **4 × MMBT2222A**, one per LED, each with its own emitter sense resistor.
- Issue B: **accept the shorter range**. CLAUDE.md range targets updated to the simulated SNR table below.
- Issue C: **+2 OPA2365** (same LCSC C130011) for four ×3.2 post-TIA gain stages. The extended-part count stays at 10.
- The TI OPA365 PSpice model (SBOC133A, Rev. B 2006) was downloaded with approval and saved as `sim/models/OPA365.lib`.

## Phase 2: simulation results (LTspice 17.1.5, TI OPA365 model)

All numbers are in `sim/plots/summary.txt`, regenerated by `cd sim && python3 tools/make_report.py`.
Decks: `sim/led_driver_*.cir` and `sim/rx_*.cir`, sharing `led_driver_core.inc` and `rx_core.inc`.
Single-file final circuits: `sim/led_driver.cir` and `sim/rx_chain.cir`, with matching `.asc` schematics
generated by `tools/net2asc.py`. Parts in the `.asc` files are joined by net labels.
LTspice on macOS cannot batch-run `.asc` files, so both schematics were run in the LTspice GUI.
They reproduce the netlist results exactly: TX −3 dB at 6.62 MHz, RX 113.85 dBΩ and −3 dB at 6.29 MHz.

### TX chain (final values)
| Block | Value | Notes |
|---|---|---|
| MS9708 RSET | ≈ 7.8 k (Phase 3: confirm the IOUTFS formula in the MS9708 datasheet and pick from the Basic list) | IOUTFS ≈ 4.9 mA = 32 × 1.2 V / RSET. The sim gives 53.7 mA per LED at 4.79 mA, so 4.9 mA gives 55 mA. |
| Recon filter | 220 Ω / 100 pF / 10 µH / 100 pF / 220 Ω | 3rd-order Butterworth, fc ≈ 7.0 MHz. All Basic: C1546 100 pF C0G, C1046 10 µH 0805. |
| IOUTB | 220 Ω to GND | Keeps the two DAC outputs symmetric |
| Keep-alive | 18 k from 3V3_A into the filter output | 2 mA per LED at code 0, so the transistors never cut off (see the step test) |
| Driver | OPA2365 ch A, Cc 22 pF (out → FB) | FB = average of the 4 emitters through 4 × 1 k |
| Per LED (×4) | 22 Ω base, MMBT2222A, 10 Ω emitter, 12 Ω collector | 12 Ω (0805) replaces the single 8 Ω 1206 dropping resistor and the ballast resistor |
| LED supply | VBUS → ferrite → 22 µF + 1 µF | |

| Spec | Result | Pass |
|---|---|---|
| Small-signal BW, DAC current → LED current ≥ 5 MHz | −3 dB at **6.62 MHz**, −0.68 dB at 5 MHz, no peaking (all 3 VBUS/VF corners) | ✓ |
| Phase margin ≥ 45° | **70.3–84.7°**, GM ≥ 23 dB, crossover 28–36 MHz (code 0 / bias / full scale × VBUS-VF corners) | ✓ |
| LED current 0 → 240 mA, ≤ 60 mA per LED | 2.0 mA (code 0) → 29.3 (bias) → **53.7 mA** per LED at full scale. Worst-case 0 → FS code step peaks at **59.3 mA**. | ✓ |
| Transistor dissipation ≤ 150 mW | 44 / 73 / **83 mW** at bias, **≤ 117 mW** anywhere 0–FS (VBUS 4.6 / 5.0 / 5.25 V) | ✓ |
| Headroom | Vce ≥ 0.83 V at FS with VBUS 4.6 V and VF max (2.6 V at 60 mA) | ✓ |

Corners: VBUS 4.6 V (5 V minus cable and ferrite drop) with VF max, 5.0 V with VF typ, and 5.25 V with VF low.
The LED model is fitted to the datasheet VF (1.8 V at 20 mA, 2.0 V at 60 mA typ). It does not model the LED's
own optical bandwidth (carrier lifetime). Measure that on the bench.

Notes found along the way:
- Without Cc the loop has only 55° of phase margin. 22 pF raises it to 70°, and 47 pF adds little more.
- Without the keep-alive resistor, a step from code 0 to full scale overshoots to **69 mA** per LED:
  at code 0 the transistors cut off and the op-amp winds up. With 2 mA keep-alive the peak is 59.3 mA.
- 0805 multilayer inductors saturate at only ~15 mA, but the filter current here is ≤ 2.6 mA.

### RX chain (final values)
| Block | Value | Notes |
|---|---|---|
| BPW34S bias | Cathode to VBUS via 1 k + 10 µF ∥ 100 nF; anode to TIA −IN | Reverse bias = 5.0 − 1.98 = **3.0 V** |
| TIA | OPA2365 ch B, Rf **4.7 k**, Cf **10 pF + 22 pF in series = 6.9 pF** (both Basic C0G 0402) | +IN = 1.98 V (10 k / 15 k from 3V3_A, 1 µF). Output = 1.98 V − Iph × 4.7 k. |
| DC readout | TIA out → 1 k → PA0 with 100 nF | Received-power readout for aiming (0–400 µA range) |
| AC coupling | 22 nF → 2.2 k to VMID | |
| Gain | 4 × non-inverting ×3.2 (2.2 k / 1 k, gain leg to GND via 47 nF, so DC gain = 1) | Two more OPA2365 packages |
| VMID | 1.65 V (10 k / 10 k, 1 µF) = MS9280 mid-scale | MS9280 in "middle" mode, 1 Vpp span (1.15–2.15 V) |
| Anti-alias | 62 Ω + 330 pF C0G (0603, C1664) | fc ≈ 7.8 MHz |

| Spec | Result | Pass |
|---|---|---|
| TIA flat to ≥ 5 MHz | −3 dB at **6.43–6.56 MHz**, peaking ≤ 0.29 dB (C_PD 25 / 30 / 40 pF) | ✓ |
| TIA phase margin ≥ 45° | **57.8–63.6°**, GM ≥ 35 dB, crossover 7.4–9.7 MHz | ✓ |
| Full chain photocurrent → ADC | **493 kΩ** (113.9 dBΩ), passband **8.4 kHz – 6.23…6.29 MHz**, −0.9 to −1.4 dB at 5 MHz, peaking ≤ 0.37 dB | ✓ |
| Input-referred noise (40 kHz – 4.5 MHz) | Circuit **8.25 nA rms** (C_PD 30 pF; 2.7 pA/√Hz at 1 MHz, 5.3 at 4 MHz), plus 2.4 nA ambient shot noise and 2.4 nA ADC noise, so **8.9 nA rms total** | — |
| ADC is not the bottleneck | Circuit noise at AIN is 4.0 mV rms vs 1.26 mV rms MS9280 noise, so the ADC costs only ~0.4 dB | ✓ |
| Linear range | 0.9 µA-peak tone fills 1.20–2.10 V of the 1.15–2.15 V span. TIA DC range is 0–400 µA of ambient light. | ✓ |

Notes found along the way:
- **Basic C0G capacitors stop at 10 pF**, so Cf is made from two caps in series.
  A capacitive T-network (10 pF into a resistive tap) was tried first and rejected:
  - It coupled signal into the TIA's 2.0 V reference, giving +1.7 dB at low frequency.
  - It only reached 46–48° of phase margin.
- Below ~0.8 m (or with very bright ambient flicker) the chain clips at full modulation depth.
  The host should reduce the TX modulation depth or use the RX power readout to back off.
- Ambient flicker at 100/120 Hz is attenuated by more than 70 dB by the 8.4 kHz high-pass.
  The host should leave OFDM subcarriers below ~40 kHz unused.

### Link budget with simulated noise (replaces the Issue B estimate)
DC photocurrent is 156 nA at 1.7 m, falling as 1/d². OFDM rms ≈ DC/3. Noise is 8.9 nA rms (C_PD 30 pF, 4 µA ambient).

| Distance | 0.8 m | 1.0 m | 1.2 m | 1.5 m | 1.7 m | 2.0 m | 2.5 m | 3.0 m |
|---|---|---|---|---|---|---|---|---|
| SNR (dB) | 28.4 | 24.5 | 21.4 | 17.5 | 15.3 | 12.5 | 8.6 | 5.4 |

Rough reach: 64-QAM to ~1.1 m, 16-QAM to ~1.6 m, QPSK to ~2.3 m, BPSK to ~2.7 m.
The uncertainty is ±3 dB: BPW34S sensitivity at 620 nm, LED intensity binning (14–20 cd min/typ), and alignment.

## Phase 3: schematic (2026-12-17)

KiCad 10.0.6 project: `hardware/ofdm_vlc.kicad_pro`. **The schematic is generated by
`hardware/tools/schgen/build.py`.** Edit that script, then run `cd hardware && python3 tools/schgen/build.py`.
It hand-places every part and wire on the 1.27 mm grid.

**Hierarchy**
- Top sheet (`ofdm_vlc.kicad_sch`) holds the five sheet symbols: USB_PHY, MCU, TX_Chain, RX_Chain and Power.
- Every signal between sheets is a **hierarchical label** in the sub-sheet and a **sheet pin** on the top sheet.
- Facing sheet pins are ordered identically, so each connection is one straight wire:
  USB_PHY ↔ MCU (ULPI, PHY reset, MCO clock, CC sense), MCU ↔ TX_Chain (DAC bus) and MCU ↔ RX_Chain (ADC bus, PD_DC).
  There are no global labels.
- Power rails use power symbols on every sheet: VBUS, +3V3, +3.3VA (the analog 3V3A rail) and GND.

**Drawing rules** (checked by `kisch.Sheet.check()` on every build)
- Orthogonal wires only, no overlapping collinear wires, no dangling wire ends.
- No text overlapping other text or part bodies, and no wire through text.
- Junction dots are added automatically at T-connections.
- Wires are drawn wherever routing stays clean. Local net labels are used in four cases:
  - MCU pin stubs (a 100-pin part)
  - the LED_FB feedback taps (a bus there would cross the four LED branches)
  - MS9280 reference pins
  - D6 ESD taps
- Each sheet carries a "Design notes" block with the key numbers and layout rules.
  Zigzag resistor symbols (`Device:R_US`) are used throughout.

**Project symbols** (`hardware/ofdm_vlc.kicad_sym`, from `hardware/tools/make_symlib.py`)
- **MS9708:** AD9708AR body with NC pins 9–14 and 25 added, so they can be grounded.
- **MS9280:** D0..D9 on pins 3..12.
- **USB3300-EZK:** pin 15 VDD1.8 is power_in, REG_EN is input and VBUS is passive (an analog sense input via R5).

**LCSC numbers** come from `hardware/tools/parts.py` and are written into every symbol.
D6 is DNP. Test points and mounting holes are excluded from the BOM and CPL.

**Checks**
- ERC (kicad-cli): **0 errors, 0 warnings**.
- `hardware/tools/netcompare.py` against `hardware/tools/ref/golden_phase3.net` (the first, label-based ERC-clean schematic):
  **identical connectivity and parts**.
  - 2-pin passives may be drawn either way round, so their pin numbers are not compared.
  - A deliberate miswire is detected (mutation test).
- `hardware/tools/netcheck.py`: every net has ≥ 2 pins, except the 42 pins flagged no-connect.

### Changes from the Phase 2 values
| Item | Phase 2 | Phase 3 | Why |
|---|---|---|---|
| RX gain | 4 × ×3.2 (U8 + U9 + half of U5) | **3 × ×4.3** (3.3 k / 1 k) | U5 sits by the LEDs, U8/U9 by the photodiode (≥ 25 mm apart). TIA + 3 stages fill exactly U8 + U9. U5 ch B is a grounded follower. |
| RX result | 493 kΩ, −3 dB 6.83 MHz | **374 kΩ, 7.5 kHz – 6.31…6.38 MHz**, −0.56…−1.07 dB at 5 MHz, peaking ≤ 0.57 dB | SNR −0.2 dB. Linear range rises from 0.9 to 1.2 µA peak. |
| Anti-alias R | 62 Ω | **51 Ω** (+330 pF, ~9.5 MHz) | 62 Ω is not a Basic part |
| Collector R | 12 Ω | **10 Ω** | 12 Ω is not a Basic part. P_Q ≤ **123 mW**, Vce ≥ 0.94 V (re-simulated). |
| MS9708 RSET | ~7.8 k | **8.2 k** | IOUTFS = 4.68 mA, so full scale is **52.5 mA/LED** (≤ 55 mA with +5 % reference). Worst-case step overshoot stays < 60 mA. |
| VMID | 10 k / 10 k, 1 µF | **2.2 k / 2.2 k, 10 µF** | VMID also drives MS9280 MODE/REFTS/REFBS |
| VCAP | — | C18, C19: one 2.2 µF per VCAP pin, separate nets | |
| USB CC | Rd only | **CC1/CC2 also go to PA1/PA2 (ADC)** | See the power budget. Firmware can read the host's current advertisement. No extra parts. |

The simulation decks and plots in `sim/` are updated to these values (`sim/plots/summary.txt`).

### MS9280 and MS9708 configuration
- **MS9280:**
  - "Middle" 1 Vpp mode: MODE, REFTS and REFBS all at VMID (1.65 V), and REFSENSE tied to VREF.
  - Decoupling: VREF 10 µF ∥ 100 nF. REFTF and REFBF each have 100 nF to GND, plus 10 µF ∥ 100 nF between them.
  - Control pins: CLAMP, CLAMPIN and THREE-STATE are tied to GND. STBY = PE6, with a 10 k pull-down (R67).
  - OTR is not connected.
- **MS9708:**
  - Internal 1.2 V reference: REFLO to GND, REFIO with 220 nF. FS ADJ uses RSET 8.2 k.
  - COMP1 has 100 nF to AVDD; COMP2 has 100 nF to GND. IOUTB has 220 Ω to GND.
  - SLEEP = PE5 (internal pull-down). NC pins are grounded.
  - AVDD = 3V3_A; DVDD = 3V3 digital.

### Analog supply decision
A **second AMS1117-3.3 (U7)** makes 3V3_A from VBUS through ferrite FB1. It feeds the DAC AVDD, ADC AVDD,
all three OPA2365, the references and the H750 VDDA/VREF+. U7 is a Basic part, so it costs nothing in setup fees.
A ferrite + LC filter from the digital rail would have to block the H750's and USB3300's switching currents
at MHz frequencies, which is exactly the OFDM band. A separate LDO gives ~60 dB of PSRR at low frequency, and FB1
filters the high-frequency part.

### Power budget (VBUS 5.0 V)
| Load | Rail | Current |
|---|---|---|
| STM32H750 at 480 MHz, USB HS + DCMI + DMA active (estimate) | 3V3 | 300 mA |
| USB3300, HS active (datasheet 54.7 mA) | 3V3 | 55 mA |
| MS9708 DVDD, MS9280 DRVDD, 2 status LEDs (1.3 mA each), pull-ups | 3V3 | 10 mA |
| **U6 total** | | **365 mA** → (5.0 − 3.3) × 0.365 = **0.62 W** (0.71 W at 5.25 V) |
| MS9708 AVDD (IOUTFS 4.7 mA + core) | 3V3_A | 15 mA |
| MS9280 AVDD (datasheet 31.7 mA) | 3V3_A | 32 mA |
| 3 × OPA2365 (6 channels × ~4.6 mA) | 3V3_A | 28 mA |
| LED base drive, references, VMID/VREF dividers, keep-alive, H750 VDDA | 3V3_A | 5 mA |
| **U7 total** | | **80 mA** → **0.14 W** |
| LEDs, average (bias 4 × 29 mA + keep-alive) | VBUS | 120 mA (220 mA peak) |
| Photodiode bias | VBUS | < 0.5 mA |
| **VBUS total** | | **≈ 565 mA average (2.8 W), ≈ 665 mA peak** |

- **USB power:** USB 2.0 allows a device only 500 mA unless the Type-C host advertises 1.5 A or 3 A through Rp on CC.
  With the 5.1 k Rd, the CC voltage tells firmware the host's limit:
  - 0.25–0.61 V: default USB power (500 mA).
  - 0.70–1.16 V: 1.5 A.
  - 1.31–2.04 V: 3 A.

  Firmware should leave the LED driver at keep-alive unless the host advertises 1.5 A or more.
  Mac USB-C ports advertise at least 1.5 A.
- **Layout:** U6 dissipates ~0.6–0.7 W in SOT-223 and needs a copper pour on its tab (VO/3V3) for ~50 °C/W or better.
  U7 is light. Each MMBT2222A dissipates ≤ 123 mW and should get a small copper area on its collector pad.

### BOM summary (per board, from the schematic)
- **Extended part types:** 10, unchanged: U1, U2, Y1, U3, U4, U5/U8/U9 (same LCSC part), D1–D4, D5, J1, J2.
  Extended parts cost $18.45 per board. This includes the 2 extra OPA2365 ($2.78) that you approved in Phase 2.
- **Basic parts:** 39 unique LCSC numbers (MMBT2222A, AMS1117, ferrite, 10 µH, 0603 LED, R/C), 126 placements. Extended: 10 unique, 15 placements.
- **Not populated:** D6 USBLC6-2SC6 (footprint only), test points TP1–TP7, holes H1–H4.
- **USB-C J1 (HRO TYPE-C-31-M-12):** four plated shell tabs, through-hole in the footprint. JLCPCB lists this part as SMT.
  Confirm the assembly type is still SMT when ordering, so the order doesn't fall back to Standard PCBA.

## Phase 4: layout (2026-12-18)

Board `hardware/ofdm_vlc.kicad_pcb`: 60 × 50 mm, 4 layers, 1.6 mm, JLC04161H-7628, 4× M3 (NPTH) in the corners,
all parts on the top side. Renders: `docs/layout/board_top.png`, `board_bottom.png`, `placement.png`.

**Stackup and widths** (JLCPCB impedance calculator, JLC04161H-7628, L1 over L2, 7628 prepreg 0.2104 mm, er 4.4)

| Layer | Use |
|---|---|
| L1 F.Cu | signals + parts, GND pour |
| L2 In1.Cu | solid GND plane |
| L3 In2.Cu | solid +3V3 plane (no splits, so B.Cu signals have an unbroken reference) |
| L4 B.Cu | signals, GND pour |

| Net class | Track / clearance | Nets |
|---|---|---|
| Default | 0.20 / 0.15 | digital, ADC reference nodes (DC, decoupled) |
| ULPI50 | 0.36 (50 Ω) / 0.15 | ULPI; 0.25 mm at the 0.5 mm-pitch escapes |
| USB90 | 0.29 / 0.21 gap (90 Ω diff.) | USB D+/D− |
| Clock | 0.25 / 0.20 | DAC_CLK, ADC_CLK, MCO_24M |
| Analog | 0.25 / 0.20 | TIA, gain stages, DAC output and filter, LED feedback/drive |
| Power | 0.30 / 0.20 | +3.3VA, PHY 1.8 V rails, VCAP |
| LED | 0.60 / 0.20 | VLED, LED cathodes, collector/emitter nodes |
| VBUS | 0.80 / 0.20 | VBUS, VBUS_A |
| GND | 0.40 / 0.15 | GND stubs |

Custom rules (`ofdm_vlc.kicad_dru`): solid zone connections (no thermal reliefs), 0.3 mm copper to edge,
and a 0.5 mm keep-away for other nets' tracks and vias around the TIA input node.

**Floor plan**
- TX at the left end: 2×2 LED cluster with the anodes on a VLED pour, 4 driver channels, U5.
- DAC at the top-left of the MCU, analog side facing the TX end; reconstruction filter between them.
- MCU in the centre.
- ADC right of the MCU; RX chain on the right. Photodiode to LED cluster: 40 mm.
- USB-C on the bottom edge with the USB3300 between it and the MCU; regulators on either side.

**Planes and power**
- Every top-side GND pad has its own via (196 GND vias).
- The MCU VSS pins tie inward to a GND pour under the package, which has 9 vias.
- The VDD pins get +3V3 plane vias inside the pin ring.
- USB3300 exposed pad: 3×3 via array.
- Pours: GND on F.Cu and B.Cu with 68 stitching vias; +3V3 pour with thermal vias on the U6 tab; +3.3VA on the U7 tab.
- 349 vias in total (0.3 mm drill: JLCPCB's no-extra-cost size).

**Critical routing (hand-placed, `tools/pcbgen/fanout.py`)**

*USB 2.0*
- Straight 5.6 mm 0.29/0.21 run from U2 DP/DM into J1 A6/A7.
- B6 is joined behind the pad row; B7 reaches A7 through one B.Cu hop.
- The DNP USBLC6 (D6) sits beside the pair and bridges pads 1-6 / 3-4.

*ULPI*
- Hand-routed escape: D1/D2 drop straight down; D3/D4 make a nested L under the unused bottom pins.
- CK/STP/DIR/NXT fan out at 45° from the USB3300's right side into a via row. D0/D5/D6/D7 escape to vias.
- Lengths (mm): CK 37.2, D0 12.2, D1 3.3, D2 3.3, D3 8.0, D4 8.0, D5 13.1, D6 14.7, D7 44.1, DIR 31.6, NXT 28.4, STP 43.1.

*DAC bus PD0..PD7*
- Nested 45° fan from the MCU top edge to the MS9708, D7 innermost, 0.2 mm.

*ADC bus*
- Planar thanks to the Phase 4 bit swap (`docs/pinout.md`). D0..D2 cross over ULPI_D7 and run on B.Cu under the DAC bus.

*TIA input node*
- 9.0 mm: photodiode → U8 pin 2 → Rf/Cf, all on the input side of the op-amp.
- TIA_OUT leaves on the other side (under the SOIC body to the gain stage, over the top of the cluster to R54/TP6).

*Clocks*
- DAC_CLK 9.5 mm (PE5 next to the DAC). ADC_CLK 33.7 mm, which includes one short top-layer hop inside the MCU core pour.
- MCO_24M 33.8 mm.

**Autorouting.** Everything else was autorouted with Freerouting 2.4.1 (F.Cu/B.Cu only) and finished by
`tools/pcbgen/maze.py`, a small grid router with rip-up. Final hand fixes are in `fix_left.py`, `fix_refs.py` and
`fix_tia.py`. Pipeline: `tools/pcbgen/build_pcb.sh place|fanout|maze|route|finish|post`.
The committed board is that pipeline plus the hand fixes; a fresh rebuild reproduces the hand-placed parts exactly,
but the autorouted parts will differ.

**Layout-driven changes to the schematic** (all ERC 0/0, connectivity re-baselined in `tools/ref/golden_phase3.net`)
- DAC_CLK TIM1_CH1/PE9 → TIM15_CH1/PE5; DAC_SLEEP → PC13.
- ADC → DCMI bit swap D0..D9 → DCMI 5,6,7,9,4,8,3,2,1,0, undone on the host with a LUT (approved by Nick).

**Placement moves made while routing**
- C27, C81, R54 and C65 turned or moved to free the left-edge MCU pins, the ADC reference caps and the TIA node.

**3D models.** KiCad has no STEP models for LED_PLCC_2835, Osram_BPW34S-SMD and the HRO TYPE-C-31-M-12, so
`tools/pcbgen/stepgen.py` writes simple dimensional models (coloured boxes at the datasheet outline and height) to
`hardware/ofdm_vlc.3dshapes/`, referenced as `${KIPRJMOD}/ofdm_vlc.3dshapes/...`. "Update footprints from library"
would reset these paths; `board.py` sets them again on a rebuild. Renders: `docs/layout/board_top.png`,
`board_bottom.png`, `board_3d.png`.

**DRC: 0 errors, 0 unconnected, 0 dangling.** Remaining warnings (waived, silkscreen only):
- 14 × silk clipped by solder mask: the fab removes silk over pads.
- 12 × silk overlap: refdes touching a neighbour outline.
- 4 × silk at the board edge: the USB-C outline and edge refdes.

**Known deviations, for Nick to decide before ordering**
1. **ULPI_CK (37.2 mm) is longer than DIR (31.6) and NXT (28.4).** The Phase 1 rule was CK ≤ DIR/NXT (hold margin).
   The excess is 37–58 ps. The PC2_C/PC3_C analog switch on DIR/NXT adds about 2 ns
   (ST's 4.5 vs 2.5 ns setup figures), so hold should still close, but the rule is not met as written.
   Fix: re-route CK through the U2 corner (about 15 mm is possible), or add 10 mm of serpentine to DIR/NXT.
   Tried (Dec 18): CK hand-routed to ~24 mm through the U2 corner. The freed channel was not enough: every complete
   re-route of STP/DIR/NXT pushed one of them to ~90 mm and left ADC_STBY/NRST unroutable, so the attempt was
   dropped and the board kept as committed. Doing it properly needs U2 rotated or moved closer to PC0..PC3.
2. **ULPI width:** 0.36 mm (50 Ω) on 33 of 140 segments; the rest stay 0.25 mm (≈59 Ω) where the 0.5 mm-pitch escapes
   and the congestion around the USB3300 leave no room. All lines are < 45 mm at 60 MHz (≈1 ns edges), so the
   mismatch is a small reflection, not a timing issue.
3. **ULPI length spread is 40.7 mm** (target ~10 mm). PB5 (D7) is the only ULPI_D7 pin on LQFP100 and sits on the
   top edge (Phase 1). 40 mm ≈ 0.27 ns of skew, inside the 2.2 ns MCU→PHY budget.
4. **VBUS is autorouted** (81 mm of 0.5–0.8 mm track, mostly on B.Cu). Worst-case drop is < 10 mV.
   Cosmetic only; a hand-routed trunk would be tidier.

## Phase 5: JLCPCB outputs and quote

**Files** (`hardware/jlcpcb/`, written by `tools/pcbgen/fab.py`)
- `ofdm_vlc_gerbers.zip`: F.Cu, In1.Cu, In2.Cu, B.Cu, F.Paste, both silks, both masks, Edge.Cuts, and the Excellon
  PTH/NPTH drill files (mm, decimal). Protel file names, no X2/netlist attributes, soldermask subtracted from silk.
  The loose files are in `gerbers/`.
- `ofdm_vlc_bom.csv`: 49 lines / 141 placements (Comment, Designator, Footprint, LCSC). Left out: D6 (DNP USBLC6),
  the test points and the mounting holes.
- `ofdm_vlc_cpl.csv`: Designator, Mid X, Mid Y, Layer, Rotation. Same absolute origin and y-up as the gerbers.

**CPL rotation** = KiCad orientation + correction. Every polarised part was checked in JLCPCB's placement preview
(pin-1 marks of JLCPCB's footprints against our pads) and against the EasyEDA footprints of the LCSC parts.

| KiCad footprint | Correction | Parts |
|---|---|---|
| LQFP-100, QFN-32, TSSOP-28, SSOP-28, SOIC-8 | 270° | U1, U2, U3, U4, U5, U8, U9 |
| SOT-223 | 180° (JLCPCB: tab left, pin 1 bottom right) | U6, U7 |
| SOT-23 | 180° | Q1..Q4 |
| Osram_BPW34S-SMD | 180° (JLCPCB's footprint has the anode on the left) | D5 |
| crystal 3225, LED 0603, LED 2835 (project footprint), USB-C, SWD header, passives | 0° | |

**Problem found by the placement check: TX LED footprint.** KiCad's `LED_PLCC_2835` makes the large pad the
cathode (it follows the Lucky Light R2835 datasheet). The locked LED (JNJ LTJR0106W15, C7500163) has the large
pad as the anode: JLCPCB's footprint marks it "+". With the anode on VLED, the LED's large pad would have overhung
our cathode pad by ~0.4 mm, so solder could short the LED. Turned to fit the pads, it would sit reversed.
- Fix: project footprint `ofdm_vlc:LED_PLCC_2835_LargeAnode` (`hardware/ofdm_vlc.pretty`).
  - The pads are mirrored: cathode small at -1.375 mm, anode large at +0.9 mm.
  - The cathode stays on the marked side, so the routed copper lands on the same nets unchanged.
- Schematic footprint field updated (ERC 0/0; the netlist differs from the reference only in D1..D4's footprint).
- Board updated with `tools/pcbgen/fix_led.py`. DRC after the change: 0 errors, 0 unconnected, the same 30 waived
  silkscreen warnings.

**Stock.** All 49 BOM lines matched in JLCPCB's BOM step with no shortage for 2 boards plus attrition. 10 extended
parts: U1, U2, U3, U4, U5/U8/U9 (one part number), D1..D4, D5, J1, J2, Y1.

**JLCPCB quote (18 Dec 2026, read on jlcpcb.com; nothing ordered or added to the cart)**
- PCB: 5 pcs, 4-layer FR-4 1.6 mm, stackup JLC04161H-7628, 1 oz outer / 0.5 oz inner.
  - Green, HASL with lead, plugged vias (JLCPCB's 4-layer default).
  - No paid impedance control: the 50 Ω / 90 Ω widths come from JLCPCB's calculator for this stackup.
- Assembly: 2 boards, Economic PCBA, top side.

| Item | Price |
|---|---|
| PCB, 5 pcs | $8.00 |
| PCBA setup | $8.24 |
| Stencil | $1.55 |
| Components (49 lines, incl. attrition) | $38.97 |
| Extended-part fees (10) | $30.90 |
| SMT assembly | $1.78 |
| Nitrogen reflow | $0.86 |
| **Total** | **$90.30** |

- Shipping estimate: $24.82, UPS Express Saver (DDP), 2-4 business days.
- Build time: PCB 3 days, assembly 3-4 days.

**JLCPCB drafts.** The upload saved two quote drafts in Nick's account (Projects > Quotes, both named
"ofdm_vlc_gerbers"). The later one (02:21) has the final files. The earlier one (02:16) still has the old LED
footprint and D5 rotation; delete it or ignore it.

## Phase 6: firmware and host software (2026-12-18, before the boards arrived)

**Firmware** (`firmware/`, `firmware/README.md` has the bring-up checklist)
- GNU make (CMakeLists.txt builds the same image) + Homebrew arm-none-eabi-gcc 16.2 (no newlib: own
  `memcpy`/`printf`); vendored ST cmsis-device-h7 v1.10.8,
  Arm CMSIS 5.9.0 Core, TinyUSB 0.21.0. 22.8 KB of 128 KB flash, zero warnings.
- Clocks: PLL1 960 MHz VCO -> 480 MHz (rev V, VOS0 via ODEN); rev Y parts fall back to 400 MHz (timers 200 MHz,
  rates still 200 MHz / N). MCO1 = HSE /1 for the USB3300. The USB3300 is held in reset until MCO1 runs.
- USB: the OTG_HS core reset is tried with a timeout before TinyUSB starts (it hangs without the ULPI clock); the
  ULPI clock is also measured with TIM2_ETR on PA5 (advisory). Full-speed fallback keeps the ULPI PHY
  (DCFG.DSPD = 01); limiting TinyUSB to full speed would select the internal FS PHY, which is not wired.
- DAC latch timing: TIM15 PWM mode 2 with the DMA on the update event. A byte written L ns after the update is
  latched by the next rising edge if `phase*4.17 + 1.5 < L < T + phase*4.17 - 2` ns (MS9708 setup 2 ns, hold
  1.5 ns). Automatic phase = clamp(12 - N/2, 2, N - 2) ticks centres the window on ~50 ns of DMA latency:
  10..106 ns at 10 MSPS, 26..73 ns at 20 MSPS. Measure L with the SQUARE pattern on the bench.
- DMA: TX DMA1 stream 0 (FIFO on, byte writes to `GPIOD->ODR`), RX DMA2 stream 1 (DCMI, INCR4 bursts), both
  double-buffered over rings in AXI SRAM. D-cache off (no cache maintenance anywhere); I-cache on.
- DCMI free-running capture: HSPOL = 1 with HSYNC pulled low, VSPOL = 1 with RX_GATE high = blanking; RX_GATE falling
  starts one endless frame. On a DCMI overrun the ISR re-pulses RX_GATE.
- TX refuses to start unless the USB-C CC voltage advertises >= 1.5 A (override with the force bit).
- `firmware/tools/check_pins.py` checks all 45 firmware pins and AFs against this pinout and the KiCad netlist.

**Host software** (`host/`, see `host/DESIGN.md` and `docs/user_guide.pdf`)
- Anaconda Python 3.9 (x86_64 under Rosetta); libusb through ctypes, falling back to the universal libusb inside
  STM32CubeProgrammer (Homebrew's is arm64 only).
- PHY: DCO-OFDM, N = 256, CP 32, subcarriers 3..116, 9 pilots, 105 data; frame overhead 1472 samples; 11 FEC schemes
  (none, repetition, Hamming, convolutional 1/2..3/4, LDPC 1/2..5/6, RS+conv). After the demodulator speed-up
  (commit 53bc875) every mode decodes in real time at 10 MSPS on this Mac: the fast preset (64-QAM conv 3/4)
  at ~16 MSPS, the ldpc preset (16-QAM LDPC 1/2) at ~24 MSPS, the slowest mode (64-QAM LDPC 3/4) at ~14 MSPS.
- **Finding:** through the full modem and channel model, the default TX level (rms 36 codes around code 128) gives
  ~19 dB SNR at 1.0 m and ~10 dB at 1.7 m, about 4-5 dB under the link-budget table above. The table assumed OFDM
  rms = DC/3 (rms 36/128 is DC/3.6, -1.6 dB), and the model adds noise folding above 5 MHz and the analog
  roll-off. Raising the TX level gains SNR until clipping dominates; tune it on the bench.
