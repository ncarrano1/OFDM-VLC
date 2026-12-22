# ofdm_vlc host software: design and interfaces

This file is the contract between the modules of `host/ofdm_vlc/`. Change an interface here first, then the code.

## What the host software does

Each computer runs one **node** attached to one board over USB (or to a simulated board). A node can transmit,
receive, or both at once: each board has a full TX chain (MS9708 DAC -> 4 red LEDs) and a full RX chain
(BPW34S -> TIA -> MS9280 ADC). Two boards facing each other give a one-way link (A -> B) or, with both
directions on, a duplex link. Everything must also work one-way: no feature may *require* a reverse path.

Applications (text chat, file/photo transfer, live audio, live video, BER test, FEC lab) sit on a datagram link
layer, which sits on a DCO-OFDM PHY, which sits on the USB device layer.

```
 apps: chat | files/photos | UDP tunnel (ffmpeg audio/video) | BER test | FEC lab
 link: Node (TX scheduler + RX dispatcher, MAC records, control port, stats)
 phy:  Modulator / Demodulator (DCO-OFDM, pilots, bit loading, selectable FEC)
 dev:  Board (USB, libusb via ctypes)  or  SimBoard (SimMedium + optical channel model)
```

## Environment (hard constraints)

- Python: **Anaconda Python 3.9.7, x86_64 (runs under Rosetta on this M1 Pro)**: `/opt/anaconda3/bin/python3`.
  Available: numpy 1.20.3, scipy 1.7.3, numba 0.54.1, matplotlib 3.4.3, PyQt5 5.15.2, Pillow 8.4, pytest 6.2.4.
  Code must run on Python 3.9 (no `match`, no `X | Y` types at runtime; use `from __future__ import annotations`).
- **No new packages.** No pyusb: USB goes through `ofdm_vlc/libusb.py` (ctypes). Homebrew's libusb is arm64 and cannot
  load into the x86_64 Python; the universal dylib shipped inside STM32CubeProgrammer loads. libusb.py searches
  `$OFDM_VLC_LIBUSB`, `ctypes.util.find_library`, Homebrew, MacPorts, then the STM32CubeProgrammer copy.
- Media: `ffmpeg` / `ffplay` 9.1 at `/opt/homebrew/bin` with libx264, h264_videotoolbox, libopus, aac and the
  avfoundation input device (camera/mic on macOS).
- Run from `host/`: `python3 -m ofdm_vlc ...`; tests: `cd host && python3 -m pytest -q`.
- Heavy loops in numba (`@njit(cache=True, nogil=True)`), everything else vectorised numpy. No per-sample Python loops.

## Module ownership

| Module | Owner |
|---|---|
| `protocol.py`, `libusb.py`, `device.py`, `tests/test_protocol.py`, `tests/test_device.py` | main session |
| `phy/*`, `sim/channel.py`, `tools/fec_explorer.py`, `tools/bench_phy.py`, `tests/test_fec.py`, `tests/test_phy.py`, `tests/test_channel.py` | PHY worker |
| `sim/medium.py`, `link/*`, `apps/*`, `gui/*`, `__main__.py`, `cli.py`, `tests/test_sim_board.py`, `tests/test_link.py`, `tests/test_apps.py` | app worker |

Do not edit another owner's files; put a note in your report if one needs a change.

## Device layer (`device.py`; `sim/medium.py` implements the same API)

Wire protocol: `firmware/src/protocol.h`, mirrored by `protocol.py` (constants, `DeviceInfo`, `DeviceStatus`,
`ADC_FROM_DCMI` / `DCMI_FROM_ADC` LUTs, `encode_rx_block`, `decode_rx_blocks`, `led_current_ma`).

