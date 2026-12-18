# Applications

Every application works from the GUI tab of the same name or from the command line. On the command line, start the
receiving side first, then the sender. Both sides need the same sample rate (default 10 MSPS) and the transmitter
needs no other setting to match: the receiver learns the modulation and code from each frame's header.

## Text chat

**GUI:** *Chat* tab. Type, press Enter or *Send*. Messages from the far end appear with the sender's name.

**Command line** (on both computers):

```bash
python3 -m ofdm_vlc chat --name Nick
```

Each message is sent 3 times (`--repeats`) because a one-way link has no acknowledgements; the receiver shows each
message once.

## Photos and files

<figure>
<img src="img/gui_files.png" alt="Files and photos tab">
<figcaption>A photo received over the simulated link: SHA-256 checked, saved, and shown in the preview.</figcaption>
</figure>

**GUI:** *Files & photos* tab. *Send file...* or *Send photo...* starts a transfer. A progress bar runs on both sides,
received images appear in the preview, and *Open received folder* shows `~/Downloads/ofdm_vlc/`.

**Command line:**

```bash
python3 -m ofdm_vlc receive                    # on the receiving computer
python3 -m ofdm_vlc send-file photo.jpg        # on the sending computer
```

How it works: the file is cut into 1 KB pieces with a description (name, size, SHA-256 checksum). The sender cycles
through all pieces several times (`--rounds`, the carousel). The receiver keeps every piece it gets, and saves the
file once all of them have arrived and the checksum matches. In duplex (`receive --duplex`) the receiver asks for the
missing pieces only, which is much faster at the edge of range.

## Live audio

**GUI:** *Audio & video* tab, *Start sending microphone* on one side and *Start audio player* on the other.

**Command line:**

```bash
python3 -m ofdm_vlc audio-recv                 # receiving computer: plays through ffplay
python3 -m ofdm_vlc audio-send                 # sending computer: microphone 0, Opus
python3 -m ofdm_vlc audio-send --mic 1 --kbps 96
```

The microphone is captured and compressed with Opus by ffmpeg, carried as MPEG-TS packets over UDP into the link,
and played by ffplay on the far side. Opus at 64 kb/s is a few percent of even the slowest preset.

## Live video

<figure>
<img src="img/gui_media.png" alt="Audio and video tab" style="max-height:95mm">
<figcaption>The Audio & video tab: source, bit rate and the UDP ports between ffmpeg and the light link.</figcaption>
</figure>

**GUI:** *Audio & video* tab. Pick the camera, a video file or the test pattern, set the bit rate, *Start sending
video*; on the far side *Start video player*.

**Command line:**

```bash
python3 -m ofdm_vlc video-recv                         # receiving computer
python3 -m ofdm_vlc video-send --camera 0              # sending computer: webcam
python3 -m ofdm_vlc video-send --file clip.mp4 --loop  # a video file
python3 -m ofdm_vlc video-send --test --with-audio     # test pattern + microphone
```

The video path is the "H.264 over UDP" design: ffmpeg encodes H.264 tuned for low latency, with a key frame every
second. The stream is packed into MPEG-TS, sent as UDP datagrams into the light link, and played by ffplay on the far
side. Choose the bit rate (`--kbps`) below the link's goodput:

| Preset | Comfortable video bit rate |
|---|---|
| robust | up to ~2000 kb/s (640×360 at 30 fps looks good) |
| balanced | up to ~4500 kb/s (720p) |
| fast | up to ~10000 kb/s (1080p, at short range and on a fast computer) |

A lost frame on the light link removes part of a video frame. The picture shows a grey or smeared patch until the
next key frame repairs it, at most a second later.

## Any UDP application (tunnel)

The tunnel forwards UDP datagrams from a local port, through the light, to a UDP port on the far computer.
Anything that streams over UDP can use it:

```bash
python3 -m ofdm_vlc tunnel --listen 5600 --forward 5601      # see `tunnel --help`
```

Default ports: video 5600 → 5601, audio 5602 → 5603. A program on the sending computer sends UDP to
`127.0.0.1:5600`, and a program on the receiving computer listens on port 5601.
