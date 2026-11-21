"""Quick quality check of a raw-stream capture from log_stream.py.

    python quality.py data/mark_the_goat.bin [N_CH] [RATE]      (defaults: 4 channels, 20000 S/s per channel)

Prints data delivery and, per channel, noise and spikes; saves data/<name>_quality.png.
"""
import struct, sys
from pathlib import Path
import numpy as np
from scipy.signal import butter, sosfiltfilt
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

path = Path(sys.argv[1])
N_CH = int(sys.argv[2]) if len(sys.argv) > 2 else 4
RATE = int(sys.argv[3]) if len(sys.argv) > 3 else 20000
UV_PER_CODE = 0.195
SYNC_HZ = 95.2                     # FB128 SYNC mode: one spike every 10.50 ms

# --- read packets: wall time f64 | length u16 | payload (seq u16, then u16 samples) ---
raw = path.read_bytes()
times, seqs, payloads, i = [], [], [], 0
while i + 10 <= len(raw):
    t, n = struct.unpack_from("<dH", raw, i)
    p = raw[i + 10:i + 10 + n]
    i += 10 + n
    times.append(t); seqs.append(struct.unpack_from("<H", p)[0]); payloads.append(p[2:])
duration = times[-1] - times[0]

# split into gap-free segments: the packet counter must go up by exactly one
segments, cur = [], [payloads[0]]
for prev, s, p in zip(seqs, seqs[1:], payloads[1:]):
    if s == (prev + 1) & 0xFFFF:
        cur.append(p)
    else:
        segments.append(cur); cur = [p]
segments.append(cur)
# drop segments where a channel is stuck at one value (seen once, at the start of a capture)
stuck = [s for s in segments if np.frombuffer(b"".join(s), "<u2").reshape(-1, N_CH).std(0).min() < 1]
segments = [s for s in segments if s not in stuck]

per_pkt = len(payloads[0]) // 2
got = len(payloads) * per_pkt
offered = duration * N_CH * RATE
print(f"{path.name}: {len(payloads)} packets in {duration:.1f} s, {got * 2 * 8 / duration / 1000:.0f} kbit/s of samples")
print(f"delivered {got / offered:.0%} of the {N_CH} x {RATE} S/s offered; {len(segments)} gap-free segments, "
      f"median {np.median([len(s) for s in segments]) * per_pkt / N_CH / RATE * 1000:.0f} ms long"
      + (f"; dropped {len(stuck)} with a stuck channel" if stuck else ""))

# --- per channel: band-pass 300-4000 Hz inside each segment, robust noise, spikes ---
sos = butter(3, [300, 4000], "bandpass", fs=RATE, output="sos")
pre, post = int(0.0006 * RATE), int(0.0012 * RATE)
fig, axes = plt.subplots(N_CH, 2, figsize=(12, 2.2 * N_CH), gridspec_kw={"width_ratios": [3, 1]}, squeeze=False)
print(f"\n{'ch':>3} {'seconds':>8} {'noise uV':>9} {'spikes/s':>9} {'of SYNC':>8} {'trough uV':>10} {'SNR':>5}")
for ch in range(N_CH):
    filt = []
    for seg in segments:
        x = (np.frombuffer(b"".join(seg), "<u2").astype(float) - 32768) * UV_PER_CODE
        x = x[ch::N_CH]
        if len(x) > 0.05 * RATE:                      # skip scraps too short to filter
            filt.append(sosfiltfilt(sos, x))
    secs = sum(len(f) for f in filt) / RATE
    noise = np.median(np.abs(np.concatenate(filt))) / 0.6745
    waves = []
    for f in filt:                                   # 5 sigma troughs, 1 ms dead time
        idx = np.flatnonzero((f[1:] < -5 * noise) & (f[:-1] >= -5 * noise)) + 1
        last = -RATE
        for k in idx:
            if k - last < RATE // 1000 or k < pre or k + post + 4 >= len(f):
                continue
            k += np.argmin(f[k:k + 4])
            waves.append(f[k - pre:k + post]); last = k
    waves = np.array(waves)
    rate = len(waves) / secs
    trough = np.median(waves[:, pre]) if len(waves) else 0.0
    print(f"{ch:>3} {secs:>8.1f} {noise:>9.1f} {rate:>9.1f} {rate / SYNC_HZ:>8.0%} {trough:>10.0f} {abs(trough) / noise:>5.1f}")

    longest = max(filt, key=len)[: int(0.1 * RATE)]   # 100 ms of the longest segment
    axes[ch, 0].plot(np.arange(len(longest)) / RATE * 1000, longest, lw=0.7, color=f"C{ch}")
    axes[ch, 0].set_ylabel(f"in{ch} (uV)")
    tw = (np.arange(-pre, post)) / RATE * 1000
    for w in waves[:200]:
        axes[ch, 1].plot(tw, w, color=f"C{ch}", alpha=0.08, lw=0.6)
    if len(waves):
        axes[ch, 1].plot(tw, waves.mean(0), color="k", lw=1.5)
    axes[ch, 1].set_title(f"{len(waves)} spikes, SNR {abs(trough) / noise:.1f}", fontsize=9)
axes[-1, 0].set_xlabel("time (ms), 300-4000 Hz band-pass")
axes[-1, 1].set_xlabel("ms around trough")
fig.suptitle(f"{path.name}: {N_CH} ch x {RATE} S/s, delivered {got / offered:.0%}")
fig.tight_layout()
out = path.with_name(path.stem + "_quality.png")
fig.savefig(out, dpi=120)
print(f"\nsaved {out}")
