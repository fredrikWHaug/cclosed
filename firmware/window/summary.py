"""Per-channel summary of an event capture. Works in any FB128 mode.

    python summary.py data/window1.bin [RATE_HZ]        rate defaults to 20000

Prints delivery (events, lost, kbit/s) and per channel: events/s, trough percentiles, the share of windows with a
>1 mV one-sample jump (a sign of steps in the raw signal, e.g. a loose wire), and the share of intervals on the
10.5 ms SYNC grid (only meaningful in SYNC mode).
"""
import sys
import numpy as np
from formats import read_log, is_raw, events

path = sys.argv[1]
rate = int(sys.argv[2]) if len(sys.argv) > 2 else 20000

recs = read_log(path)
ev = [e for _, p in recs if not is_raw(p) for e in events(p)]
if not ev:
    raise SystemExit(f"no events in {path}")
wall = [t for t, _ in recs]
dur = wall[-1] - wall[0]
seq = np.array([e[0] for e in ev])
lost = int(((np.diff(seq.astype(int)) % 65536) - 1).sum())
kbps = sum(len(p) for _, p in recs) * 8 / dur / 1000
print(f"{path}: {len(recs)} packets, {len(ev)} events in {dur:.1f} s ({len(ev) / dur:.1f}/s), lost {lost}, {kbps:.0f} kbit/s")

print(f"  {'ch':>3} {'events/s':>9} {'trough p10 / p50 / p90 (uV)':>29} {'jumps':>6} {'on grid':>8}")
for c in sorted({e[1] for e in ev}):
    mine = [e for e in ev if e[1] == c]
    w = np.array([e[4] - e[4][:5].mean() for e in mine])     # baseline-subtracted windows
    trough = w[:, mine[0][2]]
    jumps = np.mean(np.abs(np.diff(w, axis=1)).max(1) > 1000)
    gaps = np.diff(np.sort([e[3] for e in mine])) / rate * 1000
    grid = np.mean(np.abs(gaps - 10.5) < 0.5) if len(gaps) else 0.0
    p10, p50, p90 = np.percentile(trough, [10, 50, 90])
    print(f"  {c:>3} {len(mine) / dur:>9.1f} {p10:>9.0f} / {p50:>5.0f} / {p90:>5.0f}    {jumps:>6.0%} {grid:>8.0%}")
