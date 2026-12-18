# How it works

This chapter explains what happens between a keystroke on one computer and the text appearing on the other.
Nothing here is needed to use the system; it helps to read the metrics and to experiment.

## Light as a signal: DCO-OFDM

An LED cannot emit negative light, and the photodiode only measures brightness (intensity modulation with direct
detection, IM/DD). The transmitted signal must therefore be **real and non-negative**. OFDM normally produces a
complex signal; DCO-OFDM (DC-biased optical OFDM) makes it fit:

1. **Hermitian symmetry.** Data symbols go on subcarriers k = 3 to 116 of a 256-point FFT, and their complex
   conjugates on the mirrored subcarriers 256-k. The inverse FFT is then purely real.
2. **DC bias.** The real waveform swings around zero, so a constant is added: DAC code 128, about 28 mA per LED. The
   LEDs then glow steadily at half brightness, and the data rides on that as tiny, fast brightness changes.
3. **Clipping.** The waveform's peaks occasionally exceed the DAC range (0 to 255) and are clipped. The modulation
   depth (*TX level*, default rms 36 codes) trades signal power against clipping distortion.

<figure>
<img src="img/dco_ofdm.png" alt="DCO-OFDM frame">
<figcaption>The start of a frame as DAC codes: detection preamble, training and header, then data symbols, all centred on the DC bias. Between frames the DAC rests at the bias (idle) level.</figcaption>
</figure>

At the receiver the photodiode current is converted to a voltage (transimpedance amplifier, 4.7 kΩ). The DC part
(bias light plus room light) is split off to the aiming meter, and the AC part is amplified about 80 times. A
10-bit ADC then samples it. The receive chain inverts (more light means a lower ADC code); the equaliser absorbs that.

## Subcarriers, rates and the channel

| | at 10 MSPS |
|---|---|
| Subcarrier spacing | 10 MHz / 256 = 39.06 kHz |
| Used subcarriers | k = 3..116, 117 kHz to 4.53 MHz (114 subcarriers) |
| Pilots | k = 7, 20, 33, 46, 59, 72, 85, 98, 111 (9 subcarriers, known BPSK values) |
| Data subcarriers | 105 |
| Symbol | 256 samples + 32-sample cyclic prefix = 288 samples = 28.8 µs |
| Symbols per second | 34 722 |

The bottom three subcarriers are skipped because the receiver is AC coupled (the high-pass sits at 7.5 kHz and room-light
flicker lives there). The top stops at 4.53 MHz, below the 5 MHz Nyquist limit, leaving room for the anti-alias
filter. Everything scales with the sample rate: at 5 MSPS the same subcarriers span 59 kHz to 2.27 MHz.

The **cyclic prefix** absorbs the echo of each symbol in the analog filters, so every subcarrier sees a simple
multiplication by the channel response H(k). The receiver measures H(k) on every frame and divides it out
(*equalisation*).

<figure>
<img src="img/channel.png" alt="Per-subcarrier SNR and channel response">
<figcaption>Per-subcarrier SNR and relative channel response at 1 m (simulated): the analog chain rolls off
gently towards the top of the band, so the upper subcarriers have less SNR.</figcaption>
</figure>

## A frame on the air

| Part | Samples | Purpose |
|---|---|---|
| Detection preamble (STF) | 320 | 5 repeats of a 64-sample pattern: the receiver spots it by autocorrelation |
| Training (LTF) | 576 | 64-sample prefix + 2 identical symbols: fine timing, channel H(k), noise per subcarrier |
| Header (SIGNAL) | 576 | 2 BPSK symbols, rate 1/2 code: modulation, FEC, length, sequence number, flags, CRC-16 |
| Data | 288 each | the payload: scrambled, FEC-encoded, interleaved, QAM-mapped, with pilots |

The receiver works on the sample stream in real time:

1. **Detect** the repeating preamble (Schmidl-Cox autocorrelation; the *sync metric* is its peak, about 1.0 for a
   clean frame).
2. **Time** the frame exactly by correlating with the training symbols.
3. **Estimate** H(k) from the mean of the two training symbols, and the noise on every subcarrier from their
   difference: this gives the **per-subcarrier SNR**.
