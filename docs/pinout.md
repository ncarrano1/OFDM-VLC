# STM32H750VBT6 (LQFP-100) pin assignment

Phase 1 output. STM32CubeMX is not installed on this machine, so every pin number and alternate
function below was checked by hand against the ST datasheet **DS12556 Rev 8** (STM32H750xB):
Table 7 (pin/ball definition, LQFP100 column) and Table 8 (alternate functions).
Peripheral facts come from **Microchip DS00001783C** (USB3300) and **ST AN5020 Rev 4** (DCMI).

Clock plan assumed below: SYSCLK 480 MHz, HCLK 240 MHz, APB1/APB2 120 MHz, timer kernel clocks 240 MHz.

## Assignment

### USB 2.0 HS: OTG_HS in ULPI mode to the USB3300 (AF10)

| Signal | Pin | LQFP100 # | Notes |
|---|---|---|---|
| ULPI_CK (60 MHz in, from PHY CLKOUT) | PA5 | 29 | |
| ULPI_D0 | PA3 | 25 | |
| ULPI_D1 | PB0 | 34 | |
| ULPI_D2 | PB1 | 35 | |
| ULPI_D3 | PB10 | 46 | |
| ULPI_D4 | PB11 | 47 | |
| ULPI_D5 | PB12 | 51 | |
| ULPI_D6 | PB13 | 52 | |
| ULPI_D7 | PB5 | 91 | Only ULPI_D7 option on LQFP100. It sits on the top edge, away from the other ULPI pins. |
| ULPI_STP | PC0 | 15 | |
| ULPI_DIR | PC2_C | 17 | Through the internal analog switch, see below |
| ULPI_NXT | PC3_C | 18 | Through the internal analog switch, see below |
| USB_PHY_RST (to USB3300 pin 9 `RESET`) | PE4 | 3 | GPIO. USB3300 RESET is **active high** with an internal pull-down. |

**PC2_C / PC3_C:** on LQFP100 the only pads for ULPI_DIR and ULPI_NXT are PC2_C and PC3_C. PI11 and PH4
(the other DIR/NXT options) are not bonded out on this package. DS12556 Table 7 note 4 says:
"Pxy alternate functions are available on Pxy_C when the analog switch is closed."
Table 101 (USB ULPI dynamic characteristics) gives a control-in setup time of 4.5 ns
"when using PC2_C/PC3_C", compared with 2.5 ns on normal pads, so ST does characterize ULPI through these pins.
- Firmware: clear `SYSCFG_PMCR.PC2SO` and `PC3SO` (close the switches) before enabling OTG_HS.
- Timing at 60 MHz (16.67 ns period):
  - PHY to MCU, DIR/NXT: 16.67 − 5.0 (USB3300 tDC max) − 4.5 (H750 setup, _C pins) = **7.2 ns** of slack before trace skew.
  - PHY to MCU, DATA: 16.67 − 5.0 − 2.5 = **9.2 ns**.
  - MCU to PHY, DATA/STP: 16.67 − 9.5 (H750 tDC max at 20 pF) − 5.0 (USB3300 setup) = **2.2 ns**,
    minus round-trip flight time. This path is tight: set every ULPI GPIO to very-high speed and keep the traces short.
  - Hold, DIR/NXT: USB3300 minimum output delay 2.0 ns vs H750 hold 2 ns gives ~0 ns intrinsic margin.
    The analog switch delay and the trace delay both add margin, **as long as the ULPI_CK trace is not longer
    than the DIR/NXT traces**. Layout rule for Phase 4: CLK length ≤ every ULPI data/control length.

### Clocks

| Signal | Pin | LQFP100 # | AF | Notes |
|---|---|---|---|---|
| HSE in (24 MHz crystal) | PH0-OSC_IN | 12 | — | |
| HSE out | PH1-OSC_OUT | 13 | — | |
| MCO1 → USB3300 XI (24 MHz) | PA8 | 67 | AF0 | MCO1SEL = HSE, prescaler /1. Add a ~33 Ω series resistor at PA8. USB3300 XO is left floating. |

### TX: MS9708 8-bit DAC

| Signal | Pin | LQFP100 # | AF | Notes |
|---|---|---|---|---|
| DAC_D0..DAC_D7 (D0 = LSB) | PD0..PD7 | 81..88 | GPIO out | Eight consecutive bits **and** eight consecutive package pins. DMA does byte writes to `GPIOD->ODR[7:0]`. |
| DAC_CLK | PE5 | 4 | AF4 TIM15_CH1 | 240 MHz / 24 = 10.000 MSPS (12 → 20 MSPS, 48 → 5 MSPS). Moved from PE9 in Phase 4, see below. |
| DAC data DMA request | — | — | TIM15 update (internal) | The DMA byte write fires on the timer update; CH1 rises at the CCR1 compare later in the period, so the data is stable before the DAC latching edge. No pin needed. |

**Deviation from the CLAUDE.md example (PE0..PE7):** on LQFP100, PE0..PE6 are pins 97, 98, 1..5 but PE7 is pin 38
on the opposite side of the package. PD0..PD7 are pins 81..88 in a row, which makes a short, matched 8-bit bus.
PD8..PD15 are untouched by byte writes. PD12 is used as a timer AF output, and ODR does not affect AF pins.

