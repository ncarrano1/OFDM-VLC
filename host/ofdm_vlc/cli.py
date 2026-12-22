"""Command line for the ofdm_vlc host software:  python3 -m ofdm_vlc <command> [options]

Every command works on a real board over USB (first board found, or --serial) or, with --sim, on simulated
boards: then a second simulated board stands in for the far end (it receives what you send, echoes chat, and
transmits BER-test frames where a command needs something to receive).
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import List, Optional

import numpy as np

from . import protocol as P

EPILOG = """examples:
  python3 -m ofdm_vlc list                       boards on USB
  python3 -m ofdm_vlc info                       firmware, clocks, USB speed of the first board
  python3 -m ofdm_vlc tx const --param 128       DAC at code 128 (expect ~27.7 mA per LED, 277 mV at TP5)
  python3 -m ofdm_vlc power                      received-light monitor for aiming the boards
  python3 -m ofdm_vlc rx-capture 65536 --out cap.npy
  python3 -m ofdm_vlc chat --name Nick           two computers: run chat on both
  python3 -m ofdm_vlc send-file photo.jpg        on the TX computer; 'receive' on the RX computer
  python3 -m ofdm_vlc video-send --camera 0      on the TX computer; 'video-recv' on the RX computer
  python3 -m ofdm_vlc fec-lab --role tx          on the TX computer; 'fec-lab --role rx' on the RX computer
  python3 -m ofdm_vlc metrics --csv run.csv      live BER/SNR/EVM/rates/latency, history saved as CSV
  python3 -m ofdm_vlc gui                        the graphical node window
  python3 -m ofdm_vlc sim-demo                   two simulated nodes, no hardware needed
