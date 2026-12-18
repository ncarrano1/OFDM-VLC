# Reference

## Specifications (rev A)

| | |
|---|---|
| Board | 60 × 50 mm, 4 layers, all parts on the top side, 4 × M3 holes |
| MCU | STM32H750VBT6, Cortex-M7 at 480 MHz (400 MHz on revision Y silicon) |
| USB | USB 2.0 High-Speed through a USB3300 ULPI PHY; USB-C receptacle; bus powered |
| USB ID | 1209:0001 (pid.codes test ID); serial number = the MCU's 96-bit unique ID |
| DAC | MS9708, 8 bits, latched by TIM15 at 5..20 MSPS |
| TX optics | 4 × red LED, 620 nm, 15°, 2 mA (code 0) to 53.2 mA (code 255) each, linear in the code |
| TX bandwidth | DAC to LED current −3 dB at 6.6 MHz (LTspice), phase margin ≥ 70° |
| Detector | BPW34S, reverse biased at 3 V |
| RX gain | 374 kΩ photocurrent to ADC input, 7.5 kHz to 6.3 MHz |
| ADC | MS9280, 10 bits, 1 Vpp span (1.15..2.15 V), clocked by TIM4 at 5..20 MSPS |
| RX noise | ~8.6 nA rms input referred (40 kHz..4.5 MHz) with 4 µA of room light |
| Sample rates | 240 MHz / N, N = 12..48: 20, 18.46, 17.14, 16, 15, ... 10 (default) ... 5 MSPS |
| Supply | ~0.36 A digital + LEDs, ~0.57 A average with LEDs biased; transmitter needs a 1.5 A USB-C port |

## Modem (PHY) parameters

| | |
|---|---|
| FFT | 256 points, cyclic prefix 32 samples |
| Subcarriers | k = 3..116 used (114); pilots at k = 7, 20, 33, 46, 59, 72, 85, 98, 111; 105 data |
| Modulations | BPSK, QPSK, 16-QAM, 64-QAM (Gray), or per-subcarrier bit loading (0, 1, 2, 4, 6 bits) |
| Frame | detection preamble 320 + training 576 + header 576 samples, then 288 per data symbol |
| Header | 64 bits: version 2, modulation 3, FEC 5, loading table 4, flags 4, length 14, sequence 16, CRC-16 16 |
| Payload | up to 8192 bytes, scrambled, CRC-32 |
| DC bias / TX level | code 128 / rms 36 codes by default (adjustable) |
| Sync | tracks sampling-clock offsets beyond ±40 ppm |

## Presets

| Preset | Modulation | Code | Payload rate at 10 MSPS (approx.) | Typical reach |
|---|---|---|---|---|
| max-range | BPSK | convolutional 1/2 | 1.8 Mb/s | ~2.6 m |
| robust | QPSK | convolutional 1/2 | 3.6 Mb/s | ~2.3 m |
| balanced | 16-QAM | convolutional 1/2 | 7.2 Mb/s | ~1.6 m |
| ldpc | 16-QAM | LDPC 1/2 | 7.2 Mb/s | ~1.8 m |
| fast | 64-QAM | convolutional 3/4 | 16 Mb/s | ~1.1 m |
| uncoded | QPSK | none | 7.3 Mb/s | ~1.4 m |

Rates are the raw payload capacity of long frames; frame overhead and idle gaps reduce them by 5 to 15 %.

## USB protocol summary

| Request | Code | Direction | Argument |
|---|---|---|---|
| GET_INFO | 0x01 | IN, 64 B | firmware and hardware identity, clocks, boot checks |
| GET_STATUS | 0x02 | IN, 64 B | state, rate, counters, received light, USB power class, last error |
| SET_RATE | 0x10 | OUT | wValue = sample rate in kHz (5000..20000) |
| TX_START | 0x11 | OUT | wValue = source (0 USB, 1 ramp, 2 const, 3 tone, 4 square), wIndex = parameter, bit 15 = force |
| TX_STOP | 0x12 | OUT | |
| RX_START | 0x13 | OUT | wValue bit 0 = sample on the rising ADC clock edge |
| RX_STOP | 0x14 | OUT | |
| SET_DAC_PHASE | 0x15 | OUT | timer ticks, 0 = automatic |
| SET_TX_IDLE | 0x16 | OUT | DAC code played between bursts |
| CLEAR_COUNTERS | 0x17 | OUT | |

Bulk endpoints: **0x01 OUT**, one byte per TX sample; **0x81 IN**, two bytes per RX sample, in blocks of 8192
samples. The first sample of each block carries a 5-bit sequence number (bits 14:10) and a discontinuity flag
(bit 15). The full definition is `firmware/src/protocol.h`.

## Where things are

| Path | What |
|---|---|
| `firmware/README.md` | Firmware build, flashing, RTT log, the full bring-up checklist |
| `firmware/src/protocol.h` | USB protocol |
| `firmware/src/board.h` | MCU pin map (checked by `firmware/tools/check_pins.py`) |
| `host/DESIGN.md` | Host software structure and interfaces |
| `host/ofdm_vlc/phy/` | Modem and error-correcting codes |
| `host/ofdm_vlc/link/`, `apps/`, `gui/` | Link layer, applications, GUI |
| `host/ofdm_vlc/sim/` | Optical channel model and simulated boards |
| `host/tools/fec_explorer.py` | Offline FEC waterfall curves |
| `docs/design_notes.md` | Hardware design calculations, simulations and decisions |
| `docs/pinout.md` | MCU pin assignment and why |
| `docs/user_guide/` | Sources of this guide (`build_guide.py` rebuilds the PDF) |
