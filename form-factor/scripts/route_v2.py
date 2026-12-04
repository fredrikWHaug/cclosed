"""form-factor v2: caps and SPI resistors at the Intan, module directly below it, length-matched SPI, then planes vias and the rest."""
import sys, math, heapq
import numpy as np
import pcbnew

SRC, DST = sys.argv[1:3]
mm, MM = pcbnew.ToMM, pcbnew.FromMM
P = lambda x, y: pcbnew.VECTOR2I(MM(x), MM(y))
CL, VD, VDR, MARGIN = 0.1, 0.5, 0.2, 0.01
G = 0.025
BX0, BY0, BX1, BY1 = 100.0, 100.0, 127.0, 129.2        # board outline
X0, Y0 = 100.6, 100.6
NX, NY = int(round((BX1 - 0.6 - X0) / G)) + 1, int(round((BY1 - 0.6 - Y0) / G)) + 1
GX = X0 + G * np.arange(NX)[None, :]
GY = Y0 + G * np.arange(NY)[:, None]
SPLIT = 117.9
PLANE = {"/GND": None, "/+3V3_A": (100.7, SPLIT - 0.6), "/+3V3_D": (SPLIT + 0.6, BY1 - 0.75)}   # allowed y-range of a via on In2 planes
WIDTH = {"/VBAT": 0.2}

b = pcbnew.LoadBoard(SRC)
xy = lambda o: (mm(o.GetPosition().x), mm(o.GetPosition().y))
b.FindFootprintByReference('R5').SetPosition(P(102.5, 107.0))   # out from between the electrode tracks so its GND pad can reach a via

# ---- placement: decoupling and series resistors stand upright in one row right under the Intan's bottom pins,
#      module centred under that row with its antenna end overhanging the (shorter) board's bottom edge
ROW_Y = 116.25
top_net = {"C20": ("/+3V3_A", 110.0), "C21": ("/+3V3_A", 111.0), "R3": ("/INTAN_CS", 113.0), "R1": ("/INTAN_SCLK", 114.0),
           "R2": ("/INTAN_MOSI", 115.0), "R4": ("/INTAN_MISO", 116.0), "C22": ("/ADC_REF", 117.5)}
for ref, (net, x) in top_net.items():
    fp = b.FindFootprintByReference(ref); fp.SetPosition(P(x, ROW_Y))
    for rot in (90, 270):
        fp.SetOrientationDegrees(rot)
        if min(fp.Pads(), key=lambda p: p.GetPosition().y).GetNetname() == net: break
    else: raise SystemExit(f"{ref}: no orientation puts {net} on top")
for ref, (x, y, rot) in {"U1": (113.0, BY1 - 2.6, 180), "C5": (119.6, 119.2, 0), "C4": (119.6, 120.4, 0), "J3": (122.6, 125.2, 0),
                         "U4": (104.0, 126.3, 0), "C32": (107.0, 125.2, 90), "C33": (107.0, 127.2, 90)}.items():
    fp = b.FindFootprintByReference(ref); fp.SetOrientationDegrees(rot); fp.SetPosition(P(x, y))
for d in [d for d in b.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts]: b.Remove(d)
r = pcbnew.PCB_SHAPE(b); r.SetShape(pcbnew.SHAPE_T_RECT); r.SetStart(P(BX0, BY0)); r.SetEnd(P(BX1, BY1)); r.SetLayer(pcbnew.Edge_Cuts); r.SetWidth(MM(0.1)); b.Add(r)
# (the inner planes are rebuilt for the new outline by zones.py, run after this script)
obs = {"F": [], "B": []}                                # (kind, params, net)
new_tracks, new_vias = [], []
all_vias = []
def add_seg(layer, net, x1, y1, x2, y2, w, new=True):
    if abs(x1 - x2) < 1e-6 and abs(y1 - y2) < 1e-6: return
    obs[layer].append(("seg", (x1, y1, x2, y2, w / 2), net))
    if new: new_tracks.append((layer, net, x1, y1, x2, y2, w))
def add_via(net, x, y, new=True):
    all_vias.append((x, y, net))
    for L in "FB": obs[L].append(("disc", (x, y, VD / 2), net))
    if new: new_vias.append((net, x, y))

