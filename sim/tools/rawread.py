"""Minimal LTspice .raw reader (binary or ascii, real or complex, stepped) for the ofdm_vlc sims."""
import numpy as np, re

def read_raw(path):
    data = open(path, 'rb').read()
    # LTspice writes UTF-16LE headers; detect
    enc = 'utf-16-le' if data[1:2] == b'\x00' else 'latin-1'
    marker_b = 'Binary:\n'.encode(enc); marker_a = 'Values:\n'.encode(enc)
    ib = data.find(marker_b); ia = data.find(marker_a)
    binary = ib >= 0
    hdr_end = (ib + len(marker_b)) if binary else (ia + len(marker_a))
    header = data[:hdr_end].decode(enc)
    nvars = int(re.search(r'No\. Variables:\s*(\d+)', header).group(1))
    npts = int(re.search(r'No\. Points:\s*(\d+)', header).group(1))
    flags = re.search(r'Flags:\s*(.*)', header).group(1)
    cplx = 'complex' in flags
    names = []
    vs = header.split('\nVariables:')[1].strip().splitlines()
    for line in vs[:nvars]:
        parts = line.split()
        names.append(parts[1])
    body = data[hdr_end:]
    if not binary:
        raise NotImplementedError('ascii raw not needed here')
    if cplx:
        arr = np.frombuffer(body, dtype=np.complex128, count=npts * nvars).reshape(npts, nvars)
    else:
        # time/freq is double, the rest float32 unless 'double' flag
        if 'double' in flags:
            arr = np.frombuffer(body, dtype=np.float64, count=npts * nvars).reshape(npts, nvars)
        else:
            rec = np.dtype([('x', np.float64)] + [(f'v{i}', np.float32) for i in range(1, nvars)])
            r = np.frombuffer(body, dtype=rec, count=npts)
            arr = np.column_stack([np.abs(r['x'])] + [r[f'v{i}'].astype(np.float64) for i in range(1, nvars)])
    d = {n.lower(): arr[:, i] for i, n in enumerate(names)}
    x = np.real(arr[:, 0]) if cplx else np.abs(arr[:, 0])
    mo = re.search(r'Offset:\s*([-+0-9.eE]+)', header)
    if mo and not cplx:
        x = x + float(mo.group(1))
    # split steps where the sweep variable restarts
    br = [0] + [i for i in range(1, len(x)) if x[i] < x[i - 1]] + [len(x)]
    steps = [slice(br[k], br[k + 1]) for k in range(len(br) - 1)]
    return names, d, x, steps

def margins(f, T):
    """Crossover frequency and phase margin of loop gain T (complex array)."""
    mag = np.abs(T); ph = np.unwrap(np.angle(T)) * 180 / np.pi
    idx = np.where((mag[:-1] >= 1) & (mag[1:] < 1))[0]
    if len(idx) == 0:
        return None, None, None
    i = idx[0]
    fr = np.interp(0, [np.log10(mag[i + 1]), np.log10(mag[i])][::-1], [f[i + 1], f[i]][::-1]) if False else \
        f[i] * (f[i + 1] / f[i]) ** (np.log10(mag[i]) / (np.log10(mag[i]) - np.log10(mag[i + 1])))
    phc = np.interp(np.log10(fr), np.log10(f[i:i + 2]), ph[i:i + 2])
    pm = 180 + phc
    # gain margin: |T| where phase crosses -180
    gidx = np.where((ph[:-1] > -180) & (ph[1:] <= -180))[0]
    gm = -20 * np.log10(mag[gidx[0]]) if len(gidx) else None
    return fr, pm, gm
