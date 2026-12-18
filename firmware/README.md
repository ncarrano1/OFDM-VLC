# ofdm_vlc firmware (STM32H750VBT6)

Bring-up and streaming firmware for the ofdm_vlc rev A board: a USB 2.0 High-Speed "light SDR". The host computer
runs the whole modem (`host/`); the board moves raw samples:

- **TX:** host -> USB bulk OUT (EP 0x01) -> 8 x 16 KB ring in AXI SRAM -> DMA1 stream 0, one byte write into
  `GPIOD->ODR[7:0]` per TIM15 update -> MS9708 DAC (PD0..PD7), clocked by TIM15_CH1 on PE5.
- **RX:** MS9280 ADC, clocked by TIM4_CH1 on PD12 (which is also DCMI_PIXCLK) -> DCMI 10-bit continuous capture ->
  DMA2 stream 1 -> 16 x 16 KB ring -> USB bulk IN (EP 0x81).
- **Sample rate:** 240 MHz / N for both chains, N = 12..48 (20..5 MSPS), default 10.000 MSPS.
- **Also:** received-light DC level and the USB-C CC voltages on ADC1, status LEDs, and an RTT log over SWD.

| | |
|---|---|
| Image size | 22.8 KB of 128 KB flash (17 %), 21.5 KB DTCM incl. 16 KB stack, 432 KB AXI SRAM for sample rings |
| Clocks | HSE 24 MHz -> PLL1 480 MHz (rev V, VOS0); 400 MHz on rev Y parts. AHB 240 MHz, timers 240 MHz |
| USB | TinyUSB 0.21.0 on OTG_HS + USB3300 ULPI; vendor class; HS with FS fallback; WinUSB descriptors |
| Protocol | `src/protocol.h` (mirrored by `host/ofdm_vlc/protocol.py`, checked by `host/tests/test_protocol.py`) |
| Pins | `src/board.h` (one table); `tools/check_pins.py` checks it against `docs/pinout.md` and the KiCad netlist |

## Build