pads = {}                                               # net -> [(ref, num, x, y, bbox, tht)]
for fp in b.GetFootprints():
    for p in fp.Pads():
        x, y = xy(p); net = p.GetNetname() or f"~{fp.GetReference()}-{p.GetNumber()}-{x:.2f}"
        bb = p.GetBoundingBox()
        box = (mm(bb.GetCenter().x), mm(bb.GetCenter().y), mm(bb.GetWidth()) / 2, mm(bb.GetHeight()) / 2)
        o = ("disc", (x, y, mm(p.GetSize().x) / 2), net) if p.GetShape() == pcbnew.PAD_SHAPE_CIRCLE else ("rect", box, net)
        tht = p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH
        for L, lid in (("F", pcbnew.F_Cu), ("B", pcbnew.B_Cu)):
            if p.IsOnLayer(lid): obs[L].append(o)
        pads.setdefault(net, []).append((fp.GetReference(), p.GetNumber(), x, y, box, tht))
for t in b.GetTracks():
    if t.Type() == pcbnew.PCB_VIA_T: add_via(t.GetNetname(), *xy(t), new=False)
    else:
        L = "F" if t.GetLayer() == pcbnew.F_Cu else "B"
        add_seg(L, t.GetNetname(), mm(t.GetStart().x), mm(t.GetStart().y), mm(t.GetEnd().x), mm(t.GetEnd().y), mm(t.GetWidth()), new=False)

def blocked(layer, net, half):
    """cells where a round shape of radius `half` on `net` would violate clearance on `layer`"""
    r0 = CL + half + MARGIN
    m = np.zeros((NY, NX), dtype=bool)
    for kind, prm, n in obs[layer]:
        if n == net: continue
        if kind == "disc":
            x, y, r = prm; R = r + r0; lo = (x - R, y - R); hi = (x + R, y + R)
        elif kind == "rect":
            x, y, hw, hh = prm; R = r0; lo = (x - hw - R, y - hh - R); hi = (x + hw + R, y + hh + R)
        else:
            x1, y1, x2, y2, r = prm; R = r + r0; lo = (min(x1, x2) - R, min(y1, y2) - R); hi = (max(x1, x2) + R, max(y1, y2) + R)
        i0, i1 = max(0, int((lo[0] - X0) / G)), min(NX, int((hi[0] - X0) / G) + 2)
        j0, j1 = max(0, int((lo[1] - Y0) / G)), min(NY, int((hi[1] - Y0) / G) + 2)
        if i0 >= i1 or j0 >= j1: continue
        sx, sy = GX[:, i0:i1], GY[j0:j1]
        if kind == "disc": m[j0:j1, i0:i1] |= (sx - x) ** 2 + (sy - y) ** 2 < R * R
        elif kind == "rect":
            dx = np.maximum(np.abs(sx - x) - hw, 0); dy = np.maximum(np.abs(sy - y) - hh, 0)
            m[j0:j1, i0:i1] |= dx * dx + dy * dy < R * R
        else:
            px, py = sx - x1, sy - y1; vx, vy = x2 - x1, y2 - y1
            t = np.clip((px * vx + py * vy) / (vx * vx + vy * vy), 0, 1)
            m[j0:j1, i0:i1] |= (px - t * vx) ** 2 + (py - t * vy) ** 2 < R * R
    return m
def via_mask(net):
    m = blocked("F", net, VD / 2) | blocked("B", net, VD / 2)
    e = int(round((0.75 - 0.6) / G)) + 1                 # via copper 0.5 mm from the board edge
    m[:e, :] = True; m[-e:, :] = True; m[:, :e] = True; m[:, -e:] = True
    for x, y, n in all_vias:                             # hole-to-hole spacing, same net included
        if n == net:
            i, j = int(round((x - X0) / G)), int(round((y - Y0) / G)); k = int(0.5 / G)
            m[max(0, j - k):j + k + 1, max(0, i - k):i + k + 1] |= (GX[:, max(0, i - k):i + k + 1] - x) ** 2 + (GY[max(0, j - k):j + k + 1] - y) ** 2 < 0.5 ** 2
    return m

DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
DLEN = [1, math.sqrt(2)] * 4
snap = lambda x, y: (int(round((x - X0) / G)), int(round((y - Y0) / G)))
unsnap = lambda i, j: (round(X0 + i * G, 4), round(Y0 + j * G, 4))
def astar(tm, vm, s, sl, t, tl, win=3.0, bend=2.0, via_cost=60.0):
    """tm: {layer: track mask}; vm: via mask or None (single layer). s,t grid cells; sl,tl: allowed layers at each end."""
    (sx, sy), (tx, ty) = s, t
    w = int(win / G)
    lx, hx, ly, hy = max(0, min(sx, tx) - w), min(NX - 1, max(sx, tx) + w), max(0, min(sy, ty) - w), min(NY - 1, max(sy, ty) + w)
    def h(x, y):
        dx, dy = abs(x - tx), abs(y - ty)
        return max(dx, dy) + 0.4142 * min(dx, dy)
    best, came, pq = {}, {}, []
    for l in sl:
        if not tm[l][sy, sx]:
            best[(sx, sy, l, -1)] = 0.0; heapq.heappush(pq, (h(sx, sy), 0.0, sx, sy, l, -1))
    while pq:
        f, g, x, y, l, d = heapq.heappop(pq)
        if best.get((x, y, l, d), 1e18) < g - 1e-9: continue
        if (x, y) == (tx, ty) and l in tl:
            path = [(x, y, l)]; k = (x, y, l, d)
            while k in came:
                k = came[k]; path.append(k[:3])
            return path[::-1]
        m = tm[l]
        for nd in range(8):
            turn = 0 if d < 0 else min((nd - d) % 8, (d - nd) % 8)
            if turn > 1: continue
            nx, ny = x + DIRS[nd][0], y + DIRS[nd][1]
            if nx < lx or nx > hx or ny < ly or ny > hy or m[ny, nx]: continue
            ng = g + DLEN[nd] + bend * turn; k = (nx, ny, l, nd)
            if ng < best.get(k, 1e18) - 1e-9:
                best[k] = ng; came[k] = (x, y, l, d); heapq.heappush(pq, (ng + h(nx, ny), ng, nx, ny, l, nd))
        if vm is not None and not vm[y, x]:
            ol = "B" if l == "F" else "F"
            if ol in tm and not tm[ol][y, x]:
                ng = g + via_cost; k = (x, y, ol, -1)
                if ng < best.get(k, 1e18) - 1e-9:
                    best[k] = ng; came[k] = (x, y, l, d); heapq.heappush(pq, (ng + h(x, y), ng, x, y, ol, -1))
    return None
def commit(net, path, a, c, w):
    """turn a cell path into segments and vias; a, c are the exact end coordinates"""
    runs, cur = [], [path[0]]
    for q in path[1:]:
        if q[2] != cur[-1][2]: runs.append(cur); add_via(net, *unsnap(q[0], q[1])); cur = [q]
        else: cur.append(q)
    runs.append(cur)
    for ri, run in enumerate(runs):
        pts = [unsnap(q[0], q[1]) for q in run]
        keep = [pts[0]]
        for k in range(1, len(pts) - 1):
            (xa, ya), (xb, yb), (xc, yc) = keep[-1], pts[k], pts[k + 1]
            if abs((xb - xa) * (yc - yb) - (yb - ya) * (xc - xb)) > 1e-9: keep.append(pts[k])
        if len(pts) > 1: keep.append(pts[-1])
        if ri == 0: keep = [a] + keep
        if ri == len(runs) - 1: keep = keep + [c]
        for (xa, ya), (xb, yb) in zip(keep, keep[1:]): add_seg(run[0][2], net, xa, ya, xb, yb, w)

def connect(net, a, al, c, cl, layers="FB", win=3.0):
    w = WIDTH.get(net, 0.1)
    tm = {L: blocked(L, net, w / 2) for L in layers}
    vm = via_mask(net) if len(layers) == 2 else None
    for wn in (win, 8.0, 40.0):
        path = astar(tm, vm, snap(*a), [l for l in al if l in layers], snap(*c), cl, win=wn)
        if path: commit(net, path, a, c, w); return True
    return False

