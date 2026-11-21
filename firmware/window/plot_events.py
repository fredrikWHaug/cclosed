"""Figure of an event capture: the spike windows per channel and the time between consecutive spikes.

    python plot_events.py data/window1.bin [RATE_HZ]       rate defaults to 20000

Saves data/<name>_events.png. With the FB128 in SYNC, intervals pile up at 10.50 ms; a pile at 21 ms means every other
spike was missed.
"""
import sys
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from formats import read_log, is_raw, events

path = Path(sys.argv[1])
rate = int(sys.argv[2]) if len(sys.argv) > 2 else 20000

ev = [e for _, p in read_log(path) if not is_raw(p) for e in events(p)]
chans = sorted({e[1] for e in ev})
fig, axes = plt.subplots(len(chans), 2, figsize=(11, 2.3 * len(chans)), squeeze=False,
                         gridspec_kw={"width_ratios": [1, 1.4]})
for row, c in enumerate(chans):
    mine = [e for e in ev if e[1] == c]
    pre = mine[0][2]
    # windows are raw samples, so each sits on its own slow baseline; subtract the mean of the first 5 samples to overlay them
    wins = [e[4] - e[4][:5].mean() for e in mine]
    t_ms = (np.arange(len(mine[0][4])) - pre) / rate * 1000
    for w in wins[:300]:
        axes[row, 0].plot(t_ms, w, color=f"C{c}", alpha=0.06, lw=0.6)
    axes[row, 0].plot(t_ms, np.mean(wins, axis=0), color="k", lw=1.5)
    axes[row, 0].set_ylabel(f"in{c} (uV)")
    axes[row, 0].set_title(f"{len(mine)} windows", fontsize=9)

    idx = np.sort(np.array([e[3] for e in mine], dtype=np.int64))
    gaps = np.diff(idx) / rate * 1000
    axes[row, 1].hist(gaps[gaps < 60], bins=np.arange(0, 60, 0.25), color=f"C{c}")
    axes[row, 1].axvline(10.50, color="k", lw=0.8, ls="--")
    axes[row, 1].set_title(f"{np.mean(np.abs(gaps - 10.5) < 0.5):.0%} of intervals at 10.5 ms", fontsize=9)
axes[-1, 0].set_xlabel("ms around trough (baseline subtracted)")
axes[-1, 1].set_xlabel("time to next spike (ms); dashed = SYNC period")
fig.suptitle(f"{path.name}: {len(ev)} events, {len(chans)} channels")
fig.tight_layout()
out = path.with_name(path.stem + "_events.png")
fig.savefig(out, dpi=120)
print(f"saved {out}")
