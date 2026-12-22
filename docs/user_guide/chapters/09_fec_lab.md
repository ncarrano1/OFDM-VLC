# Measuring the link: BER test and FEC lab

## Bit error rate test

The transmitter sends **test frames** whose payload is a pseudo-random sequence that the receiver can regenerate from
the frame's sequence number. The receiver therefore knows every bit that was sent and counts:

- **BER before FEC (pre-FEC):** the fraction of coded bits the demodulator got wrong, i.e. what the channel did.
- **BER after FEC (post-FEC):** the fraction of payload bits still wrong after decoding, i.e. what the user gets.
- **FER:** the fraction of frames lost (failed CRC, or never detected).

**GUI:** tick *BER test frames* on the transmitter; the receiver's tiles under the tabs and its *Metrics* tab show the numbers.

**Command line:**

```bash
python3 -m ofdm_vlc ber --role rx                        # receiving computer: live table
python3 -m ofdm_vlc ber --role tx --preset robust        # transmitting computer
python3 -m ofdm_vlc ber --role rx --csv run1.csv         # also save the history
```

Reading it: a healthy link has a pre-FEC BER of 1e-4 to 1e-2 and a post-FEC BER of 0. A pre-FEC BER near 0.1 means
the code is working at its limit; a post-FEC BER above 0 means it has been overrun, so slow down.

## FEC lab: compare codes live

The FEC lab sends BER-test frames that cycle through a set of codes, round-robin, frame by frame. Every code sees
the **same channel at the same moment**, which makes the comparison fair even while you move the boards.

**GUI:** *FEC lab* tab. Tick the codes and modulations to compare, then *Start FEC lab* on the transmitter. The
receiver's FEC lab tab fills a live table and chart per code: pre-FEC BER, post-FEC BER, FER, frames, bits corrected
and net throughput. The *Receive: decoder* group switches soft and hard decisions and sets the LDPC iteration
limit, to see what each costs.

**Command line:**

```bash
python3 -m ofdm_vlc fec-lab --role rx                  # receiving computer
python3 -m ofdm_vlc fec-lab --role tx --mods QPSK      # transmitter: every code on QPSK
python3 -m ofdm_vlc fec-lab --sim --sim-distance 2.2   # on the simulator
```

Example: the simulator at 2.2 m, QPSK, average SNR 5.9 dB. Every code saw the same frames' channel; the raw
(pre-FEC) bit error rate was 3.3 % for all of them:

| Code | Rate | Frames lost (FER) | BER after FEC | Net rate* |
|---|---|---|---|---|
| none | 1 | 100 % | 3.2e-2 | 0 |
| repetition ×3 | 1/3 | 100 % | 1.4e-3 | 0 |
| Hamming(7,4) | 4/7 | 100 % | 2.8e-3 | 0 |
| convolutional | 1/2 | 0.7 % | 1.5e-3 | 1.67 Mb/s |
| convolutional | 2/3 | 21 % | 3.3e-3 | 1.75 Mb/s |
| convolutional | 3/4 | 81 % | 2.7e-3 | 0.48 Mb/s |
| LDPC | 1/2 | 0.8 % | 6.1e-4 | 1.64 Mb/s |
| LDPC | 2/3 | 0.8 % | 4.7e-5 | 2.13 Mb/s |
| LDPC | 3/4 | 1.6 % | 7.4e-5 | 2.37 Mb/s |
| LDPC | 5/6 | 57 % | 8.6e-3 | 1.13 Mb/s |
| RS(255,223) + convolutional | 0.44 | 0 % | 0 | 1.48 Mb/s |

<span class="small">*Payload rate if the whole airtime used that code, at the simulator's 5 MSPS. The BER after FEC
counts lost frames, so it is not zero even for codes that lose few frames.</span>

At this distance LDPC 3/4 carries the most data, and RS + convolutional is the only code with zero loss.

<figure>
<img src="img/gui_feclab.png" alt="FEC lab tab">
<figcaption>The FEC lab on the receiving node at 2.2 m (simulated): every code measured on the same channel, live.</figcaption>
</figure>

Things to try:

1. **Coding gain.** Start at 2.2 m as in the table, then move closer. The weaker codes recover one after another:
   convolutional 3/4 and LDPC 5/6 first, then Hamming and repetition. Uncoded frames only get through below about
   1.4 m. The distance where each code stops losing frames is its range.
2. **Rate versus robustness.** Convolutional 1/2, 2/3 and 3/4 share one decoder; the punctured versions send fewer
   redundant bits, gaining throughput and losing about 1.5 dB each.
3. **Soft versus hard decisions.** Turn off soft decisions: the Viterbi and LDPC decoders lose about 2 dB because they
   no longer know how confident each bit is.
4. **Simple codes.** Repetition ×3 and Hamming(7,4) correct isolated errors but give far less gain per redundant bit
   than convolutional or LDPC codes.
5. **Bursts.** Reed-Solomon over the convolutional code (as in deep-space and DVB links) mops up the error bursts
   the Viterbi decoder leaves behind.

## Offline waterfall curves

For clean curves over a wide SNR range, simulate rather than measure. The *FEC lab* tab's *Offline BER-vs-SNR
waterfall* button, or the tool directly:

```bash
python3 tools/fec_explorer.py awgn --mod QPSK --schemes all --snr=-2:13:1 --out fec_out
python3 tools/fec_explorer.py optical --mod QPSK --schemes none,conv12,ldpc12,rsconv --distance 1.0:3.2:0.2 --out fec_out
```

`awgn` runs each code over white noise, with SNR as the receiver reports it. `optical` runs the complete system:
modulator, LED and channel model, receiver. Both write a PNG and a CSV.

<figure>
<img src="img/fec/optical_QPSK.png" alt="FER vs distance for several codes">
<figcaption>Bit and frame error rate against distance through the full simulated optical link, QPSK at 10 MSPS,
default TX level.</figcaption>
</figure>