Needs only `arm-none-eabi-gcc` and GNU make (macOS's `/usr/bin/make` works). Homebrew's gcc is fine: there is no
newlib, so the firmware brings its own `memcpy` and `printf`. Third-party code is vendored in `third_party/`, pinned to
release tags with their licenses (versions in `third_party/VERSIONS.txt`):
- ST cmsis-device-h7 v1.10.8 (3 headers);
- Arm CMSIS 5.9.0 Core headers;
- TinyUSB 0.21.0 (device stack and the dwc2 driver).

```bash
make
```

Outputs: `build/ofdm_vlc_fw.elf`, `.bin`, `.hex`, `.map`. The link fails if the image exceeds 128 KB.
The build is warning-free with `-Wall -Wextra -Wshadow -Wformat=2 -Wmissing-prototypes -Wdouble-promotion`.

Options; each builds into its own folder, `build-<option>/`:

| Option | Effect |
|---|---|
| `make STANDALONE=1` | Starts a DAC ramp and RX capture at boot, without a host (steps 5 and 6 without USB) |
| `make FORCE_FS=1` | Enumerates at full speed through the USB3300 (if high-speed chirp fails) |
| `make DWC2_DMA=1` | OTG_HS internal DMA instead of CPU FIFO copies (more headroom at 20 MSPS) |

`CMakeLists.txt` builds the identical image for those who use CMake (`cmake -B build-cmake && cmake --build
build-cmake`, options `-DOFDM_STANDALONE_TEST=ON`, `-DOFDM_USB_FORCE_FS=ON`, `-DOFDM_USB_DWC2_DMA=ON`).

Check the pin table any time:

```bash
python3 tools/check_pins.py
```

## Flash and log over SWD

J2 uses Nick's pinout, **not** the Arm 10-pin Cortex layout, so a standard 10-pin cable will not work. Wire a
custom cable (the ST-Link only senses 3V3; power the board from USB-C):

| J2 pin | Signal | ST-Link/V2 20-pin | STDC14 (V3MINIE) | Arm 10-pin |
|---|---|---|---|---|
| 1 | NRST | 15 | 12 | 10 |
| 2 | SWCLK | 9 | 6 | 4 |
| 4 | SWDIO | 7 | 4 | 2 |
| 5, 6 | GND | 4 (any even 4..20) | 5, 7 | 3, 5 |
| 7, 8 | 3V3 (target sense) | 1 | 3 | 1 |
| 3, 9, 10 | NC | | | |

Program (OpenOCD, installed in Homebrew):

```bash
make flash
```

STM32CubeProgrammer works too:

```bash
"/Applications/STMicroelectronics/STM32Cube/STM32CubeProgrammer/STM32CubeProgrammer.app/Contents/MacOs/bin/STM32_Programmer_CLI" -c port=SWD mode=UR -w build/ofdm_vlc_fw.elf -v -rst
```

RTT log (the board has no UART or SWO pin): start the server, then read it with `nc`:

```bash
make rtt
```

```bash
nc localhost 19021
```

A healthy boot looks like this:

```
=== ofdm_vlc firmware 1.0 (protocol 1), built Dec 18 2026 ===
MCU dev 0x450 rev 0x2003 (V), SYSCLK 480 MHz, timers 240 MHz, HSE ok
USB-C CC1 905 mV, CC2 0 mV -> host offers 1.5 A; photodiode DC 1975 mV
sample rate 10000000 Hz (divider 24, range 12..48)
ULPI_CK 60.000 MHz (ok)
OTG_HS core reset ok
USB device stack started on OTG_HS (ULPI)
USB mounted
USB configured, high speed
[5 s] usb HS | TX off in 0 played 0 under 0 | RX off cap 0 sent 0 drop 0 ovr 0 | PD 1975 mV | dma err 0
```

## Status LEDs

| LED | Pattern | Meaning |
|---|---|---|
| both | on for 0.3 s after reset | lamp test |
| LED1 (status) | short blink every second | running normally |
| LED1 | fast blink, 4 Hz | a boot check failed: HSE/PLL, or the OTG core reset (no 60 MHz ULPI clock). Read the RTT log |
| LED2 (link) | off / on | USB not configured / enumerated |
| LED2 | flicker | samples streaming |
| LED1 + LED2 | alternating | CPU fault; the RTT log has the faulting PC (`g_fault_info` in RAM) |

## Host side

All host commands below run from `host/` with Anaconda's Python (numpy, scipy, numba, PyQt5):
`cd host && python3 -m ofdm_vlc <command>`. `python3 -m ofdm_vlc --help` lists them. Every command takes
`--serial` to pick one board when two are plugged in.

USB access needs libusb-1.0 matching the Python's CPU architecture. On this Mac the x86_64 Anaconda Python cannot load
Homebrew's arm64 libusb, so the host code falls back to the universal copy inside STM32CubeProgrammer; elsewhere set
`OFDM_VLC_LIBUSB=/path/to/libusb-1.0.dylib`. Linux needs a udev rule for 1209:0001; Windows binds WinUSB
automatically (Microsoft OS 2.0 descriptors).

## Bring-up checklist

Do the steps in order; each one assumes the previous ones passed. Values come from `docs/design_notes.md`.

### 1. Power rails (blank MCU, before any firmware)

1. With no power, check resistance to GND: VBUS (TP1), 3V3 (TP2) and 3V3_A (U7 output / C26). Expect more than a
   few hundred ohms (capacitors charging), never a dead short.
2. Power from USB-C through a USB power meter, or from a 5 V bench supply limited to 400 mA.
3. Expect:

   | Rail / point | Expected |
   |---|---|
   | TP1 5V (VBUS) | 4.75..5.25 V |
   | TP2 3V3 (U6) | 3.30 V +-2 % |
   | 3V3_A (U7 out, MCU VDDA pin 21) | 3.30 V +-2 % |
   | USB3300 VDD1.8 (pins 15/26) and VDDA1.8 (pin 29) | ~1.8 V (internal regulators, REG_EN high) |
   | MCU VCAP (C18, C19) | 1.0..1.4 V |
   | VREF_TIA (R52/R53 junction) | 1.98 V |
   | VMID (R65/R66) | 1.65 V |
   | Supply current | 0.1..0.35 A |

   A blank board's current varies: the DAC is awake with no clock and holds a random code, so the LEDs can sit
   anywhere between 2 and 53 mA each. The firmware puts the DAC to sleep (LED keep-alive, 2 mA each) at boot.
4. Feel U6 (AMS1117 3V3): warm is normal (~0.6 W at full load), too hot to touch in seconds is not.

### 2. SWD

1. Connect the custom cable (table above) with the board powered from USB-C.
2. Read the device ID:

   ```bash
   openocd -f interface/stlink.cfg -f target/stm32h7x.cfg -c "init" -c "mdw 0x5C001000" -c "mdh 0x1FF1E880" -c "exit"
   ```

   Expect `0x20036450` (DBGMCU_IDCODE: dev 0x450, rev V; `0x10036450` = rev Y, which runs at 400 MHz) and a flash
   size of `0x0080` (128 KB).
3. Build and flash: `make && make flash`. Both LEDs light for 0.3 s, then LED1 blinks once a second.
4. Start the RTT log and compare with the healthy boot above.

If OpenOCD cannot connect: hold NRST low with `-c "reset_config srst_only srst_nogate connect_assert_srst"`; check
NRST (C29), BOOT0 low (R6), and the cable mapping.

### 3. MCO1 and the PHY clock

1. Scope PA8 / R7 or USB3300 XI: **24.000 MHz**, 0..3.3 V. This is HSE forwarded by MCO1 (`RCC_CFGR.MCO1 = HSE, /1`).
2. USB_PHY_RST (PE4) goes low about 10 ms after reset; before that the PHY is held in reset.
3. USB3300 CLKOUT -> ULPI_CK (PA5): **60.000 MHz**. The RTT log reports the firmware's own measurement
   (`ULPI_CK 60.000 MHz (ok)`) and `OTG_HS core reset ok`. The core reset cannot finish without this clock, so a
   timeout there (and LED1 blinking at 4 Hz) means no PHY clock.
4. If there is no 60 MHz: check 24 MHz at XI (pin 28) with XO open, the 1.8 V regulator outputs, REG_EN high,
   RESET (pin 9) low, RBIAS 12.0 k, and the PHY's exposed-pad ground.

### 4. USB High-Speed enumeration

1. Plug into a Mac USB-C port (they advertise 1.5 A, which TX needs).
2. `system_profiler SPUSBDataType` lists **OFDM-VLC light SDR**, vendor 0x1209, product 0x0001, serial = 24 hex
   digits, **Speed: Up to 480 Mb/s**.
3. `python3 -m ofdm_vlc info` shows high speed, the measured ULPI clock and the boot checks.
   `python3 -m ofdm_vlc status` shows the USB power class (CC1 or CC2 ~0.9 V = 1.5 A) and the received light.
4. LED2 turns on.
5. Stream check: `python3 -m ofdm_vlc metrics --seconds 10` runs the receiver and prints the live counters.
   RX blocks dropped and DCMI overruns should stay at 0.

If it enumerates at **12 Mb/s only**, the high-speed chirp failed. Suspect ULPI timing: CK is routed longer than
DIR/NXT (`docs/design_notes.md`, deviation 1). Also suspect signal integrity on D+/D-, so try another cable and port.
A `make FORCE_FS=1` build confirms the rest works at full speed: ~1 MB/s, enough for steps 5 and 6.
If it does not enumerate at all: check the RTT log, then probe STP/DIR/NXT for activity after plugging in.

### 5. DAC ramp at the ISENSE test point (TP5)

1. `python3 -m ofdm_vlc tx ramp`. The LEDs light; don't stare into them.
2. Scope TP5 (ISENSE, the mean of the four emitter voltages; 10 ohm per LED): a sawtooth from ~20 mV to ~532 mV at
   fs/256 = **39.06 kHz** at 10 MSPS. TP4 (DAC_OUT, the filtered DAC voltage) shows the same shape.
3. Static levels with `python3 -m ofdm_vlc tx const --param <code>` (+-5 %: MS9708 reference and RSET tolerance):

   | Code | TP5 ISENSE | Current per LED |
   |---|---|---|
   | 0 | 20 mV | 2.0 mA (keep-alive) |
   | 64 | 148 mV | 14.8 mA |
   | 128 | 277 mV | 27.7 mA (DCO bias) |
   | 192 | 405 mV | 40.5 mA |
   | 255 | 532 mV | 53.2 mA (never above 60 mA) |

   Check each LED: the voltage across each 10 ohm emitter resistor (R29..R32) should match TP5 within ~10 %.
   At code 255 the board draws ~0.2 A more than with TX off.
4. DAC bus timing: `python3 -m ofdm_vlc tx square` toggles PD0 every sample. Scope DAC_CLK (R11) and PD0. Data must
   change at least 2 ns before and 1.5 ns after each rising clock edge.
   - DAC_CLK falls at the timer update, which is also the DMA request; the data edge follows after the DMA latency.
   - The clock rises `dac_phase` ticks (4.17 ns each) later. A byte written L ns after the update is latched one
     period later if `phase x 4.17 + 1.5 < L < T + phase x 4.17 - 2` ns.
   - The automatic phase (2 ticks at 10 MSPS) allows 10..106 ns. If L comes out near an edge of that window
     (most likely at 20 MSPS), set the phase: `python3 -m ofdm_vlc dacphase <ticks>`.
5. `python3 -m ofdm_vlc tx stop`: TP5 returns to ~20 mV (DAC asleep, keep-alive current).
6. Without a host, `make STANDALONE=1` builds firmware that runs the ramp from boot.

### 6. Photodiode TIA response

1. Cover D5: TP6 (TIA_OUT) = **1.98 V** and `status` shows PD_DC ~1980 mV, ~0 uA. Room light lowers TIA_OUT by
   4.7 mV per uA of photocurrent.
2. Point a transmitting board at D5 from ~1 m. On the transmitter, `python3 -m ofdm_vlc tx tone --param 16`
   gives 625 kHz at 10 MSPS: a sine of +-100 codes around 128.
   - TP6 shows the tone, a few mV.
   - TP7 (ADC_IN) shows it amplified about 80 times, centred on 1.65 V. It must stay inside 1.15..2.15 V; move
     the boards apart if it clips.
3. Frequency response: step `tx tone --param` through 64, 32, 16, 8 and 4 (156 kHz .. 2.5 MHz at 10 MSPS). TP7 amplitude should be
   flat within ~1 dB (simulation: -0.6..-1.1 dB at 5 MHz, -3 dB at 6.3 MHz).
4. `python3 -m ofdm_vlc rx-capture 1000000 --out tone.npy --png tone.png` shows a clean sine and a single spectral line.
   A clean sine also proves the ADC->DCMI bit-order LUT. At 20 MSPS compare `adcedge falling` and
   `adcedge rising` and keep the edge without glitches.
5. `python3 -m ofdm_vlc power` is a live received-light meter for aiming the boards.

### 7. Board-to-board link: low rate first, then 10 MSPS

1. Two boards face each other ~1 m apart (LED cluster towards the other board's photodiode), on one computer
   (two USB ports, select boards with `--serial`) or two.
2. Set **5 MSPS** on both: `python3 -m ofdm_vlc rate 5`.
3. RX side: `python3 -m ofdm_vlc ber --role rx --serial <B>`, or the GUI.
   TX side: `python3 -m ofdm_vlc ber --role tx --serial <A> --preset robust` (BER test frames, QPSK r=1/2).
4. Expect frames detected, a tight QPSK constellation, pre-FEC BER below 1e-3 and post-FEC BER 0 at ~1 m.
   `status` on both boards shows no TX underruns and no RX drops.
5. Then **10 MSPS**, then higher presets (16-QAM, 64-QAM). Compare SNR against distance with the design-notes table:
   24.5 dB at 1.0 m, 15 dB at 1.7 m, 9 dB at 2.5 m.
6. Then the applications (chat, files/photos, audio, video): see `docs/user_guide.pdf`.

## Firmware structure

| File | Role |
|---|---|
| `src/main.c` | Boot sequence and main loop |
| `src/system.c` | Power (LDO, VOS0), HSE, PLL1, bus dividers, flash wait states, MCO1, HSI48, SysTick, DWT delays |
| `src/board.h`, `board.c` | The pin table and GPIO setup generated from it |
| `src/ulpi_phy.c` | PC2_C/PC3_C analog switches, OTG clocks, USB3300 reset, ULPI clock measurement, core reset check |
| `src/stream.c` | TIM15 + DMA1 DAC streaming, TIM4 + DCMI + DMA2 ADC streaming, test patterns, ring bookkeeping |
| `src/sense.c` | ADC1: photodiode DC level, CC1/CC2, USB power class |
| `src/usb_app.c`, `usb_desc.c`, `tusb_config.h` | TinyUSB glue, vendor requests, descriptors, transfer pump |
| `src/log.c` | SEGGER-RTT-compatible log and a small printf |
| `src/leds.c`, `startup.c`, `libc_min.c`, `libc/` | LEDs, vector table and fault report, minimal C library |
| `linker/stm32h750vb.ld` | Flash 128 KB; DTCM for data and stack; AXI SRAM for DMA buffers |

Design choices worth knowing:
- **D-cache off, I-cache on.** Every DMA buffer (DAC/ADC rings, USB) stays coherent with no cache maintenance; the
  CPU only orchestrates.
- **Rings.** Each ring counter has a single writer (main loop or one interrupt), so there are no locks.
  - TX: the DAC starts after 4 blocks are queued (6.5 ms at 10 MSPS). On underrun the DMA plays a block of the
    idle code (`idle` command, default 128 = DCO bias), so gaps don't upset the receiver's AC coupling.
  - RX: when the host stops reading, blocks go to a trash buffer. The next delivered block is flagged
    (protocol.h tag bit 15) and its sequence number jumps.
- **Power gating.** TX refuses to start unless the USB-C host advertises at least 1.5 A (CC voltage). `--force`
  overrides it. The design draws ~0.57 A with the LEDs biased.
- **DCMI as a free-running ADC port.**
  - HSYNC is held at its "valid" level by R8 (HSPOL = 1). VSYNC comes from RX_GATE (PB4): high = blanking, so its
    falling edge starts one endless frame.
  - A DCMI overrun makes the DCMI wait for a new frame; the interrupt re-pulses RX_GATE.

## Known limits

- Untested on hardware: rev A boards have not arrived. Steps 3 and 4 above are the main hardware risk (ULPI through
  the PC2_C/PC3_C switches, CK routed longer than DIR/NXT); the main firmware risk is the DMA-to-GPIO latency, which
  step 5 measures.
- 20 MSPS RX needs 40 MB/s over USB, close to the practical high-speed bulk limit. Use `make DWC2_DMA=1` and
  expect occasional drops (reported, not silent). 10 MSPS duplex (30 MB/s) is the design point.
- VID 0x1209 / PID 0x0001 is the pid.codes test PID for private use. Request a free PID from pid.codes before
  publishing hardware.
