"""Outline, placement and inner planes for form-factor.kicad_pcb (run with KiCad's Python / pcbnew)."""
import pcbnew

PCB = "/Users/verdento/fall2026/cclosed/form-factor/form-factor.kicad_pcb"
b = pcbnew.LoadBoard(PCB)
MM = pcbnew.FromMM
P = lambda x, y: pcbnew.VECTOR2I(MM(x), MM(y))

X0, Y0, W, H = 100.0, 100.0, 27.0, 32.0          # board outline (mm)
X1, Y1 = X0 + W, Y0 + H

# floorplan: FFC at the top edge -> Intan (electrodes face up) -> SPI/decoupling -> module at the bottom edge,
# module rotated 180 deg so its 5.5 mm antenna end hangs off the bottom edge (Fanstel: antenna off-board or copper-free)
place = {
    # ref: (x, y, rotation)
    "J2": (113.5, 103.0, 90),          # 71-way probe FFC along the top edge
    "U2": (113.5, 111.5, 0),           # Intan, electrode pins toward the FFC
    "R5": (104.0, 106.5, 0),           # REF to GND link (DNP)
    # Intan supply and its decoupling (datasheet: 100 nF x2 and 10 nF within 1 cm of the chip's bottom edge)
    "U3": (104.0, 110.0, 0), "C30": (102.2, 113.2, 0), "C31": (104.4, 113.2, 0),
    "C20": (110.0, 117.3, 0), "C21": (112.2, 117.3, 0), "C22": (114.4, 117.3, 0),
    "R4": (116.6, 117.3, 0),           # MISO series resistor, at the Intan end
    # battery sense, status LED
    "R6": (102.2, 115.2, 0), "R7": (104.4, 115.2, 0), "R8": (102.2, 117.0, 0), "D1": (104.4, 117.0, 0),
    # module: centre so the antenna area (last 5.5 mm, now at +y) starts exactly at the bottom edge
    "U1": (121.0, Y1 - 2.6, 180),
    "R1": (116.6, 119.5, 0), "R2": (118.8, 119.5, 0), "R3": (121.0, 119.5, 0),   # SPI series resistors, nRF end
    "C5": (123.2, 119.5, 0), "C4": (125.4, 119.5, 0),                              # module VDD decoupling
    # nRF supply, battery and programming connectors on the left
    "U4": (111.0, 121.5, 0), "C32": (111.5, 124.6, 0), "C33": (113.7, 124.6, 0),
    "J1": (103.4, 121.0, 0),
    "J3": (105.0, 128.2, 0),
}
missing = [r for r in place if b.FindFootprintByReference(r) is None]
assert not missing, missing
for ref, (x, y, rot) in place.items():
    fp = b.FindFootprintByReference(ref)
    fp.SetOrientationDegrees(rot)
    fp.SetPosition(P(x, y))
unplaced = [f.GetReference() for f in b.GetFootprints() if f.GetReference() not in place]
print("unplaced:", unplaced)

# board outline
for d in [d for d in b.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts]:
    b.Remove(d)
r = pcbnew.PCB_SHAPE(b)
r.SetShape(pcbnew.SHAPE_T_RECT)
r.SetStart(P(X0, Y0)); r.SetEnd(P(X1, Y1))
r.SetLayer(pcbnew.Edge_Cuts); r.SetWidth(MM(0.1))
b.Add(r)

# inner planes like intan_connect: In1 solid GND; In2 power, split between the Intan rail (top) and the nRF rail (bottom)
for z in list(b.Zones()):
    b.Remove(z)
def zone(layer, net, pts, name):
    z = pcbnew.ZONE(b)
    z.SetLayer(layer)
    z.SetNetCode(b.GetNetcodeFromNetname(net))
    z.SetZoneName(name)
    z.SetLocalClearance(MM(0.2))
    z.SetMinThickness(MM(0.15))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
    o = z.Outline(); o.NewOutline()
    for x, y in pts:
        o.Append(MM(x), MM(y))
    b.Add(z)
    return z
inset = 0.3
SPLIT = 118.4                                     # between the Intan decoupling row and the module's top edge
zone(pcbnew.In1_Cu, "/GND", [(X0 + inset, Y0 + inset), (X1 - inset, Y0 + inset), (X1 - inset, Y1 - inset), (X0 + inset, Y1 - inset)], "GND plane")
zone(pcbnew.In2_Cu, "/+3V3_A", [(X0 + inset, Y0 + inset), (X1 - inset, Y0 + inset), (X1 - inset, SPLIT - 0.2), (X0 + inset, SPLIT - 0.2)], "+3V3_A plane")
zone(pcbnew.In2_Cu, "/+3V3_D", [(X0 + inset, SPLIT + 0.2), (X1 - inset, SPLIT + 0.2), (X1 - inset, Y1 - inset), (X0 + inset, Y1 - inset)], "+3V3_D plane")
pcbnew.ZONE_FILLER(b).Fill(b.Zones())

print("copper layers:", b.GetCopperLayerCount())
b.Save(PCB)
print("saved")
