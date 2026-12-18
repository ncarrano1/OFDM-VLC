# The hardware

<figure>
<img src="../layout/board_top.png" alt="Top of the ofdm_vlc board" style="max-height:95mm">
<figcaption>Top side, 60 × 50 mm, four layers. The red LED cluster sits at one end; the photodiode, 40 mm away,
at the other.</figcaption>
</figure>

## What is on the board

| Part | Where | What to know |
|---|---|---|
| **TX LEDs** D1-D4 | LED end, labelled "TX LEDs" | Four red 15° LEDs driven together. Never above 60 mA each; the hardware caps them at 53 mA |
| **RX photodiode** D5 | opposite end, labelled "RX photodiode" | Keep it clean and unobstructed; it also measures ambient light |
| **USB-C** J1 | edge | Power and data. Use a port that offers 1.5 A (all Mac USB-C ports do) |
| **SWD header** J2 | 2×5, 1.27 mm | Programming. Custom pinout, see *Installing the software* |
| **Status LEDs** | near the MCU | LED1 = status, LED2 = USB link / activity (table below) |
| **Test points** TP1-TP7 | labelled pads | For the bring-up checklist: 5V, 3V3, GND, DAC_OUT, ISENSE, TIA_OUT, ADC_IN |
| **Mounting holes** | 4 corners | M3, for a stand that holds the board upright |

### Status LEDs

| LED | Pattern | Meaning |
|---|---|---|
| both | on for 0.3 s after power-up | lamp test |
| LED1 | short blink once a second | firmware running normally |
| LED1 | fast blink (4 per second) | a boot check failed (crystal, or no USB PHY clock); see *Troubleshooting* |
| LED2 | on | connected to a computer (USB configured) |
| LED2 | flickering | samples streaming |
| LED1 and LED2 | alternating | firmware fault (crash); reconnect, and report the RTT log |

### Test points

| Pad | Signal | Typical value |
|---|---|---|
| TP1 | 5V (USB VBUS) | 4.75 to 5.25 V |
| TP2 | 3V3 (digital) | 3.30 V |
| TP3 | GND | |
| TP4 | DAC_OUT (filtered DAC voltage) | 20 mV (code 0) to 532 mV (code 255) |
| TP5 | ISENSE (mean LED emitter voltage, 10 Ω per LED) | same as TP4; mV / 10 = mA per LED |
| TP6 | TIA_OUT (photodiode amplifier) | 1.98 V in the dark, lower with light (4.7 mV per µA) |
| TP7 | ADC_IN (after the gain stages) | centred on 1.65 V, must stay inside 1.15 to 2.15 V |

## Setting up a link

1. **Stand the boards upright, facing each other**, component sides towards each other, 1 to 2 m apart. A board's LED
   cluster and photodiode sit at opposite ends. Two boards facing each other (one rotated 180° about the vertical
   axis) therefore have each board's LEDs opposite the other board's photodiode, ready for duplex.
2. **Plug each board into its computer** (or both into one computer with two USB-C ports).
3. **Aim.** Open the received-light meter (GUI device panel, or `python3 -m ofdm_vlc power`) on the receiving side
   while the other board transmits, and turn or tilt the boards for the highest reading. The LED beam is 15° wide,
   so at 1 m the light spot is about 26 cm across: aiming is easy at 1 m and gets critical past 2 m.
4. **Mind the room light.** The receiver filters out mains flicker (100/120 Hz) and anything below a few kHz, but
   direct sunlight or a bright lamp shining into the photodiode adds noise and can saturate the amplifier. A
   receiver in its own shadow works best.

<div class="tip" markdown="1">
**Range.** Without lenses, expect roughly 2.3 m for QPSK, 1.6 m for 16-QAM and 1.1 m for 64-QAM. A cheap plastic
lens or reflector in front of the photodiode adds range quickly (received power grows with collection area).
</div>

## Power

The board takes everything from USB-C: about 0.36 A for the digital side and up to ~0.57 A on average with the LEDs
on. USB 2.0 alone only guarantees 0.5 A, so the firmware reads the USB-C current advertisement (the CC pins) and
**refuses to start the transmitter unless the computer offers at least 1.5 A**. Receiving always works.

- Mac USB-C ports and most USB-C chargers advertise 1.5 A or 3 A: no action needed.
- A USB-A port with an A-to-C cable advertises only the default 0.5 A. The GUI's **Force** option, or `--force` on the
  command line, starts the transmitter anyway. Only do this if you know the port can supply the current.

The device panel shows the advertised class (*default USB*, *1.5 A* or *3.0 A*) and the CC voltages.
