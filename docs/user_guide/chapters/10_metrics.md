# Live metrics reference

Everything below is measured four times a second and shown in the GUI's *Metrics* tab as graphs over a selectable
window (up to 3 minutes of history). *All values*
lists the current numbers, and *Export CSV...* or `python3 -m ofdm_vlc metrics --csv run.csv` saves the full
history. Rates and error ratios are computed over each sampling interval (a few per second), so graphs show what is
happening now, not averages since the start.

<figure>
<img src="img/gui_metrics.png" alt="Metrics tab">
<figcaption>The Metrics tab: twelve live time series covering errors, SNR, rates, frames, levels, light, sync, DSP load, latency,
USB events, media and apps.</figcaption>
</figure>

## Errors

| Metric | Meaning | Healthy |
|---|---|---|
| BER before FEC | coded bits wrong out of the demodulator (exact in BER-test frames, estimated by re-encoding otherwise) | 1e-5 .. 1e-2 |
| BER after FEC | payload bits wrong after decoding (BER-test frames) | 0 |
| Frame error rate | frames lost: failed CRC or not detected | < 1e-3 |
| Bits corrected by FEC | per second; how hard the code is working | any |

## Signal

| Metric | Meaning | Notes |
|---|---|---|
| SNR (average) | mean per-subcarrier signal-to-noise ratio, from the training symbols | about 19 dB at 1 m, 10 dB at 1.7 m (simulated, default level) |
| SNR per subcarrier | the same for each of the 114 subcarriers (*Per subcarrier* view) | dips show interference or roll-off |
| EVM | error vector magnitude of the received data points: how spread the constellation clouds are | ≈ −SNR in dB |
| Header SNR | SNR seen by the frame header | |
| Channel response | gain and phase of the channel per subcarrier | smooth; steps mean a problem |
| Noise per subcarrier | noise power per subcarrier | flat; peaks are interference |

## Receiver level and light

| Metric | Meaning | Notes |
|---|---|---|
| RX level | frame RMS relative to ADC full scale (dBFS) | −30 .. −10 dBFS |
| ADC clipping | % of samples at code 0 or 1023 | 0; above 0 means too close or TX level too high |
| RX DC offset | mean ADC code minus 512 | near 0 (AC coupled) |
| RX peak/RMS | crest factor of received frames | ~10..13 dB for OFDM |
| Received light | photodiode DC current from the board's aiming meter (µA) | rises when aimed; includes room light |

## Synchronisation

| Metric | Meaning | Notes |
|---|---|---|
| Clock offset (SFO) | sampling-clock difference between the two boards (ppm) | within ±40 ppm, steady |
| Timing offset | fine timing correction of each frame (samples) | small, stable |
| Sync metric | preamble detection peak (0..1) | ~0.9..1.0 for clean frames |

## Throughput

| Metric | Meaning |
|---|---|
| PHY raw rate | channel bits per second of the current TX mode |
| PHY net rate | after the FEC rate: the most payload the mode can carry |
| TX goodput / RX goodput | payload actually sent / received per second (correct frames only) |
| Frames ok / CRC failures / header failures | per second |

## Computer and USB

| Metric | Meaning | Healthy |
|---|---|---|
| DSP load | demodulator processing time / signal time | < 100 % (real time) |
| Decode time per frame | wall time to demodulate and decode one frame | ms |
| TX / RX host queue | samples waiting on the computer (ms) | steady, tens of ms |
| One-way latency estimate | queues + board rings + frame duration + decoding (ms) | ~30..80 ms |
| TX underruns | board played idle because the computer fell behind | 0 |
| RX blocks dropped | board discarded samples because the computer did not read in time | 0 |
| DCMI overruns, DMA errors | board-internal sample path errors | 0 |
| RX gaps | discontinuities seen by the driver | 0 |

## Applications

The chat, file, tunnel, audio and video apps add their own counters: messages sent and received, file progress and
missing pieces, datagrams forwarded in each direction and their loss.