```python
class Board:                                   # also: SimBoard
    serial: str
    info: protocol.DeviceInfo
    sample_rate: float                         # Hz, current
    def status(self) -> protocol.DeviceStatus
    def set_rate(self, hz: float) -> float     # returns the actual rate; TX and RX must be stopped
    def tx_start(self, source=protocol.TX_SRC_USB, param=0, force=False) -> None
    def tx_stop(self) -> None
    def rx_start(self, rising_edge=False) -> None
    def rx_stop(self) -> None
    def set_tx_idle(self, code: int) -> None   # DAC code played between bursts / on underrun
    def set_dac_phase(self, ticks: int) -> None
    def clear_counters(self) -> None
    def write(self, codes: np.ndarray) -> None # uint8 DAC codes; blocks while > max_tx_queue_s seconds are queued
    def tx_queued_s(self) -> float             # seconds of samples queued on the host side
    def rx_queued_s(self) -> float             # seconds of received samples not yet read()
    def read(self, timeout: float = 1.0) -> Optional[RxChunk]
    def close(self) -> None                    # also a context manager

@dataclass
class RxChunk:
    samples: np.ndarray    # int16 MS9280 codes 0..1023 (bit order fixed, tags stripped), multiple of 8192 long
    gap_before: bool       # samples were lost right before this chunk
    first_index: int       # absolute index of samples[0] in this RX session's sample clock (gaps included)
    t_host: float          # time.monotonic() at reception
```

Sample formats and physics (rev A values, `docs/design_notes.md`):
- TX: one uint8 per sample. Per-LED current = 2.0 mA + 51.2 mA * code/255 (`protocol.led_current_ma`).
  Default DCO bias: code 128 (27.7 mA per LED); the idle code must equal the bias so gaps cause no transients.
  Never exceed 60 mA per LED: codes are 0..255 so the hardware guarantees it (FS = 53.2 mA).
- RX: int16 code 0..1023, mid-scale 512 = 1.65 V, 1 LSB = 0.98 mV. **Inverting**: more light -> lower code.
  Photocurrent to ADC: 374 kOhm in band; AC coupled (-3 dB 7.5 kHz); low-pass -3 dB ~6.3 MHz; anti-alias 9.5 MHz.
- Sample rate: 240 MHz / N, N = 12..48 (20 .. 5 MSPS), default N = 24 = 10 MSPS. TX and RX use the same rate.
  The two boards have independent 24 MHz crystals (+-10 ppm each): the RX must track up to +-40 ppm.
- USB budget: RX 2 bytes/sample + TX 1 byte/sample. 10 MSPS duplex = 30 MB/s: fine. 20 MSPS RX = 40 MB/s: marginal.

## PHY (`phy/`)

DCO-OFDM, real-valued (Hermitian IFFT), defaults below; all in `PhyConfig` so they can be changed in one place.

```python
@dataclass
class PhyConfig:
    n_fft: int = 256
    n_cp: int = 32
    k_first: int = 3          # lowest used subcarrier (3 * fs/256 = 117 kHz at 10 MSPS; AC coupling below)
    k_last: int = 116         # highest used subcarrier (4.53 MHz at 10 MSPS)
    n_pilots: int = 9         # PHY worker chooses positions; pilots track the sampling-clock offset
    bias_code: int = 128      # DCO bias (DAC code)
    rms_codes: float = 36.0   # RMS of the OFDM waveform in DAC codes (clipped at 0 and 255)
    max_payload: int = 8192   # bytes per frame
```

