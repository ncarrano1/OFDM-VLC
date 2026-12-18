# Troubleshooting

Start with the **status LEDs** and `python3 -m ofdm_vlc status`; most problems show up there. For deeper firmware
issues read the RTT log over SWD (`firmware/README.md`).

## Board and USB

| Symptom | Likely cause | What to do |
|---|---|---|
| No LEDs at all | no power, or the MCU is not running | Check TP1 (5 V) and TP2 (3.3 V). With a blank or crashed MCU, flash the firmware (bring-up steps 1 and 2) |
| LED1 blinks fast (4 Hz) | a boot check failed: crystal, or no 60 MHz clock from the USB PHY | Read the RTT log. Bring-up step 3: 24 MHz at the PHY's XI pin, 60 MHz on ULPI_CK, PHY supply rails |
| LED1 and LED2 alternate | firmware crash | Reconnect; the RTT log shows the faulting address. Report it with the log |
| `list` shows no board | not enumerated, wrong cable, or libusb not loading | Use a data-capable USB-C cable; check LED2; see *libusb* below |
| macOS shows the board at 12 Mb/s (full speed) | High-Speed handshake failed | Try another cable and port, avoid hubs. If it persists it is a hardware timing issue: see `docs/design_notes.md`, ULPI deviations. Full speed still runs the bring-up tests at low sample rates |
| `could not load libusb` or `incompatible architecture` | the libusb found does not match Python's CPU type | Set `OFDM_VLC_LIBUSB` to a matching library, e.g. the universal one inside STM32CubeProgrammer (`.../STM32CubeProgrammer.app/Contents/Resources/bin/libusb-1.0.0.dylib`) |
| `board refused request ... host advertises < 1.5 A` | the port offers only default USB power | Use a USB-C port or charger with 1.5 A, or start the transmitter with **Force** / `--force` |
| `board refused request ... busy` | changing the sample rate while TX or RX runs | Stop both directions first (the GUI does this for you) |
| Status shows TX underruns | the computer cannot feed samples fast enough | Close other heavy programs; lower the sample rate; keep a single GUI per board |
| Status shows RX drops | the computer is not reading samples fast enough | Same as above. The RX ring holds 13 ms at 10 MSPS; occasional drops cost a frame |

## Link

| Symptom | Likely cause | What to do |
|---|---|---|
| No frames detected | TX off, boards not aimed, or the light is blocked | Check the TX side shows *TX on* and the RX side's received-light meter rises when the TX board is aimed at it |
| Frames detected but header failures | SNR too low for even the header | Move closer, aim better, shade the photodiode from room light, raise the TX level |
| Headers decode but CRC fails | the chosen modulation / code needs more SNR | Use a more robust preset (*robust* or *max-range*), or LDPC, or bit loading; check the per-subcarrier SNR plot |
| RX clipping % above 0 | the receiver is overloaded (too close or TX level too high) | Move the boards apart past ~0.8 m, or lower the TX level |
| TX clipping % high (> 1 %) | TX level (rms codes) too high | Lower the TX level; a little clipping is normal |
| SFO keeps drifting or is far beyond ±40 ppm | mis-detections, or a crystal problem | Check that frames decode; a value stuck far outside ±40 ppm suggests a wrong crystal |
| DSP load above 100 % (GUI warning) | the computer cannot decode in real time at this setting | Lower the sample rate, use a lighter modulation / code (64-QAM and LDPC cost the most), close the FEC waterfall run |
| Good BER but video stutters | not enough payload throughput for the video bit rate | Lower the video bit rate, or use a faster preset |
| Duplex link much worse than one-way | own light reflected back into the photodiode | Turn the boards slightly; avoid shiny surfaces between them |

## Applications

| Symptom | Likely cause | What to do |
|---|---|---|
| Camera or microphone stream fails immediately | macOS privacy permission | Allow your terminal app under Privacy & Security > Camera / Microphone, then retry |
| `ffmpeg not found` | ffmpeg not installed where the software looks | The software uses the `ffmpeg` and `ffplay` on PATH, else `/opt/homebrew/bin`. Install ffmpeg (e.g. Homebrew) |
| A received file never completes | chunks lost on a one-way link | Leave the sender running more rounds (the carousel repeats every chunk); with duplex on, missing chunks are requested automatically |
| Video shows grey blocks for a moment | a lost frame removed part of a video frame | Normal at the edge of range; the image repairs itself at the next key frame (every second) |
| Chat messages appear twice | they should not: duplicates are removed by message id | Make sure both ends run the same software version |
