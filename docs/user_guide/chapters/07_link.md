# Running a link

## One-way or duplex

- **One-way:** board A transmits, board B receives. Everything works this way: chat messages are sent several
  times, files go round a *carousel* (every piece repeated) and video and audio simply stream. The receiver never
  needs to answer.
- **Duplex:** both boards transmit and receive at once; the boards face each other and each LED cluster lights
  the other board's photodiode. The nodes then also exchange link reports. Lost file pieces are requested again
  (much faster transfers), the transmitter sees the far end's SNR, and automatic bit loading can adapt the
  modulation per subcarrier.

In the GUI, tick *Transmitter on* and/or *Receiver on*. On the command line, `receive --duplex` and `ber --role both`
turn the reverse direction on.

## Choosing modulation and code

Start with a **preset** and change one thing at a time:

| Preset | Modulation + code | Payload rate at 10 MSPS | Needs SNR about | Typical reach |
|---|---|---|---|---|
| max-range | BPSK + convolutional 1/2 | 1.8 Mb/s | 2 dB | ~2.6 m |
| robust | QPSK + convolutional 1/2 | 3.6 Mb/s | 5 dB | ~2.3 m |
| balanced | 16-QAM + convolutional 1/2 | 7.2 Mb/s | 11 dB | ~1.6 m |
| ldpc | 16-QAM + LDPC 1/2 | 7.2 Mb/s | 9 dB | ~1.8 m |
| fast | 64-QAM + convolutional 3/4 | 16 Mb/s | 18 dB | ~1.1 m |
| uncoded | QPSK, no code | 7.3 Mb/s | 12 dB | ~1.4 m |

<figure>
<img src="img/snr_vs_distance.png" alt="SNR vs distance">
<figcaption>Average subcarrier SNR against distance from the full modem and channel model at the default TX level,
next to the design-notes link budget, with the rough SNR each mode needs.</figcaption>
</figure>

Rule of thumb: read the average SNR under the tabs (*SNR / EVM*) and pick the fastest preset whose SNR requirement is at least
3 dB below it. The rates are raw payload capacity; frame overhead and gaps take 5 to 15 %.

<div class="note" markdown="1">
**Real-time decoding.** The receiving computer must decode as fast as samples arrive. On the reference Mac (Intel
Python under Rosetta) the demodulator handles every modulation and code at 10 MSPS: it processes about 16 MSPS with
64-QAM r=3/4 (*fast*), about 24 MSPS with 16-QAM LDPC r=1/2 and at least 14 MSPS in every other mode. LDPC needs
more decoding iterations near its range limit and slows down there (about 10 MSPS for 16-QAM LDPC r=1/2 at its last
working distance). The *DSP load* metric shows the margin: below 100 % is real time.
</div>

### Bit loading

Instead of one modulation for all subcarriers, **bit loading** gives each subcarrier as many bits as its own SNR
allows: 64-QAM where the channel is strong, QPSK or nothing where it is weak. The receiver computes the table
from the measured per-subcarrier SNR with a safety margin. Every new table is announced in-band before frames use
it, so the receiver always knows it. Select *bit-loaded* as the modulation, then a source for the table:

| Mode | Where the table comes from | Use it when |
|---|---|---|
| auto | the far end measures your light and sends its recommendation back | duplex links |
| own | this node's own measured SNR | a reciprocal link (both directions alike) or a loopback test |
| file | a CSV/text file: bits per data subcarrier, or SNR per subcarrier | one-way links: on the receiver press *Save measured SNR...*, carry the file to the transmitter and load it |
| off | no bit loading | |

On the command line: `--loading auto`, `--loading own` or `--loading snr.csv`. The Link tab shows the bits on each
subcarrier and the resulting net rate.

## Sample rate

| Rate | Signal band | USB load (one direction) | Use it for |
|---|---|---|---|
| 5 MSPS | 59 kHz .. 2.27 MHz | 5 MB/s TX, 10 MB/s RX | First links, long range (narrower band, same SNR per subcarrier), slow computers |
| 10 MSPS | 117 kHz .. 4.53 MHz | 10 / 20 MB/s | The design point |
| 20 MSPS | 234 kHz .. 9.06 MHz | 20 / 40 MB/s | Experiments only: the analog chain rolls off above ~6 MHz and the USB link is near its limit |

Both boards must use the same rate (`rate 10` on each, or the GUI's *Board* group).

## Transmit level

The DAC bias (default code 128 = 27.7 mA per LED) and the OFDM swing (*RMS*, default 36 codes) set how hard the
LEDs are driven. A larger swing gives more signal, so more SNR and range, but more of the waveform's peaks are
clipped at code 0 or 255, and clipping adds distortion. Watch two numbers:

- **TX clipping %** on the transmitter: keep it below about 0.5 %.
- **SNR and EVM** on the receiver: increase *RMS* in steps of 4 while the SNR still improves.

Around rms 40 to 44 codes is usually the sweet spot. Below ~0.8 m the receiver itself can clip (RX clipping %):
lower the level or move apart.