fail = []
retry = []
def route_net(net, order=None):
    """connect the pads of a signal net as a tree, nearest unconnected pad to nearest connected point"""
    pl = pads[net]; done = [pl[0]]; todo = pl[1:]
    while todo:
        d, p, q = min(((math.hypot(p[2] - q[2], p[3] - q[3]), p, q) for p in todo for q in done), key=lambda v: v[0])
        ok = connect(net, (p[2], p[3]), "FB" if p[5] else "F", (q[2], q[3]), "FB" if q[5] else "F")
        print(net, p[0], p[1], "->", q[0], q[1], "ok" if ok else "FAIL", flush=True)
        if not ok: fail.append((net, p[0], p[1]))
        todo.remove(p); done.append(p)

def drop(net):
    """give every SMD pad of a plane net a via into its plane (reusing a nearby via of the same net when one is reachable)"""
    yr = PLANE[net]
    for ref, num, x, y, box, tht in sorted(pads[net], key=lambda p: (p[0], p[1])):
        if tht: continue
        tm = {"F": blocked("F", net, 0.05)}; vm = via_mask(net)
        own = [(vx, vy) for vx, vy, n in all_vias if n == net and math.hypot(vx - x, vy - y) < 1.6]
        cand = []
        R = int(1.8 / G); ci, cj = snap(x, y)
        for dj in range(-R, R + 1, 2):
            for di in range(-R, R + 1, 2):
                i, j = ci + di, cj + dj
                if not (0 <= i < NX and 0 <= j < NY) or vm[j, i] or tm["F"][j, i]: continue
                vx, vy = unsnap(i, j)
                if yr and not (yr[0] <= vy <= yr[1]): continue
                ex, ey = abs(vx - box[0]) - box[2], abs(vy - box[1]) - box[3]      # keep the via barrel off the pad itself
                if max(ex, ey) < VD / 2 + 0.1: continue
                cand.append((math.hypot(vx - x, vy - y), vx, vy))
        cand.sort()
        ok = False
        for vx, vy in sorted(own, key=lambda v: math.hypot(v[0] - x, v[1] - y)):
            path = astar(tm, None, snap(x, y), "F", snap(vx, vy), "F", win=1.0)
            if path: commit(net, path, (x, y), (vx, vy), 0.1); ok = "shared"; break
        if not ok:
            for d, vx, vy in cand[:60]:
                path = astar(tm, None, snap(x, y), "F", snap(vx, vy), "F", win=1.0)
                if path: commit(net, path, (x, y), (vx, vy), 0.1); add_via(net, vx, vy); ok = "via"; break
        print(net, ref, num, ok or "retry later", flush=True)
        if not ok: retry.append((net, ref, num, x, y))

def pad_xy(ref, num):
    fp = b.FindFootprintByReference(ref)
    return next(xy(p) for p in fp.Pads() if p.GetNumber() == num)
def plen(path): return sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(path, path[1:])) * G
def trial(net, pts):
    """F.Cu-only route through waypoints; earlier legs count as foreign copper so a detour keeps its own spacing. Returns (length, legs) or None."""
    legs, tmp = [], []
    try:
        for a, c in zip(pts, pts[1:]):
            tm = {"F": blocked("F", net, 0.05)}
            path = astar(tm, None, snap(*a), "F", snap(*c), "F", win=2.0)
            if not path: return None
            legs.append((path, a, c))
            keep = path[:-int(0.4 / G)]                    # leave the joint itself open for the next leg
            for p, q in zip(keep[::4], keep[4::4]):
                o = ("seg", (*unsnap(p[0], p[1]), *unsnap(q[0], q[1]), 0.05), "~tmp"); obs["F"].append(o); tmp.append(o)
        return sum(plen(l[0]) for l in legs), legs
    finally:
        for o in tmp: obs["F"].remove(o)
def commit_legs(net, legs):
    for path, a, c in legs: commit(net, path, a, c, 0.1)