Frame: preamble for detection and timing (Schmidl-Cox style), two long training symbols (channel and per-subcarrier
SNR estimate), a robust SIGNAL header, then data symbols with pilots. Header fields (PHY worker picks the layout and
header coding; it must be decodable at SNR where BPSK r=1/2 works):
`modulation` (BPSK, QPSK, 16-QAM, 64-QAM, or bit-loaded table), `fec` (scheme id), `loading_table` id,
`length` (bytes), `seq` (12+ bits), `flags` (`FLAG_BERTEST` 0x1 = payload is `prbs_payload(seq, length)`;
`FLAG_LINK_SRC` 0x8 is reserved for the link layer's node source bit), header CRC.
Payload CRC-32. Scrambler on the payload bits.

**Modulation x FEC are independent choices** (user requirement: explore error-correcting codes).

```python
MODULATIONS = {0: "BPSK", 1: "QPSK", 2: "16-QAM", 3: "64-QAM", 7: "bit-loaded"}   # bits/subcarrier 1, 2, 4, 6, table
class FecScheme: id, name, rate, description; encode(bits)->bits; decode(llr, n_info)->bits  # phy/fec/
FEC_SCHEMES: Dict[int, FecScheme]   # must have: 0 none, repetition-3, Hamming(7,4) (soft ML),
                                    # convolutional K=7 (133,171) r=1/2, 2/3, 3/4 (punctured, soft Viterbi),
                                    # LDPC (>= rates 1/2 and 3/4, min-sum), nice to have: RS(255,223) + conv r=1/2
PRESETS = {"robust": (QPSK, conv 1/2), "balanced": (16-QAM, conv 1/2), "fast": (64-QAM, conv 3/4), ...}

class Modulator:
    def __init__(self, cfg: PhyConfig = PhyConfig())
    def frame(self, payload: bytes, modulation: int, fec: int, seq: int, flags: int = 0) -> np.ndarray  # uint8 codes
    def frame_samples(self, n_bytes: int, modulation: int, fec: int) -> int
    def max_payload(self, modulation: int, fec: int) -> int
    def idle(self, n: int) -> np.ndarray                       # n samples at bias_code
    def set_level(self, bias_code: int, rms_codes: float) -> None
    def set_loading(self, table_id: int, bits: np.ndarray) -> None   # bits per data subcarrier (0,1,2,4,6)
    last_tx: TxSnapshot                                         # for the TX display (ideal constellation)

@dataclass
class TxSnapshot:            # updated by every frame() call
    modulation: int; fec: int; seq: int; n_symbols: int
    points: np.ndarray       # complex64, ideal (perfect) constellation points actually sent, <= 4000, unit avg power
    bits_per_point: np.ndarray  # uint8 per point (bit-loading shows several constellations)
    clip_fraction: float     # fraction of samples clipped at 0 or 255
    papr_db: float
    spectrum_db: np.ndarray  # per used subcarrier TX power (for the TX spectrum plot)

class Demodulator:
    def __init__(self, cfg: PhyConfig = PhyConfig(), soft_decisions: bool = True, ldpc_iterations: int = 20)
    def feed(self, codes: np.ndarray, gap_before: bool = False) -> List[RxFrame]   # int16 ADC codes, any length
    def reset(self) -> None
    def set_loading(self, table_id: int, bits: np.ndarray) -> None
    stats: Dict[str, int]    # detected, header_fail, crc_fail, ok

@dataclass
class RxFrame:
    ok: bool                 # header and payload CRC passed
    header_ok: bool
    payload: Optional[bytes] # None unless ok
    modulation: int; fec: int; loading_table: int; seq: int; flags: int; length: int; n_symbols: int
    subcarriers: np.ndarray  # used subcarrier indices
    snr_db: np.ndarray       # per used subcarrier
    snr_avg_db: float
    evm_db: float
    points: np.ndarray       # complex64 equalized received data points, <= 4000, same scaling as TxSnapshot.points
    bits_per_point: np.ndarray
    ber_pre: Optional[float]      # pre-FEC BER: exact in BER-test frames, from re-encoding when ok, else None
    ber_post: Optional[float]     # post-FEC BER: BER-test frames only
    bits_pre: int; errors_pre: int; bits_post: int; errors_post: int
    rx_level_dbfs: float     # frame RMS relative to ADC full scale
    clip_fraction: float     # samples at code 0 or 1023
    sfo_ppm: float           # estimated sampling-clock offset, TX relative to RX
    start_index: int         # absolute sample index of the frame start

def prbs_payload(seq: int, length: int) -> bytes
def compute_loading(snr_db: np.ndarray, target_ber: float = 1e-5, margin_db: float = 3.0) -> np.ndarray
```

**Live metrics (user requirement: as many as possible).** Additive, optional fields with defaults; consumers use
`getattr(frame, name, default)`:
- `RxFrame`: `channel_db`, `channel_phase` (per used subcarrier), `noise_db`, `evm_per_sc_db`, `timing_offset`
  (samples), `sync_metric` (Schmidl-Cox peak), `rx_dc_offset` (codes), `peak_to_rms_db`, `fec_corrected_bits`,
  `fec_iterations`, `decode_time_s`, `header_snr_db`.
- `Demodulator.stats`: `preambles`, `header_fail`, `crc_fail`, `ok`, `samples`, `processing_time_s`
  (real-time load = processing_time_s / (samples / fs)).
- `TxSnapshot`: `bits_per_symbol`, `code_rate`, `phy_rate_bps`, `net_rate_bps`, `rms_codes`, `bias_code`.
- GUI "Metrics" tab: 60 s time series and counters for all of the above plus goodput, FER, USB underruns/drops,
  DCMI overruns, host queues, received light, per-app stats and latency; CSV export (`metrics --csv`).

Performance targets (this Mac, x86_64 under Rosetta): `Demodulator.feed` >= 10 MSPS sustained with the default
convolutional code at up to 64-QAM; `Modulator.frame` >= 20 MSPS. LDPC/RS may be slower (FEC-lab use);
measure and report in `tools/bench_phy.py`.
Measured 2026-12-18 (`bench_phy.py`, 8 KB frames, clean signal): `Demodulator.feed` >= 14 MSPS for every
modulation x FEC (preset `fast` 16, `ldpc` 24, slowest 64-QAM LDPC 3/4 14), `Modulator.frame` >= 29 MSPS. LDPC
slows down near its SNR limit (more iterations): 16-QAM LDPC 1/2 ~10 MSPS at 1.8 m in the channel model. The
per-sample and per-bit loops are numba kernels (`phy/rxkernels.py`, `phy/fec/`); `bench_phy.py --preset fast`.

## Channel model (`sim/channel.py`)

Streaming, stateful, float32, at the sample rate `fs`; physics from `docs/design_notes.md`:

```python
class TxFrontEnd:      # DAC codes -> per-LED current [A]: ZOH, 7 MHz 3rd-order Butterworth recon, LED driver 6.6 MHz
    def __init__(self, fs: float, fidelity: str = "fast")   # "high": oversampled, models DAC images
    def process(self, codes: np.ndarray) -> np.ndarray
class OpticalPath:     # per-LED current -> photocurrent [A]; 156 nA DC at 1.7 m for 29.3 mA/LED (4 LEDs), 1/d^2
    def __init__(self, distance_m: float = 1.0, led_bw_hz: float = 15e6, misalign_db: float = 0.0)
    def process(self, i_led: np.ndarray) -> np.ndarray
class Resampler:       # sampling-clock offset between two crystals
    def __init__(self, ppm: float)
    def process(self, x: np.ndarray) -> np.ndarray
class RxFrontEnd:      # photocurrent [A] -> ADC codes: 374 kOhm, 7.5 kHz HPF, 6.3 MHz LPF, 9.5 MHz AA, noise
    def __init__(self, fs: float, ambient_ua: float = 4.0, seed: Optional[int] = None, fidelity: str = "fast")
    def process(self, i_ph: np.ndarray) -> np.ndarray   # int16 codes, inverting, clipped 0..1023, 10-bit
    pd_dc_mv: float    # TIA DC output for the PD_DC readout: 1980 mV - (I_dc + I_ambient) * 4.7 kOhm
```
Noise: 8.25 nA rms input-referred circuit noise (40 kHz - 4.5 MHz) + ambient shot noise + 1.26 mV rms ADC noise.
Check: OFDM rms photocurrent = DC/3 at 1.7 m must give ~15 dB SNR (design-notes table).

## Simulated boards (`sim/medium.py`)

```python
class SimMedium:
    def __init__(self, fs: float = 10e6, realtime: bool = True, speed: float = 1.0, fidelity: str = "fast")
    def add_board(self, name: str, ppm: float = 0.0, ambient_ua: float = 4.0) -> SimBoard
    def set_distance(self, a: SimBoard, b: SimBoard, distance_m: float) -> None   # symmetric; default 1.0 m
    def close(self) -> None
class SimBoard:   # implements the Board API; emulates the firmware (rate dividers, test sources, idle code,
                  # 8192-sample RX blocks encoded with protocol.encode_rx_block and decoded with decode_rx_blocks,
                  # status counters, power class 1.5 A, PD_DC from the channel)
```
Light from every transmitting board reaches every other board's photodiode through its own path; a board also sees
a little of its own light (self-coupling -40 dB). `realtime=False` runs as fast as the CPU allows (tests).

## Link layer (`link/`)

PHY payload = one or more MAC records: `port:u8 | flags:u8 | length:u16 LE | data`.
Ports: 0 control, 1 chat, 2 files, 3 UDP tunnel, 4 test. Control messages: BEACON (node name, TX settings,
announced bit-loading tables), LOADING (table id + bits), LINK_REPORT (RX statistics, duplex only), NACK (missing
file chunks, duplex only).

```python
class Node:
    def __init__(self, board, name: str = "node", phy_cfg: PhyConfig = None)
    def start(self, tx: bool = True, rx: bool = True) -> None
    def stop(self) -> None
    def send(self, port: int, data: bytes, priority: int = 1) -> None   # 0 highest
    def subscribe(self, port: int, callback: Callable[[bytes, RxFrame], None]) -> None
    def set_tx_mode(self, modulation: int, fec: int) -> None
    def set_tx_level(self, bias_code: int, rms_codes: float) -> None
    def set_ber_test(self, enabled: bool, schemes: List[Tuple[int, int]] = None) -> None  # round-robin (mod, fec)
    def snapshot(self) -> NodeSnapshot      # thread-safe copy for the GUI: last TxSnapshot, last RxFrames,
                                            # rolling BER/FER per (modulation, fec), throughput, device status
```
TX thread: keeps the board's host queue at ~30 ms; frames from app queues by priority, idle (bias) samples when
there is nothing to send. RX thread: `board.read()` -> `Demodulator.feed()` -> records -> subscribers.

## Applications (`apps/`)

- **Chat**: messages (id, sender name, time, UTF-8 text), each sent 3 times; the receiver de-duplicates.
- **Files / photos**: carousel. Chunks of 1 KB + periodic metadata (id, name, size, SHA-256, chunk count); the sender
  repeats rounds until all are sent N times or stopped; in duplex mode, NACKs ask for missing chunks only.
  Received files go to `~/Downloads/ofdm_vlc/`; images are shown in the GUI.
- **UDP tunnel**: forwards datagrams from a local UDP port to a UDP port on the far computer (the "H.264 over UDP"
  path). Media helpers start ffmpeg/ffplay: camera -> H.264 (zerolatency, GOP 1 s) -> MPEG-TS -> UDP; mic -> Opus ->
  MPEG-TS -> UDP; any video file (`-re`); and the matching ffplay players. Defaults: video 5600 -> 5601, audio 5602 -> 5603.
- **BER test**: PRBS frames (`FLAG_BERTEST`), pre/post-FEC BER, FER.
- **FEC lab**: BER-test frames cycling through a chosen set of (modulation, FEC) pairs; the RX shows a live
  per-code table and chart (pre-FEC BER, post-FEC BER, FER, net throughput); `tools/fec_explorer.py` plots BER/FER vs
  SNR waterfalls for every scheme over AWGN and over the optical channel model (offline).

## GUI (`gui/`, PyQt5 + matplotlib)

One window per node: device panel (board, USB speed, sample rate, power class, received-light bar for aiming);
RX constellation (received, equalized points; TX modulation/clipping/PAPR as a text line) and per-subcarrier SNR side by side;
BER/FER/EVM/throughput tiles under the tabs; four metric charts; tabs for Chat, Files/Photos, Audio/Video, FEC lab,
Bring-up (test sources, capture + spectrum, DAC phase, ADC edge). `python3 -m ofdm_vlc gui [--serial S | --sim]`;
`python3 -m ofdm_vlc sim-demo` opens two windows (A and B) joined by the simulated light channel.

## CLI (`__main__.py` / `cli.py`)

`list`, `info`, `status`, `rate`, `tx {ramp,const,tone,square,stop}`, `rx-capture`, `power` (aiming monitor),
`dacphase`, `adcedge`, `idle`, `chat`, `send-file`, `receive`, `tunnel`, `video-send`, `video-recv`, `audio-send`,
`audio-recv`, `ber`, `fec-lab`, `gui`, `sim-demo`. Every command takes `--sim` to run on simulated boards.