4. **Decode the header**, robust BPSK, to learn how the rest is modulated and coded.
5. **Track the clock.** The two boards' crystals differ by up to ±20 ppm, so the receiver slowly slips against the
   transmitter. The pilots measure the slip on every symbol, which is the *SFO (ppm)* metric, and the receiver
   corrects it.
6. **Demap** each subcarrier to soft bit decisions weighted by that subcarrier's SNR, then de-interleave, decode the
   FEC, descramble and check the CRC-32. A frame is delivered only if the CRC passes.

## Modulation and bit loading

Each data subcarrier carries 1 (BPSK), 2 (QPSK), 4 (16-QAM) or 6 (64-QAM) bits per symbol. More bits need more SNR:
roughly 3 dB more per extra bit. With **bit loading**, each subcarrier gets as many bits as its own SNR allows. The
strong lower subcarriers carry 64-QAM while the weak upper ones carry QPSK, and the receiver computes the best table
from the measured SNR. The table travels in-band (control messages), so both ends agree on it.

## Error-correcting codes

Noise flips bits. A code adds structured redundancy so the receiver can fix most errors. The header tells the
receiver which code each frame uses, so you can change codes on the fly.

| Id | Code | Rate | How it decodes | Needs (QPSK, FER 1e-2) |
|---|---|---|---|---|
| 0 | none | 1 | | > 12 dB |
| 1 | repetition ×3 | 1/3 | soft majority | 8.0 dB |
| 2 | Hamming(7,4) | 4/7 | soft maximum likelihood over 16 codewords | 9.0 dB |
| 3 | convolutional K=7 (133,171) | 1/2 | soft Viterbi, 64 states | 4.0 dB |
| 4 | convolutional, punctured | 2/3 | soft Viterbi | 5.5 dB |
| 5 | convolutional, punctured | 3/4 | soft Viterbi | 7.0 dB |
| 6 | LDPC n=1944 | 1/2 | normalised min-sum, up to 50 iterations | 2.0 dB |
| 7 | LDPC | 2/3 | min-sum | 4.0 dB |
| 8 | LDPC | 3/4 | min-sum | 4.5 dB |
| 9 | LDPC | 5/6 | min-sum | 6.0 dB |
| 10 | Reed-Solomon (255,223) + convolutional r=1/2 | 0.437 | Viterbi, then Berlekamp-Massey | 2.0 dB |

The *rate* is the fraction of transmitted bits that carry data; a rate 1/2 code halves the throughput. The last
column is the per-subcarrier SNR at which 1 frame in 100 is lost. Lower is better: that difference is the code's
**coding gain**, and in light it turns directly into range (every 6 dB of SNR is a factor of 1.4 in distance).

<figure>
<img src="img/fec/awgn_QPSK.png" alt="FEC waterfall curves">
<figcaption>Bit and frame error rate against SNR for every code, QPSK over white noise (from
<code>tools/fec_explorer.py</code>). Dotted lines: errors before decoding; solid: after. Points on the bottom edge
had no errors in the simulated frames.</figcaption>
</figure>

## The USB side

The firmware is deliberately simple: it streams samples.

- **TX:** the computer sends one byte (a DAC code) per sample over a USB bulk endpoint. The firmware keeps 8 blocks of
  16 KB (13 ms at 10 MSPS) and a timer-triggered DMA writes one byte per sample period straight into the GPIO port
  that drives the DAC. If the computer falls behind, the board plays the *idle code* (the DC bias), so the receiver
  sees silence rather than garbage, and counts an *underrun*.
- **RX:** the ADC's 10 bits go into the MCU's camera interface (DCMI), which DMA streams into 16 blocks of 16 KB. Each
  block's first sample carries a sequence number, so the computer can tell if anything was dropped (*RX drops*). The
  ADC bits are wired to the camera port in a shuffled order to keep the board layout clean; a lookup table undoes it.
- **Control:** vendor requests set the sample rate, start and stop each direction, read the status counters, the
  received light level and the USB power class. `firmware/src/protocol.h` is the complete definition.

USB 2.0 High-Speed carries about 40 MB/s in practice. At 10 MSPS a receiving board needs 20 MB/s (2 bytes per
sample) and a transmitting one 10 MB/s, so 10 MSPS full duplex (30 MB/s) fits comfortably.
