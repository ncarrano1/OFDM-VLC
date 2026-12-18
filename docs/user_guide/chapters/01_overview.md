# What OFDM-VLC is

OFDM-VLC is a pair of identical circuit boards that send data through the air on **red light**. Each board plugs
into a computer over USB-C. One board's four LEDs flicker millions of times per second, too fast to see, and the
other board's photodiode picks the flicker up. The computers do all the radio-style signal processing in software:
the boards only turn samples into light and light back into samples, like a software-defined radio (SDR) for light.

With two boards and the host software you can:

- **Chat**: type text messages that appear on the other computer.
- **Send photos and files**: pictures show up in a preview window and are saved on the far side.
- **Stream live audio** from a microphone, and **live video** from a webcam or a video file.
- **Watch the link work**: the ideal constellation being sent and the noisy one being received, side by side, plus
  the SNR of every subcarrier, the bit error rate before and after error correction, and dozens of other live metrics.
- **Explore error-correcting codes**: switch between eleven codes, from none to LDPC, and compare them live on the
  same link, or plot full waterfall curves offline.
- **Run it all without hardware**: a built-in simulator models the LEDs, the light path, the photodiode amplifier and
  the ADC, so every feature can be tried before the boards arrive.

<figure markdown="1">
<svg viewBox="0 0 720 250" xmlns="http://www.w3.org/2000/svg" font-family="Helvetica, Arial, sans-serif" font-size="11">
  <defs>
    <marker id="ar" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#555"/></marker>
    <marker id="ar2" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#c0392b"/></marker>
  </defs>
  <rect x="5" y="40" width="150" height="160" rx="8" fill="#f4f6f8" stroke="#7f8c8d"/>
  <text x="80" y="60" text-anchor="middle" font-weight="bold">Computer A</text>
  <text x="80" y="82" text-anchor="middle">apps: chat, files,</text>
  <text x="80" y="96" text-anchor="middle">audio, video, BER</text>
  <text x="80" y="118" text-anchor="middle">link layer</text>
  <text x="80" y="140" text-anchor="middle">OFDM modem + FEC</text>
  <text x="80" y="162" text-anchor="middle">USB driver</text>
  <text x="80" y="186" text-anchor="middle" fill="#5f6b73" font-size="10">GUI: constellations, BER</text>
  <line x1="155" y1="120" x2="208" y2="120" stroke="#555" stroke-width="2" marker-end="url(#ar)"/>
  <line x1="208" y1="132" x2="155" y2="132" stroke="#555" stroke-width="2" marker-end="url(#ar)"/>
  <text x="181" y="112" text-anchor="middle" font-size="9">USB-C</text>
  <text x="181" y="150" text-anchor="middle" font-size="9">480 Mb/s</text>
  <rect x="210" y="40" width="130" height="160" rx="8" fill="#fff" stroke="#2c6fbb" stroke-width="1.5"/>
  <text x="275" y="60" text-anchor="middle" font-weight="bold">Board A</text>
  <text x="275" y="84" text-anchor="middle" font-size="10">STM32H750 + USB3300</text>
  <text x="275" y="110" text-anchor="middle" font-size="10">TX: DAC, LED driver</text>
  <text x="275" y="124" text-anchor="middle" font-size="10">4 red LEDs</text>
  <text x="275" y="150" text-anchor="middle" font-size="10">RX: photodiode, TIA,</text>
  <text x="275" y="164" text-anchor="middle" font-size="10">gain, 10-bit ADC</text>
  <circle cx="340" cy="117" r="7" fill="#e74c3c"/>
  <rect x="333" y="153" width="12" height="12" fill="#34495e"/>
  <line x1="350" y1="117" x2="452" y2="117" stroke="#c0392b" stroke-width="3" marker-end="url(#ar2)"/>
  <text x="400" y="104" text-anchor="middle" fill="#c0392b" font-weight="bold">red light, ~1-2.5 m</text>
  <line x1="452" y1="159" x2="350" y2="159" stroke="#c0392b" stroke-width="2" stroke-dasharray="6 4" marker-end="url(#ar2)"/>
  <text x="400" y="178" text-anchor="middle" fill="#c0392b" font-size="10">optional reverse</text>
  <text x="400" y="191" text-anchor="middle" fill="#c0392b" font-size="10">link (duplex)</text>
  <rect x="460" y="40" width="130" height="160" rx="8" fill="#fff" stroke="#2c6fbb" stroke-width="1.5"/>
  <text x="525" y="60" text-anchor="middle" font-weight="bold">Board B</text>
  <rect x="455" y="111" width="12" height="12" fill="#34495e"/>
  <circle cx="460" cy="159" r="7" fill="#e74c3c"/>
  <text x="525" y="110" text-anchor="middle" font-size="10">same design:</text>
  <text x="525" y="124" text-anchor="middle" font-size="10">either board can</text>
  <text x="525" y="138" text-anchor="middle" font-size="10">send, receive or both</text>
  <line x1="590" y1="120" x2="643" y2="120" stroke="#555" stroke-width="2" marker-end="url(#ar)"/>
  <line x1="643" y1="132" x2="590" y2="132" stroke="#555" stroke-width="2" marker-end="url(#ar)"/>
  <rect x="645" y="40" width="70" height="160" rx="8" fill="#f4f6f8" stroke="#7f8c8d"/>
  <text x="680" y="60" text-anchor="middle" font-weight="bold">Comp. B</text>
  <text x="680" y="110" text-anchor="middle" font-size="10">same</text>
  <text x="680" y="124" text-anchor="middle" font-size="10">software</text>
  <text x="360" y="232" text-anchor="middle" fill="#5f6b73" font-size="10">Each computer runs the whole modem; the boards stream raw samples (10 million per second each way by default).</text>
