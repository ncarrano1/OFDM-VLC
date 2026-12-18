# Claude Code prompt: design the ofdm_vlc boards

How to start: open a terminal, run `cd ~/KiCad/ofdm_vlc && claude`, then paste everything below the line.

---

Design the PCB for my OFDM visible-light link: one transceiver board, ordered as 2 identical boards,
fully assembled by JLCPCB. The full spec is in CLAUDE.md in this folder; read it completely first,
along with bom_targets.csv. Use the KiCad MCP server for the schematic and layout, and the LTspice MCP
server for the analog simulations. If either MCP server isn't available, stop and tell me before doing anything else.

Work in phases. At the end of each phase, stop, summarize what you did and any decisions or deviations
from the spec, and wait for my "go" before starting the next one.

Phase 1: Part and pinout check
- Confirm every part in bom_targets.csv is in stock at JLCPCB for 2 boards. Pick the TBD parts
  (24 MHz crystal, USB-C 16-pin receptacle, 2x5 1.27 mm SMD header), preferring Basic parts where they exist.
- Build the STM32H750VBT6 pin assignment: ULPI to the USB3300, MCO1 clock out, 8 consecutive GPIO bits for the
  DAC data, timer outputs for the DAC and ADC clocks, DCMI D0..D9 + PIXCLK for the ADC, one internal ADC pin for
  the photocurrent readout, SWD, status LEDs. Check every alternate function against the datasheet
  (or CubeMX if available). Write it to docs/pinout.md.
- Check the two open questions in CLAUDE.md: can the USB3300 take its reference clock from the H750 MCO1,
  and can DCMI do continuous capture from the ADC. Tell me what you found.

Phase 2: Analog simulation (LTspice)
- LED driver: MS9708 output -> reconstruction filter -> OPA2365 + MMBT2222A V-to-I -> 4 LEDs.
  Size the sense, ballast and dropping resistors. Show bandwidth >= 5 MHz, phase margin >= 45 deg,
  LED current 0 to 240 mA, transistor dissipation <= 150 mW.
- TIA: BPW34S (~30 pF) + OPA2365, Rf ~4.7 k. Choose Cf. Show flat response to >= 5 MHz, phase margin
  >= 45 deg, and the input-referred noise. Size the AC coupling, ADC bias and anti-alias filter.
- Save the .asc files and plots in sim/, and the numbers in docs/design_notes.md.

Phase 3: Schematic
- Create the KiCad project hardware/ofdm_vlc. Use hierarchical sheets: USB+PHY, MCU, TX chain, RX chain, power.
- Every part gets its LCSC number in an "LCSC" field. Basic parts only, except the 10 extended parts in CLAUDE.md.
- Zigzag resistor symbols. Add the DNP USB ESD footprint. Add the power budget to docs/design_notes.md.
- Run ERC until clean.

Phase 4: Layout
- 4 layers, ~60 x 50 mm, JLC04161H-7628 stackup, 4x M3 holes, everything on the top side.
- Placement first: USB-C and PHY at one edge, MCU in the middle, LED cluster at one end and the photodiode
  >= 25 mm away at the other, TIA input node short and guarded. Show me a placement snapshot before routing.
- Route: USB pair 90 ohm diff, ULPI 50 ohm and matched within ~10 mm, solid GND on L2, GND vias on every
  top-side GND pad, no thermal reliefs, constant trace widths, net classes for power vs signal.
- Run DRC until clean. Make it look like a real product: tidy silkscreen, labels, test point names.

Phase 5: JLCPCB outputs
- Export gerbers + drill (zip), BOM and CPL in JLCPCB format to hardware/jlcpcb/.
- Check CPL rotations for the ICs, LEDs, photodiode and USB-C against JLCPCB's footprint orientations.
- Give me the final extended-part count and a cost check against bom_targets.csv.
- Do not place any order or upload anything. I'll order it myself.

Throughout: if anything in the spec looks wrong or a part can't do the job, stop and ask me instead of guessing.
Commit to git after each phase (run `git init` first if needed).
