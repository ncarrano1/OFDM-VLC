# OFDM over Visible Light: transceiver board (project `ofdm_vlc`)

Owner: Nick Carrano. This file is the design spec. Read all of it before touching KiCad.

## What this is

Two identical boards that form a one-way visible-light data link. Each board is a USB 2.0
High-Speed "light SDR": the **host computer runs the whole OFDM modem** (DCO-OFDM, Hermitian
IFFT, cyclic prefix, preamble, pilots, QAM / bit loading, FEC, BER counting) and streams raw
real-valued samples to and from the board. Both the TX chain and the RX chain are populated on
every board, so either board can be the transmitter or the receiver (one design, one BOM).

Goals:
- Carry live video (H.264 over UDP), live audio and text messages between two computers.
- Measure bit error rate (pre- and post-FEC) and show constellation / per-subcarrier SNR on the RX host.
- ~10 MSPS each way, ~5 MHz of OFDM bandwidth.
- No external optics. Expected range (Phase 2 sim, LED is 20 cd @60 mA not 95 cd): SNR ~24.5 dB at 1.0 m, 15 dB at 1.7 m,
  9 dB at 2.5 m -> 64-QAM to ~1.1 m, 16-QAM ~1.6 m, QPSK ~2.3 m, BPSK ~2.7 m (+/-3 dB). See docs/design_notes.md.
- **Minimum cost. Every part assembled by JLCPCB** (Economic PCBA: all SMD, top side only).

## Architecture

```
Host (USB 2.0 HS, 480 Mb/s)
   |
 USB-C receptacle --- USB3300 ULPI PHY ---ULPI--- STM32H750VBT6 (480 MHz Cortex-M7)
                                                     |                      |
                        TIM clock + DMA -> GPIO[7:0] |                      | DCMI D0..D9 + PIXCLK
                                                     v                      ^
TX: MS9708 8-bit DAC -> recon LPF -> OPA2365 ch A + MMBT2222A V-to-I -> 4x red 15 deg LEDs
RX: BPW34S photodiode -> OPA2365 ch B TIA -> AC couple + bias -> anti-alias LPF -> MS9280 10-bit ADC
                                   \-> DC photocurrent -> STM32 internal ADC (received-power readout for aiming)
```

## Locked parts (JLCPCB / LCSC numbers)

These are the ONLY extended parts allowed (10). Everything else must come from the JLCPCB **Basic** library.

| # | Part | LCSC | Role |
|---|------|------|------|
| 1 | STM32H750VBT6 (LQFP-100) | C404010 | MCU, USB HS controller, DCMI, timers, DMA |
| 2 | USB3300-EZK-TR (QFN-32) | C108383 | USB 2.0 HS ULPI PHY |
| 3 | 24 MHz crystal (pick an in-stock 3225 part) | TBD | HSE for the H750, also feeds the USB3300 |
| 4 | MS9708 (TSSOP-28) | C1509022 | 8-bit 125 MSPS current-output DAC (AD9708 pin-compatible) |
| 5 | MS9280 (SSOP-28) | C1509021 | 10-bit 35 MSPS ADC (AD9280 pin-compatible) |
| 6 | OPA2365AIDR (SOIC-8) | C130011 | Dual 50 MHz CMOS op-amp, qty 3: U5 ch A LED driver (ch B spare); U8 TIA + gain 1; U9 gain 2 + 3 |
| 7 | JNJ-LTJR0106W15/14mil/620-630NM (2835) | C7500163 | Red LED, 15 deg beam, 60 mA max. Qty 4 |
| 8 | BPW 34 S (SMD) | C2900590 | PIN photodiode, 7.5 mm^2 |
| 9 | USB-C 16-pin USB 2.0 receptacle (pick in-stock) | TBD | Host connection |
| 10 | 2x5 1.27 mm SMD pin header (pick in-stock) | TBD | SWD programming header |

