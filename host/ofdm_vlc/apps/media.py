"""ffmpeg / ffplay helpers for live video and audio over the UDP tunnel.

Senders write MPEG-TS over UDP to the local tunnel port; players read MPEG-TS from the tunnel's output port.
  video   camera (avfoundation) -> scale -> H.264 (libx264 ultrafast, zerolatency, GOP 1 s) -> MPEG-TS -> udp
  audio   microphone (avfoundation) -> Opus 48 kb/s, 20 ms frames -> MPEG-TS -> udp
  file    any video file, real-time (-re), transcoded to the same H.264 + Opus format (or copied)
  test    ffmpeg's built-in test pattern + 440 Hz tone: no camera or permissions needed
Players run ffplay with low-latency flags. On macOS the first camera/microphone use asks for permission for the
terminal (or Python) that starts ffmpeg.
"""
from __future__ import annotations

import collections
import re
import shutil
import subprocess
import threading
from typing import Deque, List, Optional, Sequence, Tuple


def ffmpeg_path() -> str:
    return shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


def ffplay_path() -> str:
    return shutil.which("ffplay") or "/opt/homebrew/bin/ffplay"


def _udp(port: int, pkt_size: int) -> str:
    return f"udp://127.0.0.1:{int(port)}?pkt_size={int(pkt_size)}"


def _udp_in(port: int) -> str:
    return f"udp://127.0.0.1:{int(port)}?fifo_size=1000000&overrun_nonfatal=1"


_LOWLAT_OUT = ["-flush_packets", "1", "-muxdelay", "0", "-muxpreload", "0", "-f", "mpegts"]


def h264_args(bitrate_kbps: int = 1200, fps: int = 30, encoder: str = "libx264") -> List[str]:
    br = f"{int(bitrate_kbps)}k"
    if encoder == "h264_videotoolbox":
        return ["-c:v", "h264_videotoolbox", "-realtime", "1", "-b:v", br, "-g", str(fps), "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-profile:v", "baseline",
            "-pix_fmt", "yuv420p", "-g", str(fps), "-keyint_min", str(fps), "-sc_threshold", "0",
            "-b:v", br, "-maxrate", br, "-bufsize", f"{max(100, int(bitrate_kbps) // 2)}k",
            "-x264-params", "repeat-headers=1"]


def opus_args(bitrate_kbps: int = 48) -> List[str]:
    return ["-c:a", "libopus", "-b:a", f"{int(bitrate_kbps)}k", "-application", "lowdelay",
            "-frame_duration", "20", "-ac", "1", "-ar", "48000"]


def camera_cmd(port: int, device: str = "0", capture_size: str = "1280x720", width: int = 640, fps: int = 30,
               bitrate_kbps: int = 1200, encoder: str = "libx264", with_audio: Optional[str] = None) -> List[str]:
    """Camera (and optionally microphone `with_audio`) -> H.264 MPEG-TS -> udp://127.0.0.1:port."""
    src = f"{device}:{with_audio if with_audio is not None else 'none'}"
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "warning", "-f", "avfoundation", "-framerate", str(fps),
           "-video_size", capture_size, "-i", src, "-vf", f"scale={int(width)}:-2"]
    cmd += h264_args(bitrate_kbps, fps, encoder)
    cmd += opus_args() if with_audio is not None else ["-an"]
    return cmd + _LOWLAT_OUT + [_udp(port, 1316)]


def mic_cmd(port: int, device: str = "0", bitrate_kbps: int = 48) -> List[str]:
    return ([ffmpeg_path(), "-hide_banner", "-loglevel", "warning", "-f", "avfoundation", "-i", f"none:{device}"]
            + opus_args(bitrate_kbps) + _LOWLAT_OUT + [_udp(port, 376)])


def file_cmd(path: str, port: int, transcode: bool = True, bitrate_kbps: int = 1200, width: int = 640,
             loop: bool = False) -> List[str]:
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "warning", "-re"]
    if loop:
        cmd += ["-stream_loop", "-1"]
    cmd += ["-i", str(path)]
    if transcode:
        cmd += ["-vf", f"scale={int(width)}:-2"] + h264_args(bitrate_kbps) + opus_args()
    else:
        cmd += ["-c", "copy"]
    return cmd + _LOWLAT_OUT + [_udp(port, 1316)]


def test_pattern_cmd(port: int, bitrate_kbps: int = 800, width: int = 640, height: int = 360, fps: int = 30,
                     audio: bool = True) -> List[str]:
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "warning", "-re", "-f", "lavfi",
           "-i", f"testsrc2=size={width}x{height}:rate={fps}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
    cmd += h264_args(bitrate_kbps, fps) + (opus_args() if audio else ["-an"])
    return cmd + _LOWLAT_OUT + [_udp(port, 1316)]


def video_player_cmd(port: int, title: str = "ofdm_vlc video") -> List[str]:
    return [ffplay_path(), "-hide_banner", "-loglevel", "warning", "-fflags", "nobuffer", "-flags", "low_delay",
            "-framedrop", "-probesize", "65536", "-analyzeduration", "500000", "-sync", "ext",
            "-window_title", title, _udp_in(port)]


def audio_player_cmd(port: int) -> List[str]:
    return [ffplay_path(), "-hide_banner", "-loglevel", "warning", "-nodisp", "-fflags", "nobuffer",
            "-flags", "low_delay", "-probesize", "32768", "-analyzeduration", "200000", _udp_in(port)]


_DEV_RE = re.compile(r"\[(\d+)\]\s+(.*)$")


def parse_avfoundation_devices(text: str) -> Tuple[List[Tuple[int, str]], List[Tuple[int, str]]]:
    video: List[Tuple[int, str]] = []
    audio: List[Tuple[int, str]] = []
    cur = None
    for line in text.splitlines():
        if "video devices" in line:
            cur = video
            continue
        if "audio devices" in line:
            cur = audio
            continue
        m = _DEV_RE.search(line)
        if m and cur is not None:
            name = re.sub(r"\s*\[uid:[^\]]*\]\s*$", "", m.group(2)).strip()
            cur.append((int(m.group(1)), name))
    return video, audio


def list_avfoundation_devices(timeout: float = 10.0) -> Tuple[List[Tuple[int, str]], List[Tuple[int, str]]]:
    """(video devices, audio devices) as [(index, name)]. Empty lists if ffmpeg or avfoundation is missing."""
    try:
        p = subprocess.run([ffmpeg_path(), "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                           capture_output=True, text=True, timeout=timeout)
    except Exception:
        return [], []
    return parse_avfoundation_devices(p.stderr + p.stdout)


class MediaProcess:
    """A running ffmpeg/ffplay with its last output lines kept for the GUI/CLI."""

    def __init__(self, cmd: Sequence[str], name: str = "media"):
        self.cmd = list(cmd)
        self.name = name
        self.proc: Optional[subprocess.Popen] = None
        self.lines: Deque[str] = collections.deque(maxlen=50)

    def start(self) -> "MediaProcess":
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
        threading.Thread(target=self._reader, daemon=True).start()
        return self

    def _reader(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.append(line.rstrip())

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self, timeout: float = 3.0) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    def describe(self) -> str:
        if self.proc is None:
            return f"{self.name}: not started"
        state = "running" if self.running else f"exited ({self.proc.returncode})"
        tail = self.lines[-1] if self.lines else ""
        return f"{self.name}: {state}" + (f" - {tail}" if tail else "")
