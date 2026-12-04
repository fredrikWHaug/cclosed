"""Electrode routing for form-factor: reuse intan_connect's BGA escape, then grid-route F.Cu / B.Cu only."""
import sys, math, heapq, random
import numpy as np
import pcbnew

OLD, SRC, DST = sys.argv[1:4]
MARGIN = float(sys.argv[4]) if len(sys.argv) > 4 else 0.01
mm, MM = pcbnew.ToMM, pcbnew.FromMM
P = lambda x, y: pcbnew.VECTOR2I(MM(x), MM(y))
TW, CL, VD, VDR = 0.1, 0.1, 0.5, 0.2
G = 0.025
X0, Y0, X1, Y1 = 100.6, 100.6, 126.4, 117.0            # routing window (0.5 edge clearance + half track)
NX, NY = int(round((X1 - X0) / G)) + 1, int(round((Y1 - Y0) / G)) + 1
GX = X0 + G * np.arange(NX)[None, :]
GY = Y0 + G * np.arange(NY)[:, None]

b = pcbnew.LoadBoard(SRC)
u2, j2 = b.FindFootprintByReference("U2"), b.FindFootprintByReference("J2")
upad = {p.GetNumber(): p for p in u2.Pads()}
jpad = {p.GetNumber(): p for p in j2.Pads() if p.GetNumber() != "MP"}
xy = lambda o: (mm(o.GetPosition().x), mm(o.GetPosition().y))

# ---- 1. pin swap: back/front neighbours trade nets so inner-ring pads land on the back row
pairs = [(4 + 2 * m, 5 + 2 * m) for m in range(7)] + [(36 + 2 * k, 37 + 2 * k) for k in range(8)]
for a, c in pairs:
    pa, pc = jpad[str(a)], jpad[str(c)]
    na, nc = pa.GetNet(), pc.GetNet()
    pa.SetNet(nc); pc.SetNet(na)
swapped = [(a, c, jpad[str(a)].GetNetname(), jpad[str(c)].GetNetname()) for a, c in pairs]

# ---- obstacle bookkeeping: per layer list of (kind, params, net)
obs = {"F": [], "B": []}
tracks, vias = [], []                                   # what we add: (layer, net, x1, y1, x2, y2), (net, x, y)
def add_seg(layer, net, x1, y1, x2, y2):
    if abs(x1 - x2) < 1e-6 and abs(y1 - y2) < 1e-6: return
    tracks.append((layer, net, x1, y1, x2, y2)); obs[layer].append(("seg", (x1, y1, x2, y2, TW / 2), net))
def add_via(net, x, y):
    vias.append((net, x, y))
    for L in "FB": obs[L].append(("disc", (x, y, VD / 2), net))
for fp in b.GetFootprints():
    for p in fp.Pads():
        x, y = xy(p); net = p.GetNetname() or f"~{fp.GetReference()}-{p.GetNumber()}"
        if p.GetShape() == pcbnew.PAD_SHAPE_CIRCLE:
            o = ("disc", (x, y, mm(p.GetSize().x) / 2), net)
        else:
            bb = p.GetBoundingBox()
            o = ("rect", (mm(bb.GetCenter().x), mm(bb.GetCenter().y), mm(bb.GetWidth()) / 2, mm(bb.GetHeight()) / 2), net)
        for L, lid in (("F", pcbnew.F_Cu), ("B", pcbnew.B_Cu)):
            if p.IsOnLayer(lid): obs[L].append(o)

