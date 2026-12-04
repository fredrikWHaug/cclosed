"""Silkscreen pass for form-factor: 0.8 mm reference designators and a few functional labels at hand-chosen positions.

Positions are picked for this placement (27 x 29.2 mm board). Parts with no clear spot next to them keep their
designator on F.Fab only (assembly drawing) and are hidden on the silkscreen.
usage: <python with pcbnew> silk.py in.kicad_pcb out.kicad_pcb
"""
import sys
import pcbnew

SRC, DST = sys.argv[1:3]
MM = pcbnew.FromMM
H, TH = 0.8, 0.15                                       # text height / stroke width
b = pcbnew.LoadBoard(SRC)

def style(t, x, y, ang):
    t.SetLayer(pcbnew.F_SilkS)
    t.SetTextSize(pcbnew.VECTOR2I(MM(H), MM(H))); t.SetTextThickness(MM(TH))
    t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_CENTER); t.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
    t.SetKeepUpright(True)
    t.SetTextAngle(pcbnew.EDA_ANGLE(ang, pcbnew.DEGREES_T)); t.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y)))

# reference designators: ref -> (x, y, angle); anything not listed is hidden on the silkscreen
REFS = {
    "U2": (119.5, 110.5, 0),   "U3": (106.9, 110.0, 0),   "U4": (101.2, 126.3, 90),
    "R5": (101.05, 107.0, 90), "C30": (102.2, 112.25, 0),  "C31": (106.6, 113.2, 0),
    "R6": (102.2, 114.2, 0),   "R7": (104.4, 114.2, 0),   "D1": (106.2, 116.4, 0),
    "C22": (119.2, 116.25, 0), "C5": (122.0, 119.2, 0),   "C4": (122.0, 120.4, 0),
    "J3": (124.6, 119.7, 0),
}
# functional labels
LABELS = [
    ("J2 PROBE", 113.5, 106.6, 0),
    ("71", 124.6, 106.4, 0),
    ("BAT", 106.5, 117.7, 0), ("+", 106.9, 119.15, 0), ("-", 106.9, 122.9, 0),
    ("SWD", 124.6, 120.85, 0),
    ("HEADSTAGE", 123.0, 113.6, 0), ("REV 1", 123.0, 114.9, 0),
]
hidden = []
for fp in b.GetFootprints():
    ref = fp.Reference()
    if fp.GetReference() in REFS:
        ref.SetVisible(True); style(ref, *REFS[fp.GetReference()])
    else:
        ref.SetVisible(False); hidden.append(fp.GetReference())
for d in [d for d in b.GetDrawings() if d.GetClass() == "PCB_TEXT" and d.GetLayer() == pcbnew.F_SilkS]: b.Remove(d)
for text, x, y, ang in LABELS:
    t = pcbnew.PCB_TEXT(b); t.SetText(text); style(t, x, y, ang); b.Add(t)
# the module outline is drawn past the bottom edge (the antenna end overhangs); stop it 0.5 mm inside the board
edge_y = b.GetBoardEdgesBoundingBox().GetBottom() - MM(0.55)
for g in b.FindFootprintByReference("U1").GraphicalItems():
    if g.GetLayer() == pcbnew.F_SilkS and g.GetClass() == "PCB_SHAPE":
        a, e = g.GetStart(), g.GetEnd()
        if a.y > edge_y and e.y > edge_y: g.SetLayer(pcbnew.F_Fab)          # wholly off-board: keep it as a drawing aid only
        elif a.y > edge_y: g.SetStart(pcbnew.VECTOR2I(a.x, edge_y))
        elif e.y > edge_y: g.SetEnd(pcbnew.VECTOR2I(e.x, edge_y))
b.Save(DST)
print("hidden on silkscreen:", sorted(hidden))
