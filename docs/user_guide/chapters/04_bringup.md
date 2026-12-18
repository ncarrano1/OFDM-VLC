# First power-up: the bring-up checklist

Do this once per new board, in this order. Each step assumes the previous one passed. The full procedure, with
probe points and expected log output, is in `firmware/README.md`; this is the short version.

| # | Step | Do | Pass when |
|---|---|---|---|
| 1 | Power rails | Power from USB-C through a USB power meter. Blank MCU is fine | TP1 4.75..5.25 V, TP2 3.30 V, 3V3_A 3.30 V, 0.1..0.35 A |
| 2 | SWD | Custom cable, read the chip ID, flash the firmware | ID `0x20036450`, LEDs: lamp test then LED1 blinks 1 Hz |
| 3 | MCO1 and PHY clock | Scope PA8 / R7, then the USB3300 clock out | 24.000 MHz into the PHY, 60.000 MHz back; RTT log `OTG_HS core reset ok` |
| 4 | USB enumeration | Plug into the Mac; `python3 -m ofdm_vlc info` | "high speed (480 Mb/s)"; LED2 on |
| 5 | DAC ramp | `python3 -m ofdm_vlc tx ramp`; scope TP5 ISENSE | 20 → 532 mV sawtooth at 39 kHz (10 MSPS); `tx const --param 128` gives 277 mV |
| 6 | Photodiode | Cover D5, then shine the other board's `tx tone --param 16` at it | TP6 1.98 V dark; a clean 625 kHz sine at TP6 and TP7 and in `rx-capture` |
| 7 | Board-to-board | Both at 5 MSPS, BER test with the robust preset, then 10 MSPS | Frames decode, post-FEC BER 0 at ~1 m, no underruns or drops |

<div class="note" markdown="1">
**Why this order.** Each step isolates one risk: power before silicon; debugger access before the code it loads;
the PHY clock before USB, since USB cannot work without it; USB before the sample paths, which need it; the
transmitter before the receiver, so the receiver has a known signal; slow before fast.
</div>

## Expected values for step 5

| DAC code | TP5 ISENSE | Current per LED |
|---|---|---|
| 0 | 20 mV | 2.0 mA (keep-alive) |
| 64 | 148 mV | 14.8 mA |
| 128 | 277 mV | 27.7 mA (DCO bias) |
| 192 | 405 mV | 40.5 mA |
| 255 | 532 mV | 53.2 mA |

Tolerance is about ±5 %. Each LED's own current is the voltage across its 10 Ω emitter resistor (R29 to R32)
divided by 10 Ω; all four should agree within about 10 %.

## Two fine-tuning knobs

- **DAC latch phase** (`dacphase`). The DAC latches each sample on the rising edge of its clock; the firmware places
  that edge a programmable number of 4.17 ns timer ticks after the moment the sample is written. The automatic setting
  suits 5 to 15 MSPS. If the `tx square` pattern shows data changing within ~2 ns of the clock edge on a scope, change it.
- **ADC sampling edge** (`adcedge`). The camera interface can read the ADC on the falling (default) or the rising
  clock edge. At 20 MSPS one may be cleaner: capture a tone with each and keep the edge without glitches.

Both persist only until the board is unplugged. Set them again from the GUI's Bring-up tab or the command line.