# Intan pin -> its part, straight down (all four SPI stubs identical), and the two supply pins straight onto their caps
for net, pin, ref in (("/INTAN_CS", "N8", "R3"), ("/INTAN_SCLK", "N10", "R1"), ("/INTAN_MOSI", "N12", "R2"), ("/INTAN_MISO", "N14", "R4"),
                      ("/ADC_REF", "N17", "C22"), ("/+3V3_A", "N2", "C20"), ("/+3V3_A", "N4", "C21")):
    fp = b.FindFootprintByReference(ref); top = min(fp.Pads(), key=lambda p: p.GetPosition().y)
    ok = connect(net, pad_xy("U2", pin), "F", xy(top), "F", layers="F")
    print(net, pin, "->", ref, "ok" if ok else "FAIL", flush=True)
    if not ok: fail.append((net, pin, ref))
# resistor -> module, F.Cu only; SCK and MOSI go direct, CS and MISO take a detour beside the module tuned to the same length
spi = {"/NRF_SCK": ("R1", "B2"), "/NRF_MOSI": ("R2", "E2"), "/NRF_CS": ("R3", "B6"), "/NRF_MISO": ("R4", "B5")}
def ends(net):
    ref, mpad = spi[net]; fp = b.FindFootprintByReference(ref)
    return xy(max(fp.Pads(), key=lambda p: p.GetPosition().y)), pad_xy("U1", mpad)
BARREL = 1.45                                           # F.Cu to B.Cu through the board, counted as track length
def trial_l(net, pts, layer, win=2.0):
    """single-layer route through waypoints; earlier legs count as foreign copper. Returns (length, legs) or None."""
    legs, tmp = [], []
    try:
        for a, c in zip(pts, pts[1:]):
            path = astar({layer: blocked(layer, net, 0.05)}, None, snap(*a), layer, snap(*c), layer, win=win)
            if not path: return None
            legs.append((path, a, c))
            keep = path[:-int(0.4 / G)]
            for p, q in zip(keep[::4], keep[4::4]):
                o = ("seg", (*unsnap(p[0], p[1]), *unsnap(q[0], q[1]), 0.05), "~tmp"); obs[layer].append(o); tmp.append(o)
        return sum(plen(l[0]) for l in legs), legs
    finally:
        for o in tmp: obs[layer].remove(o)
def tune(net, a, c, layer, target, cands):
    best = trial_l(net, [a, c], layer)
    for w in cands:
        if best and abs(best[0] - target) < 0.08: break
        r = trial_l(net, [a, w, c], layer)
        if r and (best is None or abs(r[0] - target) < abs(best[0] - target)): best = r
    return best
# The module's pinout forces crossings: CS, MISO and SCK all land in column B, MOSI in column E.
# SCK and MOSI stay on F.Cu with no vias; CS and MISO drop to B.Cu right at their resistor and come back up beside their pad.
VIA_Y = 117.6
via2 = {"/NRF_CS": (115.7, 121.25), "/NRF_MISO": (116.6, 123.05)}
for net, v2 in via2.items():
    a, c = ends(net); add_via(net, a[0], VIA_Y); add_via(net, *v2)
    add_seg("F", net, *a, a[0], VIA_Y, 0.1); add_seg("F", net, *v2, *c, 0.1)
chan = [(x, y) for y in (117.6, 119.3, 120.35, 121.25, 122.15, 123.05, 123.95, 124.85, 125.75) for x in (112.1, 113.0, 113.9, 114.8, 115.7, 116.6, 117.6)]
spi_len = {}
a, c = ends("/NRF_SCK"); r = trial_l("/NRF_SCK", [a, c], "F")        # SCK has the longest unavoidable path: it sets the length
for path, p, q in r[1]: commit("/NRF_SCK", path, p, q, 0.1)
spi_len["/NRF_SCK"] = r[0]
a, c = ends("/NRF_MOSI"); r = tune("/NRF_MOSI", a, c, "F", spi_len["/NRF_SCK"], chan)
for path, p, q in r[1]: commit("/NRF_MOSI", path, p, q, 0.1)
spi_len["/NRF_MOSI"] = r[0]
# MOSI could not be shortened to SCK's length, so take SCK out again and lengthen it to MOSI's
def ripup(net):
    for L in "FB": obs[L][:] = [o for o in obs[L] if not (o[2] == net and o[0] == "seg")]
    new_tracks[:] = [t for t in new_tracks if t[1] != net]