</svg>
<figcaption>The system: two computers, two identical boards, a beam of red light.</figcaption>
</figure>

## How the pieces fit

| Layer | Where it runs | What it does |
|---|---|---|
| Applications | host (Python) | Chat, file and photo transfer, audio and video (through ffmpeg), BER test, FEC lab |
| Link layer | host | Packs application messages into frames, schedules them, de-duplicates and reassembles on receive |
| Modem (PHY) | host | DCO-OFDM: 114 subcarriers, pilots, channel equalisation, QAM, bit loading, 11 error-correcting codes |
| Device driver | host | USB transfers to and from the board, or the simulated board |
| Firmware | STM32H750 on the board | Streams DAC samples to the LEDs and ADC samples from the photodiode at 5 to 20 MSPS |
| Analog | the board | LED driver (6.6 MHz bandwidth), photodiode amplifier (6.3 MHz), 8-bit DAC, 10-bit ADC |

## At a glance

| | |
|---|---|
| Light | 4 red LEDs (620 nm, 15° beam), ~28 mA each at bias, 53 mA peak |
| Detector | BPW34S PIN photodiode, 7.5 mm², transimpedance 374 kΩ in band |
| Samples | 8-bit DAC out, 10-bit ADC in, 5 to 20 MSPS (default 10), USB 2.0 High-Speed |
| Modulation | DCO-OFDM, 256-point FFT, 114 subcarriers (117 kHz to 4.53 MHz at 10 MSPS), BPSK to 64-QAM or per-subcarrier bit loading |
| Error correction | none, repetition, Hamming(7,4), convolutional (1/2, 2/3, 3/4), LDPC (1/2, 2/3, 3/4, 5/6), Reed-Solomon + convolutional |
| Data rate | at 10 MSPS: ~3 Mb/s of payload with QPSK r=1/2, ~6 Mb/s with 16-QAM r=1/2, up to ~14 Mb/s with 64-QAM r=3/4 at short range (64-QAM needs a fast computer, or a lower sample rate, to decode in real time) |
| Range (no optics) | about 2.3 m for QPSK, 1.6 m for 16-QAM, 1.1 m for 64-QAM (±3 dB: alignment, LED brightness binning, TX level) |
| Power | from the USB-C port: ~0.57 A average with the LEDs on (the host port must offer 1.5 A) |

<div class="warn" markdown="1">
**Eye safety.** The LED cluster is bright at close range. Do not stare into it from a few centimetres, especially with
`tx const --param 255` or during the bring-up tests.
</div>

## What is in the repository

| Folder | Contents |
|---|---|
| `hardware/` | KiCad project: schematic, 4-layer board, fabrication files for JLCPCB |
| `firmware/` | STM32H750 firmware (C, CMake), its bring-up checklist in `firmware/README.md` |
| `host/` | Python host software: driver, modem, link layer, apps, GUI, command line, simulator, tests |
| `sim/` | LTspice simulations of the LED driver and the receiver |
| `docs/` | Design notes, pin map, this guide |
