"""Post-process the ofdm_vlc LTspice results in sim/results/ into plots (sim/plots/) and the numbers
quoted in docs/design_notes.md. Run from sim/:  python3 tools/make_report.py"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from rawread import read_raw, margins

R = 'results/'; P = 'plots/'
os.makedirs(P, exist_ok=True)
db = lambda v: 20 * np.log10(np.abs(v))
def cross(f, mag, level, falling=True):
    """Log-interpolated frequency where |mag| first crosses level (falling or rising)."""
    m = np.abs(mag)
    idx = np.where((m[:-1] >= level) & (m[1:] < level))[0] if falling else np.where((m[:-1] < level) & (m[1:] >= level))[0]
    i = idx[0]; a, b = np.log10(m[i]), np.log10(m[i + 1]); w = (np.log10(level) - a) / (b - a)
    return 10 ** (np.log10(f[i]) + w * (np.log10(f[i + 1]) - np.log10(f[i])))
out = []
def say(s=''):
    print(s); out.append(s)

# ---------------------------------------------------------------- LED driver
say('## LED driver')
names, d, f, steps = read_raw(R + 'led_driver_ac.raw')
corners = ['VBUS 4.6 V, VF max', 'VBUS 5.0 V, VF typ', 'VBUS 5.25 V, VF low']
plt.figure(figsize=(8, 4.5))
for k, s in enumerate(steps):
    h = d['i(vsense)'][s]; g0 = np.abs(h[np.argmin(abs(f[s] - 1e5))])
    hn = h / g0
    f3 = cross(f[s], hn, 1 / np.sqrt(2))
    a5 = db(hn[np.argmin(abs(f[s] - 5e6))])
    say(f'- AC {corners[k]}: DC gain {g0:.1f} A/A, -3 dB at {f3/1e6:.2f} MHz, {a5:.2f} dB at 5 MHz, peak {db(hn).max():.2f} dB')
    plt.semilogx(f[s], db(hn), label=corners[k])
plt.axvline(5e6, color='k', ls=':', lw=1); plt.axhline(-3, color='k', ls=':', lw=1)
plt.ylim(-30, 3); plt.xlim(1e4, 1e8); plt.grid(True, which='both', alpha=.3)
plt.xlabel('Frequency (Hz)'); plt.ylabel('I_LED / I_DAC (dB, normalised)')
plt.title('TX: DAC current to total LED current (incl. 7 MHz LC recon filter)'); plt.legend()
plt.tight_layout(); plt.savefig(P + 'led_driver_ac.png', dpi=130); plt.close()

names, d, f, steps = read_raw(R + 'led_driver_loop.raw')
labels = [(lv, c) for lv in ('code 0 (2 mA/LED)', 'bias (30 mA/LED)', 'full scale (55 mA/LED)')
          for c in ('VBUS 4.6 V, VF max', 'VBUS 5.25 V, VF low')]
fig, ax = plt.subplots(2, 1, figsize=(8, 6), sharex=True)
pms = []
for k, s in enumerate(steps):
    T = -d['v(fb)'][s] / d['v(ninv)'][s]; fc, pm, gm = margins(f[s], T); pms.append(pm)
    say(f'- Loop {labels[k][0]}, {labels[k][1]}: crossover {fc/1e6:.1f} MHz, PM {pm:.1f} deg, GM {gm:.1f} dB' if gm else
        f'- Loop {labels[k][0]}, {labels[k][1]}: crossover {fc/1e6:.1f} MHz, PM {pm:.1f} deg')
    ax[0].semilogx(f[s], db(T), label=f'{labels[k][0]}, {labels[k][1]}')
    ax[1].semilogx(f[s], np.unwrap(np.angle(T)) * 180 / np.pi)
ax[0].axhline(0, color='k', lw=1); ax[0].set_ylabel('|T| (dB)'); ax[0].legend(fontsize=7); ax[0].grid(True, which='both', alpha=.3)
ax[1].axhline(-180, color='k', lw=1); ax[1].set_ylabel('phase T (deg)'); ax[1].set_xlabel('Frequency (Hz)'); ax[1].grid(True, which='both', alpha=.3)
ax[0].set_title(f'TX V-to-I loop gain (min PM {min(pms):.0f} deg)')
plt.tight_layout(); plt.savefig(P + 'led_driver_loop.png', dpi=130); plt.close()

names, d, x, steps = read_raw(R + 'led_driver_dc.raw')
fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
for k, s in enumerate(steps):
    idac = x[s] * 1e3
    il = d['i(d1)'][s] * 1e3
    pq = (d['v(col1)'][s] - d['v(em1)'][s]) * d['ic(q1)'][s] * 1e3
    vce = d['v(col1)'][s] - d['v(em1)'][s]
    ib = np.argmin(abs(x[s] - 2.53e-3)); ifs = np.argmin(abs(x[s] - 4.79e-3))
    say(f'- DC {corners[k]}: per-LED {il[0]:.1f} mA at code 0, {il[ib]:.1f} mA at bias, {il[ifs]:.1f} mA at full scale; '
        f'Vce min {vce[:ifs+1].min():.2f} V; P_Q {pq[ib]:.0f} mW at bias, {pq[:ifs+1].max():.0f} mW max')
    ax[0].plot(idac, il, label=corners[k]); ax[1].plot(idac, pq, label=corners[k])
for a_ in ax:
    a_.axvline(2.53, color='k', ls=':', lw=1); a_.axvline(4.79, color='k', ls='--', lw=1); a_.grid(alpha=.3); a_.set_xlabel('DAC IOUTA (mA)')
ax[0].axhline(60, color='r', lw=1); ax[0].set_ylabel('Current per LED (mA)'); ax[0].legend(fontsize=8)
ax[1].axhline(150, color='r', lw=1); ax[1].set_ylabel('MMBT2222A dissipation (mW, each)')
ax[0].set_title('Per-LED current (dotted = bias, dashed = full scale)'); ax[1].set_title('Transistor dissipation (limit 150 mW)')
plt.tight_layout(); plt.savefig(P + 'led_driver_dc.png', dpi=130); plt.close()

names, d, t, steps = read_raw(R + 'led_driver_tran.raw')
plt.figure(figsize=(8, 4))
for k, s in enumerate(steps):
    i = d['i(vsense)'][s] / 4 * 1e3
    say(f'- Step 0 -> full scale, {["VBUS 4.6 V, VF max", "VBUS 5.25 V, VF low"][k]}: peak {i.max():.1f} mA per LED, final {i[np.argmin(abs(t[s]-1.95e-6))]:.1f} mA')
    plt.plot(t[s] * 1e6, i, label=["VBUS 4.6 V, VF max", "VBUS 5.25 V, VF low"][k])
plt.axhline(60, color='r', lw=1); plt.xlim(0.8, 3.2); plt.grid(alpha=.3)
plt.xlabel('Time (us)'); plt.ylabel('Current per LED (mA)'); plt.title('TX worst-case code step 0 -> full scale -> 0'); plt.legend()
plt.tight_layout(); plt.savefig(P + 'led_driver_step.png', dpi=130); plt.close()

# ---------------------------------------------------------------- RX
say(); say('## RX chain')
cpds = ['25 pF', '30 pF', '40 pF']
names, d, f, steps = read_raw(R + 'rx_tia_loop.raw')
fig, ax = plt.subplots(2, 1, figsize=(8, 6), sharex=True)
for k, s in enumerate(steps):
    T = -d['v(s)'][s] / d['v(ninv)'][s]; fc, pm, gm = margins(f[s], T)
    say(f'- TIA loop, C_PD {cpds[k]}: crossover {fc/1e6:.1f} MHz, PM {pm:.1f} deg' + (f', GM {gm:.1f} dB' if gm else ''))
    ax[0].semilogx(f[s], db(T), label=f'C_PD {cpds[k]}'); ax[1].semilogx(f[s], np.unwrap(np.angle(T)) * 180 / np.pi)
ax[0].axhline(0, color='k', lw=1); ax[0].legend(); ax[0].grid(True, which='both', alpha=.3); ax[0].set_ylabel('|T| (dB)')
ax[1].axhline(-180, color='k', lw=1); ax[1].grid(True, which='both', alpha=.3); ax[1].set_ylabel('phase T (deg)'); ax[1].set_xlabel('Frequency (Hz)')
ax[0].set_title('TIA loop gain (Rf 4.7k, Cf 10p+22p series = 6.9 pF)')
plt.tight_layout(); plt.savefig(P + 'tia_loop.png', dpi=130); plt.close()

names, d, f, steps = read_raw(R + 'rx_ac.raw')
fig, ax = plt.subplots(figsize=(8, 4.5))
for k, s in enumerate(steps):
    zt = d['v(tiao)'][s]; zc = d['v(ain)'][s]
    i2 = np.argmin(abs(f[s] - 2e5))
    zt0, zc0 = abs(zt[i2]), abs(zc[i2])
    tf3 = cross(f[s][i2:], zt[i2:], zt0 / np.sqrt(2))
    cf3 = cross(f[s][i2:], zc[i2:], zc0 / np.sqrt(2))
    chp = cross(f[s][:i2 + 1], zc[:i2 + 1], zc0 / np.sqrt(2), falling=False)
    say(f'- AC C_PD {cpds[k]}: TIA {zt0:.0f} ohm, -3 dB {tf3/1e6:.2f} MHz, peak {db(zt/zt0).max():.2f} dB | '
        f'chain {zc0/1e3:.0f} kohm ({db(zc0):.1f} dBohm), passband {chp/1e3:.1f} kHz .. {cf3/1e6:.2f} MHz, '
        f'{db(zc[np.argmin(abs(f[s]-5e6))]/zc0):.2f} dB at 5 MHz, peak {db(zc/zc0).max():.2f} dB')
    ax.semilogx(f[s], db(zt / zt0), '--', label=f'TIA output, C_PD {cpds[k]}')
    ax.semilogx(f[s], db(zc / zc0), label=f'ADC input, C_PD {cpds[k]}')
ax.axvline(5e6, color='k', ls=':', lw=1); ax.axhline(-3, color='k', ls=':', lw=1)
ax.set_ylim(-30, 3); ax.set_xlim(100, 1e8); ax.grid(True, which='both', alpha=.3); ax.legend(fontsize=7)
ax.set_xlabel('Frequency (Hz)'); ax.set_ylabel('Normalised transimpedance (dB)')
ax.set_title('RX: photocurrent to TIA output and to MS9280 AIN (374 kohm midband)')
plt.tight_layout(); plt.savefig(P + 'rx_ac.png', dpi=130); plt.close()

# noise
q = 1.602e-19
names, d, f, steps = read_raw(R + 'rx_noise.raw')
band = (40e3, 4.5e6)   # used OFDM band assumed: first subcarrier ~40 kHz, guard below 5 MHz Nyquist
I_amb = 4e-6           # ambient-light photocurrent (indoor, ~500 lux), adds shot noise
adc_vn = 0.354 / 10 ** (49 / 20)   # MS9280 49 dB SNR in 1 Vpp mode -> V rms over Nyquist
fig, ax = plt.subplots(figsize=(8, 4.5))
noise_rms = {}
for k, s in enumerate(steps):
    ff = np.real(f[s]); inz = np.abs(d['inoise'][s]); onz = np.abs(d['v(onoise)'][s])
    m = (ff >= band[0]) & (ff <= band[1])
    i_circ = np.sqrt(np.trapz(inz[m] ** 2, ff[m]))
    i_shot = np.sqrt(2 * q * I_amb * (band[1] - band[0]))
    v_out = np.sqrt(np.trapz(onz[m] ** 2, ff[m]))
    zmid = np.abs(onz[m] / inz[m]).mean()
    i_adc = adc_vn * np.sqrt((band[1] - band[0]) / 5e6) / zmid
    i_tot = np.sqrt(i_circ ** 2 + i_shot ** 2 + i_adc ** 2)
    noise_rms[cpds[k]] = i_tot
    say(f'- Noise C_PD {cpds[k]} ({band[0]/1e3:.0f} kHz..{band[1]/1e6:.1f} MHz): circuit {i_circ*1e9:.2f} nA rms '
        f'(spot {inz[np.argmin(abs(ff-1e6))]*1e12:.2f} pA/rtHz @1 MHz, {inz[np.argmin(abs(ff-4e6))]*1e12:.2f} @4 MHz), '
        f'ambient shot {i_shot*1e9:.2f} nA, ADC {i_adc*1e9:.2f} nA -> total {i_tot*1e9:.2f} nA rms input-referred; '
        f'circuit noise at AIN {v_out*1e3:.2f} mV rms vs ADC {adc_vn*1e3:.2f} mV rms')
    ax.loglog(ff, inz * 1e12, label=f'circuit, C_PD {cpds[k]}')
ax.axhline(np.sqrt(2 * q * I_amb) * 1e12, color='gray', ls='--', label='ambient shot noise (4 uA)')
ax.axvspan(*band, color='g', alpha=.07, label='OFDM band')
ax.set_xlim(1e3, 5e7); ax.set_ylim(0.5, 100); ax.grid(True, which='both', alpha=.3); ax.legend(fontsize=8)
ax.set_xlabel('Frequency (Hz)'); ax.set_ylabel('Input-referred noise (pA/rtHz)'); ax.set_title('RX input-referred current noise')
plt.tight_layout(); plt.savefig(P + 'rx_noise.png', dpi=130); plt.close()

# large signal
names, d, t, steps = read_raw(R + 'rx_tran.raw')
mm = (t > 1.005e-3)
say(f'- Large signal: 1.2 uA peak at 1 MHz on 4 uA ambient -> AIN {d["v(ain)"][mm].min():.3f}..{d["v(ain)"][mm].max():.3f} V '
    f'(ADC span 1.15..2.15 V); TIA output {d["v(tiao)"][mm].mean():.3f} V DC')
plt.figure(figsize=(8, 4))
plt.plot(t * 1e6, d['v(ain)'], label='ADC AIN'); plt.plot(t * 1e6, d['v(g2o)'], label='stage 2 out', alpha=.7)
plt.axhline(1.15, color='r', lw=1); plt.axhline(2.15, color='r', lw=1)
plt.xlim(998, 1006); plt.grid(alpha=.3); plt.legend(); plt.xlabel('Time (us)'); plt.ylabel('V')
plt.title('RX: 1.2 uA-peak 1 MHz tone fills the 1 Vpp ADC span (red = ADC limits)')
plt.tight_layout(); plt.savefig(P + 'rx_tran.png', dpi=130); plt.close()

# link budget with the simulated noise
say(); say('## SNR vs distance (C_PD 30 pF, simulated noise + ambient shot + ADC)')
I_dc_17 = 156e-9     # received DC photocurrent at 1.7 m (docs/design_notes.md, Issue B)
for dist in (0.8, 1.0, 1.2, 1.5, 1.7, 2.0, 2.5, 3.0):
    i_sig = I_dc_17 * (1.7 / dist) ** 2 / 3     # OFDM rms ~ bias/3
    snr = 20 * np.log10(i_sig / noise_rms['30 pF'])
    say(f'- {dist:.1f} m: signal {i_sig*1e9:6.1f} nA rms, SNR {snr:5.1f} dB')
open(P + 'summary.txt', 'w').write('\n'.join(out) + '\n')