if spi_len["/NRF_MOSI"] - spi_len["/NRF_SCK"] > 0.15:
    ripup("/NRF_SCK"); a, c = ends("/NRF_SCK")
    fine = [(x / 10, y / 10) for y in range(1173, 1262, 3) for x in range(1120, 1182, 3)]
    r = tune("/NRF_SCK", a, c, "F", spi_len["/NRF_MOSI"], chan + fine)
    for path, p, q in r[1]: commit("/NRF_SCK", path, p, q, 0.1)
    spi_len["/NRF_SCK"] = r[0]
target = max(spi_len.values())
grid = [(x / 10, y / 10) for y in range(1180, 1262, 3) for x in range(1095, 1190, 3)]
for net, v2 in via2.items():
    a, c = ends(net); v1 = (a[0], VIA_Y)
    fixed = (VIA_Y - a[1]) + math.hypot(v2[0] - c[0], v2[1] - c[1]) + 2 * BARREL
    side = sorted(grid, key=lambda w: (w[0] if net == "/NRF_CS" else -w[0]))      # CS detours to the left, MISO to the right
    r = tune(net, v1, v2, "B", target - fixed, side)
    if not r: fail.append((net, "B run")); print(net, "FAIL"); continue
    for path, p, q in r[1]: commit(net, path, p, q, 0.1)
    spi_len[net] = r[0] + fixed
print("SPI nrf-side lengths incl. via barrels:", {k: round(v, 2) for k, v in spi_len.items()}, flush=True)
first = list(spi) + ["/INTAN_CS", "/INTAN_SCLK", "/INTAN_MOSI", "/INTAN_MISO", "/ADC_REF"]
for n in ("/+3V3_A", "/+3V3_D", "/GND"): drop(n)
for net, ref, num, x, y in retry:                      # pads with no room for their own via: join the nearest copper of the same net
    tgt = [(math.hypot(q[2] - x, q[3] - y), q[2], q[3], "F") for q in pads[net] if (q[0], q[1]) != (ref, num) and not any(r[1:3] == (q[0], q[1]) for r in retry)]
    tgt += [(math.hypot(vx - x, vy - y), vx, vy, "FB") for vx, vy, n in all_vias if n == net]
    ok = False
    for d, tx, ty, tl in sorted(tgt)[:4]:
        if connect(net, (x, y), "F", (tx, ty), tl): ok = True; break
    print(net, ref, num, "joined" if ok else "FAIL", flush=True)
    if not ok: fail.append((net, ref, num))
rest = [n for n in pads if n.startswith("/") and "ELEC" not in n.replace("REF_ELEC", "") and n not in PLANE and n not in first]
for n in sorted(rest, key=lambda n: sum(math.hypot(p[2] - pads[n][0][2], p[3] - pads[n][0][3]) for p in pads[n])): route_net(n)
print("FAILED:", fail)

for layer, net, x1, y1, x2, y2, w in new_tracks:
    t = pcbnew.PCB_TRACK(b); t.SetStart(P(x1, y1)); t.SetEnd(P(x2, y2)); t.SetWidth(MM(w))
    t.SetLayer(pcbnew.F_Cu if layer == "F" else pcbnew.B_Cu); t.SetNet(b.FindNet(net)); b.Add(t)
for net, x, y in new_vias:
    v = pcbnew.PCB_VIA(b); v.SetPosition(P(x, y)); v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu); v.SetDrill(MM(VDR)); v.SetWidth(pcbnew.F_Cu, MM(VD)); v.SetNet(b.FindNet(net)); b.Add(v)
for z in b.Zones(): z.SetLocalClearance(MM(0.1))
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
b.Save(DST)
print("new tracks", len(new_tracks), "new vias", len(new_vias))
L = {}
for layer, net, x1, y1, x2, y2, w in new_tracks: L[net] = L.get(net, 0) + math.hypot(x2 - x1, y2 - y1)
for a, c in (("SCLK", "SCK"), ("MOSI", "MOSI"), ("MISO", "MISO"), ("CS", "CS")):
    print(f"{a:5s} intan side {L.get('/INTAN_' + a, 0):5.2f}  nrf side {L.get('/NRF_' + c, 0):5.2f}  total {L.get('/INTAN_' + a, 0) + L.get('/NRF_' + c, 0):5.2f} mm")