def blocked(layer, net):
    r0 = CL + TW / 2 + MARGIN
    m = np.zeros((NY, NX), dtype=bool)
    for kind, prm, n in obs[layer]:
        if n == net: continue
        if kind == "disc":
            x, y, r = prm; R = r + r0
            i0, i1 = max(0, int((x - R - X0) / G)), min(NX, int((x + R - X0) / G) + 2)
            j0, j1 = max(0, int((y - R - Y0) / G)), min(NY, int((y + R - Y0) / G) + 2)
            if i0 >= i1 or j0 >= j1: continue
            m[j0:j1, i0:i1] |= (GX[:, i0:i1] - x) ** 2 + (GY[j0:j1] - y) ** 2 < R * R
        elif kind == "rect":
            x, y, hw, hh = prm; R = r0
            i0, i1 = max(0, int((x - hw - R - X0) / G)), min(NX, int((x + hw + R - X0) / G) + 2)
            j0, j1 = max(0, int((y - hh - R - Y0) / G)), min(NY, int((y + hh + R - Y0) / G) + 2)
            if i0 >= i1 or j0 >= j1: continue
            dx = np.maximum(np.abs(GX[:, i0:i1] - x) - hw, 0); dy = np.maximum(np.abs(GY[j0:j1] - y) - hh, 0)
            m[j0:j1, i0:i1] |= dx * dx + dy * dy < R * R
        else:
            x1, y1, x2, y2, r = prm; R = r + r0
            i0, i1 = max(0, int((min(x1, x2) - R - X0) / G)), min(NX, int((max(x1, x2) + R - X0) / G) + 2)
            j0, j1 = max(0, int((min(y1, y2) - R - Y0) / G)), min(NY, int((max(y1, y2) + R - Y0) / G) + 2)
            if i0 >= i1 or j0 >= j1: continue
            px, py = GX[:, i0:i1] - x1, GY[j0:j1] - y1
            vx, vy = x2 - x1, y2 - y1; L2 = vx * vx + vy * vy
            t = np.clip((px * vx + py * vy) / L2, 0, 1)
            m[j0:j1, i0:i1] |= (px - t * vx) ** 2 + (py - t * vy) ** 2 < R * R
    return m

DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
DLEN = [1, math.sqrt(2)] * 4
def astar(mask, s, t, bend=2.0):
    (sx, sy), (tx, ty) = s, t
    if mask[sy, sx] or mask[ty, tx]: return None
    def h(x, y):
        dx, dy = abs(x - tx), abs(y - ty)
        return max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy)
    best = {}; came = {}; pq = [(h(sx, sy), 0.0, sx, sy, -1)]
    best[(sx, sy, -1)] = 0.0
    while pq:
        f, g, x, y, d = heapq.heappop(pq)
        if best.get((x, y, d), 1e18) < g - 1e-9: continue
        if (x, y) == (tx, ty):
            path = [(x, y)]; k = (x, y, d)
            while k in came:
                k = came[k]; path.append((k[0], k[1]))
            return path[::-1]
        for nd in range(8):
            if d >= 0:
                turn = min((nd - d) % 8, (d - nd) % 8)
                if turn > 1: continue
            else: turn = 0
            ddx, ddy = DIRS[nd]; nx, ny = x + ddx, y + ddy
            if not (0 <= nx < NX and 0 <= ny < NY) or mask[ny, nx]: continue
            ng = g + DLEN[nd] + bend * turn
            k = (nx, ny, nd)
            if ng < best.get(k, 1e18) - 1e-9:
                best[k] = ng; came[k] = (x, y, d)
                heapq.heappush(pq, (ng + h(nx, ny), ng, nx, ny, nd))
    return None