### RX: MS9280 10-bit ADC on the DCMI (AF13)

| Signal | Pin | LQFP100 # | Notes |
|---|---|---|---|
| ADC_CLK (timer out) | PD12 | 59 | AF2 TIM4_CH1. Routed to the MS9280 CLK pin **and** to PA6. |
| DCMI_PIXCLK | PA6 | 30 | Input, same net as ADC_CLK |
| DCMI_D0 ← MS9280 D9 | PC6 | 63 | |
| DCMI_D1 ← MS9280 D8 | PC7 | 64 | |
| DCMI_D2 ← MS9280 D7 | PC8 | 65 | |
| DCMI_D3 ← MS9280 D6 | PC9 | 66 | |
| DCMI_D4 ← MS9280 D4 | PC11 | 79 | |
| DCMI_D5 ← MS9280 D0 | PB6 | 92 | |
| DCMI_D6 ← MS9280 D1 | PB8 | 95 | |
| DCMI_D7 ← MS9280 D2 | PB9 | 96 | |
| DCMI_D8 ← MS9280 D5 | PC10 | 78 | |
| DCMI_D9 ← MS9280 D3 | PC12 | 80 | |
| DCMI_VSYNC | PB7 | 93 | Driven by RX_GATE (see below) |
| DCMI_HSYNC | PA4 | 28 | 10 k pull-down to GND (held at the "data valid" level) |
| RX_GATE (GPIO out → PB7) | PB4 | 90 | Firmware-controlled frame start. Pin 90 sits next to pin 93. |

**Phase 4 bit swap (layout):** the DCMI pins sit on the MCU in the order PC9..PC6 top to bottom on the right edge,
PC12/PC11/PC10 on the top edge and PB6/PB8/PB9 on the top-left, while the MS9280 outputs D0..D9 top to bottom on one
side. Wired bit-for-bit, the bus needs every pair of lines to cross. The ADC bits are therefore wired to whichever
DCMI input keeps the bus planar and short:

| MS9280 bit | D0 | D1 | D2 | D3 | D4 | D5 | D6 | D7 | D8 | D9 |
|---|---|---|---|---|---|---|---|---|---|---|
| DCMI bit   | 5  | 6  | 7  | 9  | 4  | 8  | 3  | 2  | 1  | 0  |

The host undoes this with a 1024-entry lookup table, `adc = lut[dcmi & 0x3FF]`, where `lut[w]` collects DCMI
bit `map[k]` into ADC bit `k`. The MCU firmware stays a plain DMA copy. In host Python:
`lut = [sum(((w >> m) & 1) << k for k, m in enumerate([5, 6, 7, 9, 4, 8, 3, 2, 1, 0])) for w in range(1024)]`.

The DCMI pin options on port E (PE0, PE1, PE4..PE6) were avoided so port D/E stay free for the DAC and GPIO.

### Analog readout, debug, IO

| Signal | Pin | LQFP100 # | Notes |
|---|---|---|---|
| PD_DC (TIA DC output, received-power readout) | PA0 | 22 | ADC1_INP16. Next to VSSA/VREF+/VDDA (pins 19..21). |
| USB_CC1 (Type-C CC1, Rd 5.1 k) | PA1 | 23 | ADC1_INP17. Firmware reads the host's advertised current (Rp) before enabling the LEDs. Added in Phase 3. |
| USB_CC2 (Type-C CC2, Rd 5.1 k) | PA2 | 24 | ADC12_INP14. Same as CC1, for the other plug orientation. |
| SWDIO | PA13 | 72 | SWD header pin 4 |
| SWCLK | PA14 | 76 | SWD header pin 2 |
| NRST | NRST | 14 | SWD header pin 1, 100 nF to GND |
| BOOT0 | BOOT0 | 94 | 10 k pull-down |
| LED1 (status) | PE2 | 1 | Basic 0603 LED |
| LED2 (link/activity) | PE3 | 2 | Basic 0603 LED |
| DAC_SLEEP | PC13 | 7 | Static GPIO to the MS9708 SLEEP pin. PC13 is a VBAT-domain pin (3 mA, low speed), which is fine for a logic level. Moved from PE5 in Phase 4. |
| ADC_STBY (optional) | PE6 | 5 | MS9280 STBY. Tie or GPIO, decided in Phase 3. |

**Phase 4 pin move (layout):** DAC_CLK was TIM1_CH1 on PE9 (pin 39), which sits in the middle of the ULPI
fan-out on the bottom edge while the DAC sits at the top-left of the MCU. TIM15_CH1 on PE5 (pin 4, AF4,
DS12556 Table 8) sits next to the DAC, so the 10 MHz clock is ~8 mm long and never crosses the USB bus.
DAC_SLEEP moved from PE5 to PC13. PE9 is now unused.

