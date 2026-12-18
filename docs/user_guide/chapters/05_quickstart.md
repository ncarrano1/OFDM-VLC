# Quick start: try it without boards

The host software includes a complete simulator: two virtual boards, an LED and photodiode model with the real
filters, noise and clock offsets, and the same firmware behaviour as the real boards. Everything in this guide
works on it, which makes it the best way to learn the system before the hardware arrives.

## Two simulated nodes on one computer

```bash
cd host
python3 -m ofdm_vlc sim-demo
```

Two windows open, **Node A** and **Node B**, facing each other 1 m apart through the simulated light. Both
transmitters and receivers are on: this is a duplex link.

1. **Link tab:** on each window the left constellation shows the ideal points that node transmits, and the right one
   the points it receives. The per-subcarrier SNR plot underneath shows what the channel does to each frequency.
2. **Chat:** type a message in A's *Chat* tab and press Send; it appears in B's.
3. **Photos:** in A's *Files & photos* tab, click *Send photo...* and pick an image. A progress bar runs on both
   sides, and B shows the picture when it is complete; it is also saved in `~/Downloads/ofdm_vlc/`.
4. **Video:** in A's *Audio & video* tab choose the test pattern (or your camera) and *Start sending video*; on B
   click *Start video player*. An ffplay window shows the live picture that crossed the simulated light link.
5. **Distance:** move the simulated distance in the *Board* panel and watch the SNR fall, the constellation spread,
   and, past about 2.5 m, frames start to fail.
6. **Metrics tab:** BER before and after error correction, frame error rate, SNR, EVM, throughput and more,
   as live graphs.

<div class="note" markdown="1">
**Simulation speed.** Both nodes, the channel model and two complete modems share one computer, so the simulator
runs slower than real time: by default at 5 MSPS and a quarter of real speed (`--sim-speed 0.25`). Every number
shown is still computed exactly as it would be for real boards. On the real boards each computer only runs its own node.

The *DSP load* metric compares processing time with signal time, so in the simulator it often reads above 100 %. That is
fine as long as it stays below 100 % divided by the simulation speed (1000 % at 0.1×); the GUI only warns when the
simulated receiver really falls behind. If it does, lower *Sim speed* in the Board panel.
</div>

## Every command has a simulator

Add `--sim` to any command; a second simulated board plays the far end:

```bash
python3 -m ofdm_vlc ber --sim --sim-distance 1.5 --preset robust
python3 -m ofdm_vlc send-file --sim photo.jpg
python3 -m ofdm_vlc fec-lab --sim --sim-distance 2.0
python3 -m ofdm_vlc gui --sim
```

`--sim-fast` runs as fast as the computer allows instead of pacing to real time (good for BER tests), and
`--sim-ambient` sets the room light in µA of photocurrent (default 4 µA).