snap = lambda x, y: (int(round((x - X0) / G)), int(round((y - Y0) / G)))
unsnap = lambda i, j: (round(X0 + i * G, 4), round(Y0 + j * G, 4))
def route(layer, net, a, c):
    m = blocked(layer, net)
    m[:int(round(((102.1 if layer == 'B' else 104.0) - Y0) / G)), :] = True   # no detours above the connector rows
    w = int(3.0 / G); (ax, ay), (bx, by) = snap(*a), snap(*c)                    # search window around the two ends
    m[:max(0, min(ay, by) - w), :] = True; m[max(ay, by) + w:, :] = True; m[:, :max(0, min(ax, bx) - w)] = True; m[:, max(ax, bx) + w:] = True
    path = astar(m, (ax, ay), (bx, by))
    if path is None:
        print("   leg", a, c, "start blocked" if m[ay, ax] else "", "end blocked" if m[by, bx] else "")
        for kind, prm, n in obs[layer]:
            if n != net and kind != "rect":
                for q in (a, c):
                    if kind == "disc": d = math.hypot(q[0] - prm[0], q[1] - prm[1]) - prm[2]
                    else:
                        x1, y1, x2, y2, r = prm; vx, vy = x2 - x1, y2 - y1
                        t = max(0, min(1, ((q[0] - x1) * vx + (q[1] - y1) * vy) / (vx * vx + vy * vy)))
                        d = math.hypot(q[0] - x1 - t * vx, q[1] - y1 - t * vy) - r
                    if d < 0.25: print("     near", q, kind, n, [round(v, 3) for v in prm], "gap", round(d, 3))
        return False
    pts = [unsnap(*q) for q in path]
    keep = [pts[0]]                                       # drop collinear points
    for k in range(1, len(pts) - 1):
        (xa, ya), (xb, yb), (xc, yc) = keep[-1], pts[k], pts[k + 1]
        if abs((xb - xa) * (yc - yb) - (yb - ya) * (xc - xb)) > 1e-9: keep.append(pts[k])
    keep.append(pts[-1])
    pts = [a] + keep + [c]
    for (xa, ya), (xb, yb) in zip(pts, pts[1:]): add_seg(layer, net, xa, ya, xb, yb)
    return True

# ---- 2. reuse the old board's escape: via + F stub for the 31 inner-ring pads
ob = pcbnew.LoadBoard(OLD)
ou = ob.FindFootprintByReference("U1")
ocx, ocy = xy(ou); ncx, ncy = xy(u2)
inner = [f"B{c}" for c in range(2, 17)] + [f"{r}2" for r in "CDEFGHJK"] + [f"{r}16" for r in "CDEFGHJK"]
opadnet = {p.GetNumber(): p.GetNetname() for p in ou.Pads()}
via_of = {}
for num in inner:
    onet, nnet = opadnet[num], upad[num].GetNetname()
    for t in ob.GetTracks():
        if t.GetNetname() != onet: continue
        if t.Type() == pcbnew.PCB_VIA_T:
            x, y = xy(t)
            if abs(x - ocx) < 3.2 and abs(y - ocy) < 2.3:
                via_of[num] = (round(x - ocx + ncx, 4), round(y - ocy + ncy, 4)); add_via(nnet, *via_of[num])
        elif t.GetLayer() == pcbnew.F_Cu:
            a, e = t.GetStart(), t.GetEnd()
            pts = [(mm(q.x) - ocx, mm(q.y) - ocy) for q in (a, e)]
            if all(abs(px) < 3.6 and -2.6 < py < 2.4 for px, py in pts):
                add_seg("F", nnet, round(pts[0][0] + ncx, 4), round(pts[0][1] + ncy, 4), round(pts[1][0] + ncx, 4), round(pts[1][1] + ncy, 4))
assert len(via_of) == 31, len(via_of)

