# Installing the software

There are two pieces: the **firmware**, flashed once into each board, and the **host software**, which runs on each
computer. The host software also runs entirely without boards (simulator), so you can install and try it first.

## Host software

The host software is plain Python in `host/`. Nothing needs installing into the system Python: it runs from its
folder.

| Needs | Why | On this project's Mac |
|---|---|---|
| Python 3.9+ with numpy, scipy, numba, matplotlib, PyQt5 | modem, GUI | Anaconda Python, `/opt/anaconda3/bin/python3` |
| libusb-1.0 (same CPU architecture as that Python) | USB access to the boards | found automatically (see below) |
| ffmpeg and ffplay | audio and video capture, encoding and playback | Homebrew, `/opt/homebrew/bin` |

Check that it works, without any board attached:

```bash
cd host
python3 -m ofdm_vlc --help
python3 -m pytest -q
```

The test suite takes about a minute. It exercises the protocol, the driver, the modem, every error-correcting
code, the link layer and the applications against simulated boards.

### libusb on macOS

The host talks to the board through libusb-1.0 using Python's `ctypes` (no `pyusb` needed). The library must match
the CPU architecture of the Python that runs it. Anaconda's Python on Apple Silicon is often an Intel (x86_64)
build running under Rosetta, and then Homebrew's arm64 libusb cannot be loaded. The host code searches, in order:

1. the path in the environment variable `OFDM_VLC_LIBUSB`;
2. the system's library search (`ctypes.util.find_library`);
3. Homebrew and MacPorts locations;
4. the universal (x86_64 + arm64) libusb inside STM32CubeProgrammer, if it is installed.

`python3 -m ofdm_vlc list` prints which library it loaded. On Linux, install `libusb-1.0-0` and add a udev rule
for USB ID `1209:0001`. On Windows nothing is needed: the board identifies itself as a WinUSB device.

### Camera and microphone permission (macOS)

The first time you stream from the camera or microphone, macOS asks whether your terminal app (Terminal, iTerm,
VS Code) may use it. Allow it, then restart the stream. If you missed the prompt: System Settings > Privacy &
Security > Camera (or Microphone), then turn on your terminal app.

## Firmware

Each board needs the firmware once (and again after updates). You need:

- an **ST-Link** programmer (V2, V3 or a Nucleo board's on-board ST-Link) and OpenOCD, or STM32CubeProgrammer;
- a **custom cable**: the board's 2×5 1.27 mm SWD header J2 uses Nick's pinout, not the standard Arm layout.

| J2 pin | Signal | ST-Link/V2 20-pin | STDC14 (V3MINIE) | Arm 10-pin |
|---|---|---|---|---|
| 1 | NRST | 15 | 12 | 10 |
| 2 | SWCLK | 9 | 6 | 4 |
| 4 | SWDIO | 7 | 4 | 2 |
| 5, 6 | GND | any even pin 4..20 | 5, 7 | 3, 5 |
| 7, 8 | 3V3 (sense only) | 1 | 3 | 1 |

<div class="warn" markdown="1">
A standard 10-pin Cortex debug cable plugged straight into J2 connects the wrong signals. It will not damage
anything, but it will not work either. Power the board from USB-C while programming; the ST-Link does not power it.
</div>

Build and flash (from the repository root):

```bash
cd firmware
make
make flash
```

The build needs only `arm-none-eabi-gcc` and make; everything else is in the repository (CMake works too, see
`firmware/README.md`). After flashing, both status
LEDs light for 0.3 s, then LED1 blinks once a second. If you plug the board into the computer, LED2 turns on once
it has enumerated.

Confirm from the host:

```bash
cd host
python3 -m ofdm_vlc list
python3 -m ofdm_vlc info
```

`info` should report **high speed (480 Mb/s)**, a measured ULPI clock of 60.000 MHz, and all boot checks passed.
`firmware/README.md` explains the firmware build options and how to read the firmware's log over SWD.