add --sim to any command to try it without boards."""


# ---------------------------------------------------------------- helpers
class Ctx:
    """Boards, nodes and the simulated medium for one CLI command."""

    def __init__(self, args):
        self.args = args
        self.medium = None
        self.board = None
        self.peer_board = None
        self.node = None
        self.peer = None
        self.extras: List[object] = []

    def open_board(self):
        a = self.args
        if a.sim:
            from .sim.medium import SimMedium
            self.medium = SimMedium(fs=a.rate * 1e6 if a.rate else 5e6, realtime=not a.sim_fast,
                                    speed=a.sim_speed, channel=a.sim_channel, seed=a.sim_seed)
            self.board = self.medium.add_board("LOCAL", ppm=5.0, ambient_ua=a.sim_ambient)
            self.peer_board = self.medium.add_board("FAR", ppm=-5.0, ambient_ua=a.sim_ambient)
            self.medium.set_distance(self.board, self.peer_board, a.sim_distance)
            return self.board
        from .device import Board
        self.board = Board(a.serial)
        if a.rate:
            self.board.set_rate(a.rate * 1e6)
        return self.board

    def open_node(self, name: Optional[str] = None, tx: bool = True, rx: bool = True, peer_tx: bool = False,
                  peer_rx: bool = False, peer_ber: bool = False):
        from .link.node import Node
        board = self.board or self.open_board()
        self.node = Node(board, name or self.args.name or "local")
        apply_tx_args(self.node, self.args)
        self.node.force_power = bool(getattr(self.args, "force", False))
        self.node.start(tx=tx, rx=rx)
        if self.args.sim:
            self.peer = Node(self.peer_board, "far-end")
            self.peer.start(tx=peer_tx or peer_ber, rx=peer_rx)
            if peer_ber:
                presets = getattr(self.peer.phy, "PRESETS", {}) or {}
                self.peer.set_ber_test(True, [tuple(presets.get("balanced", self.peer.tx_mode))])
        return self.node

    def close(self) -> None:
        for x in self.extras:
            for m in ("stop", "close"):
                if hasattr(x, m):
                    try:
                        getattr(x, m)()
                    except Exception:
                        pass
                    break
        for n in (self.node, self.peer):
            if n is not None:
                n.stop()
        if self.medium is not None:
            self.medium.close()
        elif self.board is not None:
            self.board.close()


def apply_tx_args(node, args) -> None:
    phy = node.phy
    presets = getattr(phy, "PRESETS", {}) or {}
    preset = getattr(args, "preset", None)
    mod = getattr(args, "mod", None)
    fec = getattr(args, "fec", None)
    if preset == "auto" and (mod is not None or fec is not None or getattr(args, "loading", None) not in (None, "off")):
        raise SystemExit("--preset auto picks the mode itself: leave out --mod, --fec and --loading")
    if preset and preset != "auto":
        if preset not in presets:
            raise SystemExit(f"unknown preset {preset!r}; choose from auto, {', '.join(presets)}")
        node.set_tx_mode(*presets[preset])
    if mod is not None or fec is not None:
        from .apps.bertest import parse_scheme
        m, f = node.tx_mode
        if mod is not None:
            m = parse_scheme(f"{mod},{f}", phy)[0]
        if fec is not None:
            f = parse_scheme(f"{m},{fec}", phy)[1]
        node.set_tx_mode(m, f)
    if getattr(args, "bias", None) is not None or getattr(args, "rms", None) is not None:
        node.set_tx_level(args.bias if args.bias is not None else node.cfg.bias_code,
                          args.rms if args.rms is not None else node.cfg.rms_codes)
    apply_loading_arg(node, getattr(args, "loading", None))
    if preset == "auto":
        node.set_auto_mode(True)


def apply_loading_arg(node, loading: Optional[str]) -> None:
    if not loading:
        return
    if loading in ("off", "auto", "own"):
        node.set_loading_mode(loading)
    else:
        if not os.path.exists(loading):
            raise SystemExit(f"--loading: {loading!r} is not off/auto/own or an existing table file")
        node.set_loading_mode("file", loading)


def wait_forever(seconds: Optional[float] = None, tick=None, period: float = 1.0) -> None:
    """Sleep until Ctrl-C (or `seconds`), calling tick() every `period` seconds."""
    t_end = time.monotonic() + seconds if seconds else None
    try:
        while t_end is None or time.monotonic() < t_end:
            time.sleep(period if t_end is None else max(0.0, min(period, t_end - time.monotonic())))
            if tick:
                tick()
    except KeyboardInterrupt:
        print()


def link_line(node) -> str:
    s = node.snapshot()
    T = s.totals
    rx = s.last_rx
    snr = f"SNR {rx.snr_avg_db:5.1f} dB" if rx is not None else "SNR   -  "
    return (f"[{node.name}] TX {s.tx_bps / 1e3:7.1f} kb/s  RX {s.rx_bps / 1e3:7.1f} kb/s  {snr}  frames ok "
            f"{int(T.get('rx_ok', 0))} bad {int(T.get('rx_crc_fail', 0))} lost "
            f"{int(T.get('rx_header_fail', 0) + T.get('rx_bt_missed', 0))}")


# ---------------------------------------------------------------- board commands
def cmd_list(ctx, a) -> int:
    if a.sim:
        print("simulated boards (created per command): SIM-LOCAL, SIM-FAR")
        return 0
    from .device import list_boards
    boards = list_boards()
    if not boards:
        print("no ofdm_vlc boards found (VID 0x1209, PID 0x0001)")
        return 1
    for b in boards:
        print(f"{b.serial}  bus {b.bus} addr {b.address}  {b.speed}  {b.product}")
    return 0


def cmd_info(ctx, a) -> int:
    b = ctx.open_board()
    print("\n".join(b.info.describe()))
    return 0


def cmd_status(ctx, a) -> int:
    b = ctx.open_board()

    def show():
        print("\n".join(b.status().describe()))
        if a.watch:
            print()
    show()
    if a.watch:
        wait_forever(None, show, a.watch)
    return 0


def cmd_rate(ctx, a) -> int:
    b = ctx.open_board()
    actual = b.set_rate(a.msps * 1e6)
    print(f"sample rate {actual / 1e6:.4f} MSPS (divider {b.status().rate_div})")
    return 0


def cmd_tx(ctx, a) -> int:
    b = ctx.open_board()
    if a.source == "stop":
        b.tx_stop()
        print("TX off (DAC asleep, LEDs at 2 mA keep-alive)")
        return 0
    src = {v: k for k, v in P.TX_SRC_NAMES.items()}[a.source]
    param = a.param if a.param is not None else (128 if a.source == "const" else 16)
    b.tx_start(src, param, force=a.force)
    if a.source == "const":
        print(f"DAC code {param}: expect {float(P.led_current_ma(param)):.1f} mA per LED, "
              f"{float(P.isense_mv(param)):.0f} mV at TP5 (ISENSE) and TP4 (DAC_OUT)")
    elif a.source == "ramp":
        print(f"sawtooth 0..255 every 256 samples ({b.sample_rate / 256 / 1e3:.1f} kHz): TP5 "
              f"{float(P.isense_mv(0)):.0f} .. {float(P.isense_mv(255)):.0f} mV")
    elif a.source == "tone":
        p = 1 << (max(4, min(128, param)).bit_length() - 1)
        print(f"sine, period {p} samples = {b.sample_rate / p / 1e6:.4f} MHz, codes 28..228")
    else:
        print("DAC bus toggles 0x00/0xFF every sample: check DAC_D0 against DAC_CLK (PE5) on a scope")
    if a.sim:
        print("(simulated board: this only lasts while the command runs; press Ctrl-C to stop)")
        wait_forever(a.seconds)
    else:
        print("the test source keeps running after this command exits; stop it with: tx stop")
    return 0


def cmd_rx_capture(ctx, a) -> int:
    b = ctx.open_board()
    if a.sim:
        b2 = ctx.peer_board
        b2.tx_start(P.TX_SRC_TONE, a.sim_tone)
        t_end = time.monotonic() + 10.0       # wait for the far end's DAC to wake and stream (10 ms of sim time)
        while not (b2.status().flags & P.ST_TX_DMA) and time.monotonic() < t_end:
            time.sleep(0.01)
        time.sleep(0.1)                       # and for the receiver's AC coupling to settle after the light step
    codes = b.capture(a.samples, rising_edge=a.rising, timeout=max(10.0, a.samples / b.sample_rate * 20))
    if a.out:
        np.save(a.out, codes)
        print(f"saved {len(codes)} ADC codes to {a.out}")
    from .gui.plots import capture_stats
    st = capture_stats(codes, b.sample_rate)
    print(f"mean {st['mean']:.1f}  rms {st['rms']:.1f} codes  min {st['min']:.0f}  max {st['max']:.0f}  "
          f"clipped {100 * st['clip']:.3f} %")
    print(f"strongest tone {st['peak_hz'] / 1e6:.4f} MHz, {st['snr_db']:.1f} dB above the rest of the band")
    if a.png:
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        fig = Figure(figsize=(8, 6))
        FigureCanvasAgg(fig)
        ax1, ax2 = fig.subplots(2, 1)
        n = min(len(codes), 2000)
        ax1.plot(np.arange(n) / b.sample_rate * 1e6, codes[:n], lw=0.7)
        ax1.set_xlabel("time [us]")
        ax1.set_ylabel("ADC code")
        x = codes - codes.mean()
        sp = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
        f = np.fft.rfftfreq(len(x), 1 / b.sample_rate)
        ax2.plot(f / 1e6, 10 * np.log10(sp / sp.max() + 1e-15), lw=0.7)
        ax2.set_xlabel("frequency [MHz]")
        ax2.set_ylabel("dB")
        ax2.set_ylim(-100, 5)
        fig.tight_layout()
        fig.savefig(a.png, dpi=110)
        print(f"plot saved to {a.png}")
    return 0


def cmd_power(ctx, a) -> int:
    b = ctx.open_board()
    if a.sim:
        ctx.peer_board.tx_start(P.TX_SRC_CONST, 128)
    print("received light (photodiode DC current = ambient + LEDs). Aim for the maximum. Ctrl-C to stop.")
    best = [0.0]

    def show():
        st = b.status()
        ua = st.photocurrent_ua
        best[0] = max(best[0], ua)
        n = 0 if ua <= 0.1 else int(50 * math.log10(ua / 0.1) / 3.0)
        print(f"\r{ua:7.3f} uA  {st.pd_dc_mv:5d} mV  |{'#' * max(0, min(50, n)):50s}|  best {best[0]:.3f} uA ",
              end="", flush=True)
    wait_forever(a.seconds, show, a.interval)
    print()
    return 0


def cmd_dacphase(ctx, a) -> int:
    b = ctx.open_board()
    b.set_dac_phase(a.ticks)
    print(f"DAC phase: {b.status().dac_phase} ticks" + (" (auto)" if a.ticks == 0 else ""))
    return 0


def cmd_adcedge(ctx, a) -> int:
    b = ctx.open_board()
    rising = a.edge == "rising"
    try:
        b.rx_stop()
    except Exception:
        pass
    b.rx_start(rising_edge=rising)
    print(f"RX on, DCMI samples on the {a.edge} ADC_CLK edge (applies until the next rx start)")
    if a.sim:
        b.rx_stop()
    return 0


def cmd_idle(ctx, a) -> int:
    b = ctx.open_board()
    b.set_tx_idle(a.code)
    print(f"idle code {a.code}: played between bursts and on underrun")
    return 0


# ---------------------------------------------------------------- application commands
def cmd_chat(ctx, a) -> int:
    from .apps.chat import ChatApp
    node = ctx.open_node(a.name or "me", tx=True, rx=True, peer_tx=True, peer_rx=True)
    chat = ChatApp(node, a.name or node.name, repeats=a.repeats)
    if a.sim:
        bot = ChatApp(ctx.peer, "far-end")
        bot.on_message(lambda m: (not m.local) and bot.send(f"echo: {m.text}"))

    def show(m):
        if not m.local:
            print(f"\r{time.strftime('%H:%M:%S', time.localtime(m.time))} {m.sender}: {m.text}\n> ", end="", flush=True)
    chat.on_message(show)
    print("chat over light. Type a line and press Enter; Ctrl-D or Ctrl-C to quit.")
    try:
        while True:
            line = input("> ")
            if line.strip():
                chat.send(line.strip())
    except (EOFError, KeyboardInterrupt):
        print()
    return 0


def cmd_send_file(ctx, a) -> int:
    from .apps.files import FileApp
    node = ctx.open_node(tx=True, rx=not a.oneway, peer_rx=True, peer_tx=not a.oneway)
    app = FileApp(node, rounds=a.rounds)
    ctx.extras.append(app)
    if a.sim:
        out = Path(a.sim_out or tempfile.mkdtemp(prefix="ofdm_vlc_rx_"))
        rx_app = FileApp(ctx.peer, out_dir=out)
        ctx.extras.append(rx_app)
        rx_app.on_complete(lambda f: print(f"\n[far end] received {f.name} -> {f.path}"))
    transfers = [app.send_file(p, rounds=a.rounds) for p in a.paths]

    def tick():
        line = "  ".join(f"{t.name}: {100 * t.progress:.0f}% ({t.state})" for t in transfers)
        print(f"\r{line}   {link_line(node)}", end="", flush=True)
    t0 = time.monotonic()
    try:
        while any(t.state in ("sending", "repairing") for t in transfers):
            time.sleep(0.5)
            tick()
            if a.timeout and time.monotonic() - t0 > a.timeout:
                print("\ntimeout")
                break
        node.board.tx_drain(2.0) if hasattr(node.board, "tx_drain") else time.sleep(1.0)
        time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    print()
    for t in transfers:
        print(f"{t.name}: {t.state}, {t.chunks_sent} chunks sent in {time.monotonic() - t.t_start:.1f} s")
    return 0


def cmd_receive(ctx, a) -> int:
    from .apps.chat import ChatApp
    from .apps.files import FileApp
    node = ctx.open_node(tx=a.duplex, rx=True, peer_tx=True, peer_rx=a.duplex)
    app = FileApp(node, out_dir=a.out)
    ctx.extras.append(app)
    chat = ChatApp(node)
    chat.on_message(lambda m: (not m.local) and print(f"\n{m.sender}: {m.text}"))
    done = []
    app.on_complete(lambda f: (done.append(f), print(f"\nreceived {f.name} ({f.size} B) -> {f.path}")))
    if a.sim:
        tx_app = FileApp(ctx.peer, rounds=3)
        ctx.extras.append(tx_app)
        from .gui.app import demo_image
        img = demo_image(Path(tempfile.mkdtemp()) / "sim_photo.png")
        tx_app.send_file(img)
    print(f"receiving into {app.out_dir} (Ctrl-C to stop)")

    def tick():
        prog = "  ".join(f"{f.name}: {100 * f.progress:.0f}%" for f in app.incoming.values()
                         if f.have_meta and f.state == "receiving")
        print(f"\r{link_line(node)}  {prog}", end="", flush=True)
        if a.count and len(done) >= a.count:
            raise KeyboardInterrupt
    wait_forever(a.seconds, tick, 0.5)
    return 0


def _tunnel_node(ctx, a, tx: bool, rx: bool):
    node = ctx.open_node(tx=tx, rx=rx, peer_tx=rx, peer_rx=tx)
    return node


def cmd_tunnel(ctx, a) -> int:
    from .apps.tunnel import UdpTunnel
    node = _tunnel_node(ctx, a, tx=a.listen is not None, rx=a.forward is not None)
    t = UdpTunnel(node, a.listen, a.forward, a.stream_id, forward_host=a.forward_host).start()
    ctx.extras.append(t)
    print(f"tunnel: udp {a.listen} -> light -> udp {a.forward_host}:{a.forward} (stream {a.stream_id}). Ctrl-C to stop")
    wait_forever(a.seconds, lambda: print(f"\r{t.describe()}   {link_line(node)}", end="", flush=True))
    return 0


def _media_send(ctx, a, kind: str) -> int:
    from .apps import media
    from .apps.tunnel import STREAM_AUDIO, STREAM_VIDEO, UdpTunnel
    node = ctx.open_node(tx=True, rx=False, peer_rx=True)
    sid = STREAM_VIDEO if kind == "video" else STREAM_AUDIO
    t = UdpTunnel(node, a.port, None, sid).start()
    ctx.extras.append(t)
    if a.sim:
        pt = UdpTunnel(ctx.peer, None, a.port + 1, sid).start()
        ctx.extras.append(pt)
        print(f"(sim) the far end re-emits the stream on udp {a.port + 1}; play it with: "
              f"{' '.join(media.video_player_cmd(a.port + 1) if kind == 'video' else media.audio_player_cmd(a.port + 1))}")
    if kind == "video":
        if a.file:
            cmd = media.file_cmd(a.file, a.port, bitrate_kbps=a.kbps, width=a.width, loop=a.loop)
        elif a.test:
            cmd = media.test_pattern_cmd(a.port, bitrate_kbps=a.kbps, width=a.width)
        else:
            cmd = media.camera_cmd(a.port, device=str(a.camera), width=a.width, bitrate_kbps=a.kbps,
                                   with_audio=str(a.mic) if a.with_audio else None)
    else:
        cmd = media.mic_cmd(a.port, device=str(a.mic), bitrate_kbps=a.kbps)
    print("running:", " ".join(cmd))
    proc = media.MediaProcess(cmd, f"{kind}-send").start()
    ctx.extras.append(proc)
    wait_forever(a.seconds, lambda: print(f"\r{proc.describe()[:60]:60s} {t.describe()}  {link_line(node)}",
                                          end="", flush=True))
    return 0


def _media_recv(ctx, a, kind: str) -> int:
    from .apps import media
    from .apps.tunnel import STREAM_AUDIO, STREAM_VIDEO, UdpTunnel
    node = ctx.open_node(tx=False, rx=True, peer_tx=True)
    sid = STREAM_VIDEO if kind == "video" else STREAM_AUDIO
    t = UdpTunnel(node, None, a.port, sid).start()
    ctx.extras.append(t)
    if a.sim:
        pt = UdpTunnel(ctx.peer, a.port - 1, None, sid).start()
        ctx.extras.append(pt)
        src = media.test_pattern_cmd(a.port - 1) if kind == "video" else \
            media.test_pattern_cmd(a.port - 1, audio=True)
        sp = media.MediaProcess(src, "sim-source").start()
        ctx.extras.append(sp)
        print("(sim) the far end sends ffmpeg's test pattern")
    if a.no_player:
        print(f"stream arrives on udp://127.0.0.1:{a.port}")
        proc = None
    else:
        cmd = media.video_player_cmd(a.port) if kind == "video" else media.audio_player_cmd(a.port)
        print("running:", " ".join(cmd))
        proc = media.MediaProcess(cmd, f"{kind}-player").start()
        ctx.extras.append(proc)
    wait_forever(a.seconds, lambda: print(f"\r{t.describe()}  {link_line(node)}", end="", flush=True))
    return 0


def cmd_video_send(ctx, a) -> int:
    return _media_send(ctx, a, "video")


def cmd_video_recv(ctx, a) -> int:
    return _media_recv(ctx, a, "video")


def cmd_audio_send(ctx, a) -> int:
    return _media_send(ctx, a, "audio")


def cmd_audio_recv(ctx, a) -> int:
    return _media_recv(ctx, a, "audio")


def _ber_run(ctx, a, schemes_text: Optional[List[str]]) -> int:
    from .apps.bertest import format_table, parse_scheme, table_rows
    role = a.role
    node = ctx.open_node(tx=role in ("tx", "both"), rx=role in ("rx", "both"), peer_tx=role == "rx",
                         peer_rx=role == "tx")
    phy = node.phy
    if schemes_text:
        schemes = [parse_scheme(s, phy) for s in schemes_text]
    elif getattr(a, "all_codes", False) or a.cmd == "fec-lab":
        mods = [parse_scheme(f"{m},0", phy)[0] for m in (a.mods.split(",") if getattr(a, "mods", None) else ["QPSK"])]
        schemes = [(m, f) for m in mods for f in sorted(phy.FEC_SCHEMES)]
    else:
        schemes = [node.tx_mode]
    if role == "both" and a.sim:
        role_note = "(sim: local node transmits and the far end receives; the table shows the far end)"
    else:
        role_note = ""
    sender = node if role in ("tx", "both") else (ctx.peer if a.sim else None)
    receiver = (ctx.peer if (a.sim and role in ("tx", "both")) else node) if role != "tx" or a.sim else None
    if a.sim and role == "rx":
        receiver = node
    if a.sim and role in ("tx", "both"):
        ctx.peer.set_rx_enabled(True)
        receiver = ctx.peer
    if sender is not None:
        sender.set_ber_test(True, schemes, payload_len=a.len)
        print("transmitting BER-test frames: " + ", ".join(f"{phy.MODULATIONS[m]}/{getattr(phy.FEC_SCHEMES[f], 'name', f)}"
                                                       for m, f in schemes), role_note)

    rec = None
    if receiver is not None:
        from .link.metrics import MetricsRecorder
        rec = MetricsRecorder(receiver, period_s=0.25).start()
        ctx.extras.append(rec)

    def tick():
        if receiver is not None:
            rows = table_rows(receiver.snapshot(), phy)
            print("\x1b[2J\x1b[H" if a.clear else "")
            print(format_table(rows))
            print(link_line(receiver))
            print(live_ber_line(rec))
        else:
            print(f"\r{link_line(node)}", end="", flush=True)
    wait_forever(a.seconds, tick, a.interval)
    if receiver is not None:
        print(format_table(table_rows(receiver.snapshot(), phy)))
        if getattr(a, "csv", None):
            print(f"{rec.to_csv(a.csv)} metric rows written to {a.csv}")
    return 0


def live_ber_line(rec) -> str:
    """BER/FER over the last second (the table above is cumulative)."""
    import math
    rows = list(rec.history)[-4:] if rec is not None else []
    if not rows:
        return "now: -"

    def avg(key):
        v = [r.get(key) for r in rows if r.get(key) is not None and not math.isnan(r.get(key))]
        return sum(v) / len(v) if v else float("nan")

    def f(x, fmt):
        return "-" if math.isnan(x) else fmt.format(x)
    return (f"last 1 s: BER before FEC {f(avg('ber_pre'), '{:.2e}')}, after FEC {f(avg('ber_post'), '{:.2e}')}, "
            f"FER {f(avg('fer'), '{:.2%}')}, SNR {f(avg('snr_db'), '{:.1f}')} dB, EVM {f(avg('evm_db'), '{:.1f}')} dB, "
            f"goodput {f(avg('rx_goodput_bps') / 1e6, '{:.2f}')} Mb/s, DSP load {f(avg('dsp_load_pct'), '{:.0f}')} %")


def cmd_ber(ctx, a) -> int:
    return _ber_run(ctx, a, a.scheme)


def cmd_fec_lab(ctx, a) -> int:
    return _ber_run(ctx, a, a.scheme)


def cmd_metrics(ctx, a) -> int:
    from .link.metrics import METRICS, MetricsRecorder, describe
    node = ctx.open_node(tx=a.tx, rx=True, peer_tx=True, peer_rx=a.tx, peer_ber=a.sim)
    rec = MetricsRecorder(node, period_s=a.period).start()
    ctx.extras.append(rec)
    keys = a.keys.split(",") if a.keys else ["snr_db", "evm_db", "ber_pre", "ber_post", "fer", "rx_goodput_bps",
                                             "sfo_ppm", "rx_level_dbfs", "light_ua", "dsp_load_pct", "latency_ms",
                                             "underruns_s", "rx_drops_s"]
    unknown = [k for k in keys if k not in METRICS]
    if unknown:
        raise SystemExit(f"unknown metric(s) {', '.join(unknown)}; known: {', '.join(METRICS)}")
    print("live metrics every %.1f s (Ctrl-C to stop)%s" % (a.interval, f"; CSV -> {a.csv}" if a.csv else ""))
    wait_forever(a.seconds, lambda: print(time.strftime("%H:%M:%S ") + describe(rec.latest(), keys), flush=True),
                 a.interval)
    if a.csv:
        print(f"{rec.to_csv(a.csv)} rows written to {a.csv}")
    return 0


def cmd_gui(ctx, a) -> int:
    from .gui.app import gui_main
    factory = None
    if not a.sim:
        def factory():
            from .device import Board
            b = Board(a.serial)
            if a.rate:
                b.set_rate(a.rate * 1e6)
            return b
    return gui_main(factory, sim=a.sim, screenshot=a.screenshot, after=a.after, all_tabs=a.all_tabs,
                    speed=a.sim_speed, distance_m=a.sim_distance, channel=a.sim_channel, out_dir=a.out,
                    name=a.name, start_tx=not a.no_tx, start_rx=not a.no_rx, fs=(a.rate or 5.0) * 1e6,
                    node_setup=lambda node: apply_tx_args(node, a))


def cmd_sim_demo(ctx, a) -> int:
    from .gui.app import sim_demo_main
    return sim_demo_main(screenshot=a.screenshot, after=a.after, all_tabs=a.all_tabs, speed=a.sim_speed,
                         distance_m=a.sim_distance, channel=a.sim_channel, script=a.script,
                         fs=(a.rate or 5.0) * 1e6)


# ---------------------------------------------------------------- argument parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python3 -m ofdm_vlc", description="OFDM visible-light link: host software.",
                                epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    g = common.add_argument_group("board selection")
    g.add_argument("--serial", help="USB serial number of the board (default: the first one found)")
    g.add_argument("--rate", type=float, help="sample rate in MSPS (5..20) set before starting")
    g.add_argument("--name", help="node name shown to the far end")
    s = common.add_argument_group("simulation (no hardware)")
    s.add_argument("--sim", action="store_true", help="use simulated boards; a second one plays the far end")
    s.add_argument("--sim-distance", type=float, default=1.0, metavar="M", help="distance between the boards [m]")
    s.add_argument("--sim-speed", type=float, default=0.25, metavar="X",
                   help="simulated time / wall time in realtime mode (default 0.25: both ends share this computer)")
    s.add_argument("--sim-fast", action="store_true", help="run the simulation as fast as possible (lock-step)")
    s.add_argument("--sim-channel", default="auto", choices=["auto", "physical", "fallback", "ideal"],
                   help="channel model (auto = physical model if available)")
    s.add_argument("--sim-ambient", type=float, default=4.0, metavar="UA", help="ambient photocurrent [uA]")
    s.add_argument("--sim-seed", type=int, default=None)
    txo = argparse.ArgumentParser(add_help=False)
    t = txo.add_argument_group("transmit settings")
    t.add_argument("--preset", help="max-range, robust, balanced, fast, ldpc, uncoded (PHY presets), or auto: "
                   "follow the far end's SNR and frame errors (duplex links)")
    t.add_argument("--mod", help="modulation: BPSK, QPSK, 16-QAM, 64-QAM (or id)")
    t.add_argument("--fec", help="FEC scheme name or id (see 'fec-lab --help')")
    t.add_argument("--bias", type=int, help="DCO bias DAC code (default 128)")
    t.add_argument("--rms", type=float, help="OFDM RMS in DAC codes (default 36)")
    t.add_argument("--force", action="store_true", help="transmit even if the USB port advertises < 1.5 A")
    t.add_argument("--loading", metavar="MODE", help="bit loading: off, auto (far end's recommendation, duplex), "
                   "own (this node's measured SNR) or a table FILE (bits or SNR per subcarrier)")

    sub = p.add_subparsers(dest="cmd", metavar="command")
    sub.required = True

    def add(name, fn, help_, parents=(common,)):
        sp = sub.add_parser(name, help=help_, description=help_, parents=list(parents))
        sp.set_defaults(func=fn)
        return sp

    add("list", cmd_list, "list ofdm_vlc boards on USB")
    add("info", cmd_info, "firmware version, clocks, USB speed, boot checks")
    sp = add("status", cmd_status, "counters, sample rate, USB power class, received light")
    sp.add_argument("--watch", type=float, metavar="S", help="repeat every S seconds")
    sp = add("rate", cmd_rate, "set the sample rate (TX and RX must be off)")
    sp.add_argument("msps", type=float)
    sp = add("tx", cmd_tx, "DAC test sources for bring-up (ramp, const, tone, square) or stop")
    sp.add_argument("source", choices=["ramp", "const", "tone", "square", "stop"])
    sp.add_argument("--param", type=int, help="const: DAC code; tone: period in samples (power of 2, 4..128)")
    sp.add_argument("--force", action="store_true", help="start even if the USB port advertises < 1.5 A")
    sp.add_argument("--seconds", type=float, help="(sim) run time")
    sp = add("rx-capture", cmd_rx_capture, "capture raw ADC samples, print level/tone statistics, save .npy")
    sp.add_argument("samples", type=int, nargs="?", default=65536)
    sp.add_argument("--out", help="save the codes to this .npy file")
    sp.add_argument("--png", help="save a time/spectrum plot")
    sp.add_argument("--rising", action="store_true", help="DCMI samples on the rising ADC_CLK edge")
    sp.add_argument("--sim-tone", type=int, default=16, help="(sim) the far end plays a tone with this period")
    sp = add("power", cmd_power, "received-light monitor for aiming (photodiode DC current)")
    sp.add_argument("--interval", type=float, default=0.3)
    sp.add_argument("--seconds", type=float)
    sp = add("dacphase", cmd_dacphase, "TIM15 ticks between the DMA write and the DAC latch edge (0 = auto)")
    sp.add_argument("ticks", type=int)
    sp = add("adcedge", cmd_adcedge, "start RX sampling on the rising or falling ADC_CLK edge")
    sp.add_argument("edge", choices=["rising", "falling"])
    sp = add("idle", cmd_idle, "DAC code played between bursts and on underrun")
    sp.add_argument("code", type=int)

    sp = add("chat", cmd_chat, "interactive text chat over the light link", (common, txo))
    sp.add_argument("--repeats", type=int, default=3, help="copies of each message (one-way links)")
    sp = add("send-file", cmd_send_file, "send files or photos (carousel; duplex repair when the far end answers)",
             (common, txo))
    sp.add_argument("paths", nargs="+")
    sp.add_argument("--rounds", type=int, default=3, help="times the whole file is repeated on a one-way link")
    sp.add_argument("--oneway", action="store_true", help="do not listen for repair requests")
    sp.add_argument("--timeout", type=float)
    sp.add_argument("--sim-out", help="(sim) folder for the far end's received files")
    sp = add("receive", cmd_receive, "receive files, photos and chat; saves to ~/Downloads/ofdm_vlc", (common, txo))
    sp.add_argument("--out", help="output folder")
    sp.add_argument("--duplex", action="store_true", help="also transmit: request missing chunks (needs a reverse link)")
    sp.add_argument("--count", type=int, help="stop after this many files")
    sp.add_argument("--seconds", type=float)
    sp = add("tunnel", cmd_tunnel, "generic UDP tunnel: local UDP port -> light -> far UDP port", (common, txo))
    sp.add_argument("--listen", type=int, help="local UDP port to read datagrams from (sending side)")
    sp.add_argument("--forward", type=int, help="UDP port to re-emit received datagrams to (receiving side)")
    sp.add_argument("--forward-host", default="127.0.0.1")
    sp.add_argument("--stream-id", type=int, default=0)
    sp.add_argument("--seconds", type=float)
    for kind, fn_s, fn_r, port in (("video", cmd_video_send, cmd_video_recv, 5600),
                                   ("audio", cmd_audio_send, cmd_audio_recv, 5602)):
        sp = add(f"{kind}-send", fn_s, f"send live {kind} (ffmpeg -> MPEG-TS/UDP -> light)", (common, txo))
        sp.add_argument("--port", type=int, default=port, help="local UDP port between ffmpeg and the tunnel")
        sp.add_argument("--kbps", type=int, default=1200 if kind == "video" else 48)
        sp.add_argument("--mic", default="0", help="avfoundation audio device index")
        sp.add_argument("--seconds", type=float)
        if kind == "video":
            sp.add_argument("--camera", default="0", help="avfoundation video device index")
            sp.add_argument("--file", help="send this video file instead of the camera")
            sp.add_argument("--loop", action="store_true", help="loop the file")
            sp.add_argument("--test", action="store_true", help="send ffmpeg's test pattern (no camera)")
            sp.add_argument("--width", type=int, default=640)
            sp.add_argument("--with-audio", action="store_true", help="add the microphone to the video stream")
        sp = add(f"{kind}-recv", fn_r, f"receive live {kind} and play it with ffplay", (common, txo))
        sp.add_argument("--port", type=int, default=port + 1, help="UDP port the player listens on")
        sp.add_argument("--no-player", action="store_true", help="only forward to the UDP port")
        sp.add_argument("--seconds", type=float)
    for name, fn, help_ in (("ber", cmd_ber, "BER test: PRBS frames, pre/post-FEC BER and FER"),
                            ("fec-lab", cmd_fec_lab, "compare FEC codes on the same channel (round-robin frames)")):
        sp = add(name, fn, help_, (common, txo))
        sp.add_argument("--role", choices=["tx", "rx", "both"], default="both",
                        help="tx: send test frames; rx: measure; both: this node does both (duplex)")
        sp.add_argument("--scheme", action="append", metavar="MOD,FEC",
                        help="(repeatable) e.g. QPSK,none  16-QAM,conv  1,3")
        sp.add_argument("--mods", help="fec-lab: modulations to combine with every code, e.g. QPSK,16-QAM")
        sp.add_argument("--len", type=int, default=1024, help="payload bytes per test frame")
        sp.add_argument("--seconds", type=float)
        sp.add_argument("--interval", type=float, default=2.0)
        sp.add_argument("--clear", action="store_true", help="redraw the table in place")
        sp.add_argument("--csv", help="write the receiver's live metrics history to this CSV at the end")
    sp = add("metrics", cmd_metrics, "live link metrics (BER, FER, SNR, EVM, rates, sync, light, DSP load, "
             "latency, USB events) printed every interval; --csv saves the whole history", (common, txo))
    sp.add_argument("--csv", help="CSV file for the full metrics history (written at exit)")
    sp.add_argument("--seconds", type=float)
    sp.add_argument("--interval", type=float, default=1.0, help="print period [s]")
    sp.add_argument("--period", type=float, default=0.25, help="sampling period [s]")
    sp.add_argument("--keys", help="comma-separated metric names to print (default: the main ones)")
    sp.add_argument("--tx", action="store_true", help="also transmit (duplex: enables far-end reports)")
    sp = add("gui", cmd_gui, "the node window (constellations, SNR, chat, files, audio/video, FEC lab, bring-up)",
             (common, txo))
    sp.add_argument("--screenshot", help="save a PNG of the window after --after seconds and exit (headless)")
    sp.add_argument("--after", type=float, default=5.0)
    sp.add_argument("--all-tabs", action="store_true", help="with --screenshot: one PNG per tab")
    sp.add_argument("--out", help="folder for received files")
    sp.add_argument("--no-tx", action="store_true", help="start with the transmitter off")
    sp.add_argument("--no-rx", action="store_true", help="start with the receiver off")
    sp = add("sim-demo", cmd_sim_demo, "two simulated nodes (A and B) facing each other, two windows")
    sp.add_argument("--script", action="store_true", help="play a short demo: chat, a photo, BER test, FEC lab")
    sp.add_argument("--screenshot", help="PNG prefix: saves <prefix>_A.png and <prefix>_B.png, then exits")
    sp.add_argument("--after", type=float, default=5.0)
    sp.add_argument("--all-tabs", action="store_true")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "cmd", None) == "sim-demo":
        args.sim = True
    ctx = Ctx(args)
    try:
        return int(args.func(ctx, args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        from .link.phyapi import phy_available
        if not phy_available() and isinstance(e, ImportError):
            print(f"error: {e}\n(the PHY package is not complete yet)", file=sys.stderr)
            return 2
        name = type(e).__name__
        if name in ("DeviceError", "SimDeviceError", "UsbError", "LibusbNotFound"):
            print(f"error: {e}", file=sys.stderr)
            return 1
        raise
    finally:
        ctx.close()
