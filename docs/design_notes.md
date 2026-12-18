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
