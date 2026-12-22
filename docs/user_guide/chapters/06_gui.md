# The node window (GUI)

```bash
cd host
python3 -m ofdm_vlc gui                       # the first board found
python3 -m ofdm_vlc gui --serial 2A0031...    # a particular board (see `list`)
python3 -m ofdm_vlc gui --sim                 # simulated board and far end
```

One window controls one board. With two boards on one computer, open two windows, one per serial number.

<figure>
<img src="img/gui_link.png" alt="The node window, Link tab">
<figcaption>The node window: control panel on the left, tabs on the right, live link numbers underneath. The Link tab
shows the received constellation next to the SNR of every subcarrier.</figcaption>
</figure>

## Left panel

**Board.** Serial number, USB speed, the sample rate (enter MSPS and *Set*; transmitter and receiver restart
automatically), the USB-C power class, and the **received-light bar**. That bar is the photodiode's DC current: the
aiming meter. In simulation this group also holds the simulated distance and room light.

**Transmit.**

- *Transmitter on* starts sending, frames when there is data and the idle bias level otherwise.
- *Preset*, or *Modulation* and *FEC* individually, pick how frames are sent. The *auto* preset follows the far end's
  SNR (see *Running a link*); the line under it shows what it is doing and the SNR of the next step.
- *Bit loading* (off, auto, own, file) and the active table, when the modulation is *bit-loaded* (see *Running a link*).
- *Bias* and *RMS* (the TX level, in DAC codes) set the modulation depth; press *Apply TX settings* after changing them.
- *BER test frames* fills idle time with test frames, so the far end can measure the bit error rate continuously.
- *Allow TX below 1.5 A USB power* overrides the power check.

**Receive.** *Receiver on* starts the ADC and the demodulator. *Reset statistics* zeroes the counters and graphs.
*Save measured SNR...* writes the measured per-subcarrier SNR to a CSV file, which a one-way transmitter can load as
a bit-loading table.

On a small screen the panel scrolls; the window always opens inside the area between the menu bar and the Dock.

## Link numbers

The strip under the tabs is always visible, whichever tab is open. Six tiles show the numbers that matter most:
SNR and EVM, BER before and after error correction, frame errors, PHY rate (raw / after the code) and DSP load with
latency. The DSP tile turns red when the computer cannot keep up. The two lines below hold the rest: frame counts, RX
level and clipping, clock offset, payload rates, USB underruns and drops, what the far end sends and how well it hears
this node.

## Tabs

| Tab | What it is for |
|---|---|
| **Link** | RX constellation (equalised points received, white crosses on the ideal points) with a line about the frames this node sends (modulation, clipping, PAPR); SNR per subcarrier, with the bits per subcarrier on top when bit loading is active |
| **Metrics** | Four charts over a selectable window, up to 3 minutes (*Time series*): error rates, SNR and EVM, data rates, DSP load and latency; a table of all current values (*All values*); *Export CSV...* saves the whole history |
| **Chat** | Text messages; set your name and how many copies of each message are sent on one-way links |
| **Files & photos** | Send files or photos, watch the transfer, preview received images, open the received folder |
| **Audio & video** | Start and stop the camera, microphone or video-file streams and the players; UDP ports used |
| **FEC lab** | Compare error-correcting codes live on the same channel, and run the offline waterfall simulation |
| **Bring-up** | DAC test sources (ramp, constant, tone, square), DAC phase, ADC edge, idle code, raw ADC capture with spectrum |
| **Log** | Events: frames, errors, files received, control messages |

## Reading the constellation

The Link tab draws the received points. This figure adds the points that were sent, for comparison:

<figure>
<img src="img/constellations.png" alt="TX and RX constellations">
<figcaption>Ideal points sent (top) and points received through the simulated optical link (bottom) for QPSK and
16-QAM at 1 m and 64-QAM at 0.8 m. The crosses on the received plots mark the ideal points.</figcaption>
</figure>

- **Sent (top):** the points the modulator put on the subcarriers: a perfect grid, the "truth". The white crosses in
  the Link tab mark them. With bit loading several grids overlap; the points are coloured by modulation.
- **Received (bottom, and the Link tab):** the same points after the light link, the receiver's equalisation and clock correction. Each
  ideal point becomes a cloud; its spread is the noise, measured as **EVM** (error vector magnitude). Compact,
  separated clouds mean a healthy link. If neighbouring clouds touch, bit errors appear before error correction.
- A cloud that is **rotated or smeared in a ring** means imperfect timing tracking (watch the SFO). Clouds
  **squashed at the edges** mean clipping (lower the TX level or move apart).