Known Basic parts to use: AMS1117-3.3 (C6186), MMBT2222A (C8512), basic 0402/0603 resistors and
capacitors, basic ferrite beads, basic 0603 indicator LEDs.

Cost rules:
- Before adding ANY part, search the JLCPCB database (`search_jlcpcb_parts`, `library_type: Basic` first).
  If no Basic part can do the job, stop and ask Nick before adding an extended part.
- All SMD, all on the top side. No through-hole parts (that forces Standard PCBA).
- A DNP footprint is free: add an unpopulated USBLC6-2SC6 footprint on the USB data lines.
- Check stock for qty 2 boards plus JLCPCB attrition before committing to a part.

## Block requirements

### USB and PHY
- STM32H750 OTG_HS in ULPI mode to USB3300 (DATA[7:0], CLK 60 MHz from the PHY, DIR, NXT, STP, RESETB).
  ULPI traces: 50 ohm single-ended, keep all ULPI lines within ~10 mm of each other, short as possible.
- USB D+/D-: 90 ohm differential, length-matched, no stubs, over solid GND.
- USB-C: 5.1 k Rd on CC1 and CC2 (Basic resistors). Shield to GND through 1 M || 4.7 nF.
- USB3300 needs RBIAS (12.0 k 1%), VDD1.8 decoupling, VBUS sense per its datasheet.

### Clocking
- One 24 MHz crystal on the H750 HSE. Output HSE (not the PLL) on MCO1 to drive the USB3300 reference
  clock input. **Verify in the USB3300 datasheet that it accepts an external CMOS clock on XI and at what level.**
  If it does not, fall back to a second 24 MHz crystal on the USB3300 and tell Nick (+1 extended part, +$3).
- DAC and ADC sample clocks come from H750 timer outputs (target 10 MSPS; allow 5 to 20 MSPS).

### TX chain
- MS9708 data bits on 8 consecutive bits of one GPIO port (e.g. PE0..PE7) so one DMA write updates all bits.
  DAC clock = timer channel; the DMA write is triggered by the same timer with a phase offset so data is stable
  before the DAC latching edge.
- DAC full-scale current set by RSET; differential current into resistors to make a voltage. Reconstruction
  low-pass filter ~6 to 7 MHz (3rd order, Basic passives).
- LED driver: OPA2365 ch A driving 4x MMBT2222A (one per LED, decided Phase 2), each with its own 10 ohm emitter
  sense resistor and 10 ohm collector dropping resistor; feedback = average of the 4 emitters. LEDs powered from
  VBUS through a ferrite + bulk cap. 18k keep-alive from 3V3_A keeps ~2 mA per LED at DAC code 0.
  Bias ~120 mA total (30 mA per LED), modulation up to 220 mA (<= 60 mA per LED, never exceed).
- Keep each MMBT2222A's dissipation <= 150 mW (SOT-23 is rated 300 mW). Simulated <= 123 mW worst case.
- Small-signal bandwidth DAC to LED current >= 5 MHz, stable with >= 45 deg phase margin. Verify in LTspice.

### RX chain
- BPW34S reverse-biased (~3 V). Expect ~25 to 40 pF at that bias.
- TIA on OPA2365 ch B: Rf ~4.7 k, Cf chosen for flat response to >= 5 MHz and >= 45 deg phase margin. Verify in LTspice.
- TIA output: DC path to an H750 internal ADC pin (received-light readout for aiming); AC path through a coupling cap,
  then 3 non-inverting x4.3 gain stages on two more OPA2365 (decided Phase 2, reduced from 4 stages in Phase 3 so the
  TIA + 3 stages fill exactly two packages at the RX end; ~38 dB so TIA noise, not the ADC, dominates), biased to the
  MS9280 mid-scale (1.65 V), through an anti-alias RC (51R + 330p, ~9.5 MHz) into the ADC
  (1 Vpp "middle" mode, 1.15..2.15 V).