# ---- 3. our own vias: B1 / B17 just outside the chip, back-row vias between the connector rows, E0 next to pin 3
x, y = xy(upad["B1"]);  via_of["B1"] = (x - 0.7, y);  add_via(upad["B1"].GetNetname(), *via_of["B1"]);   add_seg("F", upad["B1"].GetNetname(), x, y, x - 0.7, y)
x, y = xy(upad["B17"]); via_of["B17"] = (x + 0.7, y); add_via(upad["B17"].GetNetname(), *via_of["B17"]); add_seg("F", upad["B17"].GetNetname(), x, y, x + 0.7, y)
back_via, front_pad = {}, {}
for n in range(3, 67):
    p = jpad[str(n)]; net = p.GetNetname(); x, y = xy(p)
    if "ELEC" not in net: continue
    if n % 2 == 0:                                        # back row
        vy = 102.4 if (n // 2) % 2 == 0 else 103.2
        add_via(net, x, vy); add_seg("F", net, x, y, x, vy); back_via[net] = (x, vy)
    else: front_pad[net] = (x, y)
e0 = upad["K2"].GetNetname()
E0V = (103.4, 105.45); add_via(e0, *E0V)

# ---- 4. route
jobs_F, jobs_B = [], []
outer = [f"A{c}" for c in range(1, 18)] + [f"{r}1" for r in "CDEFGHJ"] + [f"{r}17" for r in "CDEFGHJ"]
for num in outer:
    net = upad[num].GetNetname(); jobs_F.append((net, xy(upad[num]), front_pad[net]))
jobs_F.append((e0, E0V, front_pad[e0]))
# B.Cu: inner-ring vias leave northwards through ordered gate points under row B, col-2 / col-16 vias leave sideways
gate_x = dict(B2=-2.25, B3=-2.0, B4=-1.75, B5=-1.5, B6=-1.25, B7=-1.0, B8=-0.4, B9=0.3, B10=0.525, B11=0.75,
              B12=1.3, B13=1.725, B14=1.95, B15=2.175, B16=2.4)
GY_REL = -2.25
def end(num):
    net = upad[num].GetNetname(); return E0V if net == e0 else back_via[net]
north = ["B8", "B7", "B6", "B5", "B4", "B3", "B2", "B9", "B10", "B11", "B12", "B13", "B14", "B15", "B16"]
# hand-placed waypoints through the two narrow slots between the reused vias (relative to the chip centre)
# B9 and B10 share the 1.06 mm gap between the B6 and B11 vias: two straight tracks at fixed x, 0.109 mm clear of everything
wayp = dict(B9=[(0.35, 0.075), (0.301, -0.2), (0.301, -0.9)], B10=[(0.515, -0.3), (0.515, -0.9)],
            B15=[(1.875, -0.8)], B16=[(2.3, 0.05), (2.275, -0.75)])
for num in north:
    pts = [via_of[num]] + [(ncx + x, ncy + y) for x, y in wayp.get(num, [])] + [(ncx + gate_x[num], ncy + GY_REL)]
    for a, c in zip(pts, pts[1:]): jobs_B.append((upad[num].GetNetname(), a, c, abs(a[0] - c[0]) < 1e-6 and num in ('B9', 'B10')))
for num in [f"B{c}" for c in range(8, 1, -1)] + [f"B{c}" for c in range(9, 17)]:
    jobs_B.append((upad[num].GetNetname(), (ncx + gate_x[num], ncy + GY_REL), end(num)))
for num in ["B1"] + [f"{r}2" for r in "CDEFGHJK"] + ["B17"] + [f"{r}16" for r in "CDEFGHJK"]:
    jobs_B.append((upad[num].GetNetname(), via_of[num], end(num)))
fail = []
for L, jobs in (("F", jobs_F), ("B", jobs_B)):
    for net, a, c, *direct in jobs:
        if direct and direct[0]: add_seg(L, net, *a, *c); continue
        ok = route(L, net, a, c)
        print(L, net, "ok" if ok else "FAIL", flush=True)
        if not ok: fail.append((L, net))
print("FAILED:", fail)
print('B length', round(sum(math.hypot(x2 - x1, y2 - y1) for l, n, x1, y1, x2, y2 in tracks if l == 'B'), 1))

# ---- 5. write
for layer, net, x1, y1, x2, y2 in tracks:
    t = pcbnew.PCB_TRACK(b); t.SetStart(P(x1, y1)); t.SetEnd(P(x2, y2)); t.SetWidth(MM(TW))
    t.SetLayer(pcbnew.F_Cu if layer == "F" else pcbnew.B_Cu); t.SetNet(b.FindNet(net)); b.Add(t)
for net, x, y in vias:
    v = pcbnew.PCB_VIA(b); v.SetPosition(P(x, y)); v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu); v.SetDrill(MM(VDR)); v.SetWidth(pcbnew.F_Cu, MM(VD)); v.SetNet(b.FindNet(net)); b.Add(v)
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
b.Save(DST)
print("tracks", len(tracks), "vias", len(vias), "swapped", swapped)