Spare and useful: PE9, PA9/PA10 (USART1 TX/RX, could become test pads for a debug UART), PB3 (SWO, left unconnected
because Nick's SWD pinout has no SWO pin), PA15, PB2, PB14, PB15, PC1, PC4, PC5, PA7, PE7, PE8, PE10..PE15,
PD8..PD11, PD13..PD15. Unused pins carry no-connect flags in the schematic.

Clock outputs have 33 Ω series resistors at the MCU: R7 (MCO1 → USB3300 XI), R11 (TIM15_CH1 → DAC CLOCK) and
R12 (TIM4_CH1 → ADC CLK + DCMI_PIXCLK). VCAP pins 48 and 73 each have their own 2.2 µF (C18, C19).

### Power pins (LQFP100)

| Pins | Function | Notes |
|---|---|---|
| 11, 27, 50, 75, 100 | VDD | 100 nF each + bulk 4.7 µF |
| 10, 26, 49, 74, 99 | VSS | |
| 48, 73 | VCAP | 2.2 µF each (±20 %), low ESR. DS12556 Table 13. Supply configuration = LDO. |
| 21 | VDDA | 1 µF + 100 nF, from the analog 3.3 V rail |
| 20 | VREF+ | 1 µF + 100 nF, tied to VDDA |
| 19 | VSSA | |
| 6 | VBAT | Tie to VDD (no battery) |
| — | VDD33USB, VDDLDO | Not bonded on LQFP100. Not needed: the HS PHY is external. |

## Open question 1: can the USB3300 take its 24 MHz reference from MCO1?

**Yes.** USB3300 datasheet section 6.3: "If a clock oscillator is used the clock should be connected to the XI input and
the XO pin left floating. When a external clock is used the XI pin is designed to be driven with a 0 to 3.3 volt signal."
- Level: 0 to 3.3 V CMOS, so H750 MCO1 drives XI directly. No attenuation or AC coupling.
- Frequency: 24 MHz only. The USB3300 "does not support using an external 60MHz clock input".
- Accuracy: ±500 ppm total budget (Table 5-8). Any 3225 crystal meets this.
- Quality: the reference must be "clean enough to not corrupt the high speed eye". MCO1 is sourced from HSE
  directly (not the PLL), as CLAUDE.md requires.
- Start-up: the PHY has no clock until firmware enables MCO1. Firmware should then pulse `USB_PHY_RST`
  (or issue a ULPI reset) before starting OTG_HS.
- **No second crystal is needed.** Extended-part count stays at 10.

Other USB3300 facts for Phase 3:
- RBIAS: 12.0 kΩ ±1 % to GND.
- VDD1.8 (pins 15 + 26, tied together): 0.1 µF at pin 15 and 4.7 µF low-ESR at pin 26.
- VDDA1.8 (pin 29): 0.1 µF + 4.7 µF. Do **not** connect VDDA1.8 to VDD1.8 while the internal regulators are on.
- REG_EN (pin 31): pull high to use the internal regulators.
- VDD3.3 (pins 6, 16, 25, 30): 0.1 µF each.
- VBUS (pin 4): to connector VBUS through an optional series resistor of at most 820 Ω for transient protection.
- ID (pin 5): float (device only).
- CPEN (pin 3): no connect.
- EXTVBUS (pin 10): GND.
- Exposed pad: GND with a via array.
- CLKOUT (pin 14): 60 MHz to ULPI_CK.

## Open question 2: can the DCMI capture the ADC continuously?

**Yes, with one GPIO.** From AN5020:
- Hardware synchronization mode (ESS = 0): HSYNC and VSYNC are blanking signals. Data is "not valid in the
  parallel interface when VSYNC or HSYNC is at that level", meaning their programmed active level.
  With HSYNC held at its inactive level, every PIXCLK edge is captured while VSYNC is inactive.
- Continuous grab mode (section 5.5.2): after CAPTURE = 1 the DCMI "waits for the detection of a start of frame
  (the next DCMI_VSYNC ...)". **VSYNC tied to a constant level would never start a capture**, so VSYNC needs a
  firmware-controlled edge. This is why RX_GATE (PB4) drives DCMI_VSYNC (PB7). Firmware sets CAPTURE = 1 and then
  takes VSYNC from active to inactive. The capture then continues as one endless frame with no gaps.
- 10-bit width (EDM = 01): each sample is the 10 LSBs of a 16-bit halfword, two samples per 32-bit DCMI_DR word.
  At 10 MSPS that is 20 MB/s into RAM and over USB. TX is 10 MB/s. Both fit within USB 2.0 HS bulk throughput.
- PIXCLK limit: AHB/PIXCLK ≥ 2.5. 240 MHz / 10 MHz = 24, so there is plenty of margin (even 20 MSPS is fine).
- DMA: DMA1 or DMA2 via DMAMUX. Use circular or double-buffer mode. NDTR max 65535 words per buffer,
  which is 131070 samples ≈ 13 ms at 10 MSPS. Half/complete interrupts hand buffers to USB.
- Sampling edge: the MS9280 outputs data some ns after its clock edge, with pipeline latency. Capture on the
  clock edge that gives the most setup margin (PCKPOL), to be checked against the MS9280 tOD in Phase 3.

**The DCMI is suitable. The GPIO/timer-DMA fallback is not needed.**