- MS9280 outputs D0..D9 to the H750 DCMI data pins, ADC clock = DCMI PIXCLK = timer output.
  Check how DCMI HSYNC/VSYNC must be handled for continuous capture; if DCMI turns out unsuitable, fall back to
  timer-triggered DMA from a GPIO port and tell Nick.
- Keep the TIA input node tiny, guarded, and away from digital lines and the LED driver.

### Power
- 5 V from USB VBUS. AMS1117-3.3 for digital 3.3 V. Second AMS1117-3.3 (Basic, free) for analog 3.3 V
  (ADC, DAC, op-amp bias) or ferrite + LC from the digital rail. Decide and justify.
- H750VBT6: LDO supply config, VCAP caps per datasheet, all VDD/VDDA decoupling.
- Power budget ~2.5 to 3 W (H750 ~300 mA, USB3300 ~55 mA, converters ~40 mA, LEDs ~120 mA avg from 5 V).
  Write the budget in docs/design_notes.md. The host must supply ~900 mA (Mac USB-C ports do).
- AMS1117 dissipation ~0.7 W: give it a copper pour.

### Debug and IO
- SWD header (2x5 1.27 mm) with Nick's standard pinout: 1 NRST, 2 SWCLK, 3 NC, 4 SWDIO, 5 GND, 6 GND,
  7 3.3V, 8 3.3V, 9 NC, 10 NC.
- BOOT0 pulled down. NRST cap per datasheet. Two Basic 0603 status LEDs.
- Test points (pads only, no parts): DAC out, LED current sense, TIA out, ADC input, 3V3, 5V, GND.

### Mechanical and layout
- ~60 x 50 mm, 4 layers (JLCPCB JLC04161H-7628 stackup: L1 signal, L2 GND, L3 power, L4 signal), 1.6 mm.
  Use JLCPCB's impedance calculator values for that stackup for the 50 ohm and 90 ohm diff widths.
- 4x M3 mounting holes in the corners.
- LEDs and photodiode on the top face, pointing out of the board. Boards stand facing each other.
  Cluster the 4 LEDs at one end; put the photodiode >= 25 mm away at the other end.
- Silkscreen: project name, rev, "TX LEDs", "RX photodiode", SWD pin 1, test point names.

## Nick's standing preferences (always follow)
- Schematic: zigzag resistor symbols only (`Device:R_US`, `Device:R_Potentiometer_US`).
- Every top-side GND pad gets a via to the GND plane, pretty much always.
- No thermal reliefs on pours: solid pad connections.
- Net classes for power vs signal, with appropriate widths.
- A trace keeps one constant width along its whole length unless physically necessary.
- The layout should look like a real commercial product.

## Tools
- KiCad MCP server (`kicad`) drives KiCad: schematic, layout, DRC/ERC, JLCPCB part search, exports.
- LTspice MCP server (`ltspice-mcp`) for the analog simulations.
- If STM32CubeMX is available, use it to validate the H750 pinout and save `firmware/ofdm_vlc.ioc`.
  Otherwise check every alternate function against the STM32H750 datasheet pin table.

## Folder layout
- `hardware/` KiCad project `ofdm_vlc` (.kicad_pro/.kicad_sch/.kicad_pcb), `hardware/jlcpcb/` fab outputs
- `sim/` LTspice files for the LED driver and the TIA, with result plots
- `firmware/` STM32 firmware (later session)
- `host/` modem + GUI (later session)
- `docs/` design_notes.md (calculations, power budget, sim results), pinout.md

## Done means
- ERC and DRC clean (or every waiver explained in docs/design_notes.md).
- LTspice shows LED driver and TIA both >= 5 MHz and stable.
- Extended-part count <= 10, all parts in stock for 2 boards.
- `hardware/jlcpcb/` holds gerbers zip, BOM and CPL in JLCPCB format, with CPL rotations checked.
- Nothing is ordered. Nick places the order himself.
