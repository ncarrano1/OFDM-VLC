# Command-line reference

Run from the `host/` folder: `python3 -m ofdm_vlc <command> [options]`. `--help` after any command lists its
options. Every command accepts the common options below.

## Common options

| Option | Meaning |
|---|---|
| `--serial S` | board to use (from `list`); default: the first one found |
| `--rate MSPS` | set the sample rate (5..20) before starting |
| `--name NAME` | node name shown to the far end (chat, logs) |
| `--sim` | use simulated boards; a second simulated board plays the far end |
| `--sim-distance M` | simulated distance between the boards (m) |
| `--sim-speed X` | simulated time per wall-clock second (default 0.25) |
| `--sim-fast` | run the simulation as fast as possible |
| `--sim-ambient UA` | simulated room light (µA of photocurrent) |
| `--sim-channel` | `physical` (full model), `ideal`, or `auto` |

Commands that transmit also take:

| Option | Meaning |
|---|---|
| `--preset P` | `max-range`, `robust`, `balanced`, `fast`, `ldpc`, `uncoded`, or `auto` (follows the far end's SNR; duplex links) |
| `--mod M` | `BPSK`, `QPSK`, `16-QAM`, `64-QAM` |
| `--fec F` | code name or id (`none`, `rep3`, `ham74`, `conv12`, `conv23`, `conv34`, `ldpc12`, `ldpc23`, `ldpc34`, `ldpc56`, `rsconv`) |
| `--bias CODE`, `--rms CODES` | DC bias and OFDM swing in DAC codes (defaults 128 and 36) |
| `--force` | transmit even if the USB port advertises less than 1.5 A |
| `--loading MODE` | bit loading: `off`, `auto` (far end's recommendation, duplex), `own` (own measured SNR) or a table file |

## Board and bring-up

| Command | What it does | Example |
|---|---|---|
| `list` | boards on USB, and the libusb library in use | `list` |
| `info` | firmware version, MCU revision, clocks, USB speed, boot checks | `info --serial 2A0031...` |
| `status` | state, sample rate, counters, USB power class, received light; `--watch` keeps refreshing | `status --watch` |
| `rate` | set the sample rate (TX and RX off) | `rate 5` |
| `tx` | DAC test source: `ramp`, `const`, `tone`, `square`, or `stop` | `tx const --param 128`, `tx tone --param 16` |
| `rx-capture` | capture raw ADC samples, print level and tone statistics, save | `rx-capture 65536 --out cap.npy --png cap.png` |
| `power` | live received-light meter for aiming | `power` |
| `dacphase` | DAC latch phase in timer ticks (0 = automatic) | `dacphase 4` |
| `adcedge` | ADC sampling edge | `adcedge rising` |
| `idle` | DAC code played between frames and on underrun | `idle 128` |

## Applications

| Command | What it does | Example |
|---|---|---|
| `chat` | interactive text chat (run on both computers) | `chat --name Nick` |
| `send-file` | send files or photos | `send-file photo.jpg notes.pdf --rounds 5` |
| `receive` | receive files, photos and chat into `~/Downloads/ofdm_vlc` | `receive --duplex` |
| `video-send` | camera, file or test pattern as H.264 | `video-send --camera 0 --kbps 1500` |
| `video-recv` | receive and play video | `video-recv` |
| `audio-send` | microphone as Opus | `audio-send --mic 0` |
| `audio-recv` | receive and play audio | `audio-recv` |
| `tunnel` | forward UDP datagrams through the light | `tunnel --listen 5600` (sender), `tunnel --forward 5601` (receiver) |

## Measurement

| Command | What it does | Example |
|---|---|---|
| `ber` | BER test: PRBS frames, pre/post-FEC BER and FER | `ber --role tx --preset robust`; `ber --role rx --csv run.csv` |
| `fec-lab` | compare codes round-robin on the same channel | `fec-lab --role tx --mods QPSK,16-QAM`; `fec-lab --role rx` |
| `metrics` | print live metrics; `--csv` saves the history | `metrics --keys ber_pre,ber_post,snr_db --csv run.csv` |

## Windows

| Command | What it does | Example |
|---|---|---|
| `gui` | the node window | `gui`, `gui --sim`, `gui --no-tx` |
| `sim-demo` | two simulated nodes facing each other, two windows | `sim-demo`, `sim-demo --script` (plays a short demo) |

Screenshots for documentation: `gui --sim --screenshot shot.png --after 5 --all-tabs` saves one PNG per tab
without opening a window.
