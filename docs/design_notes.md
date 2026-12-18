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
