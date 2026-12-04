# form-factor routing scripts

Scripts that produced the routing in `../form-factor.kicad_pcb`. They use KiCad's Python library (`pcbnew`) and numpy, and are specific to this board: part positions, pad names and coordinates are hard-coded.

## Pipeline

`PY` is a Python that can import `pcbnew` and `numpy`. `OLD` is the `intan_connect.kicad_pcb` board, which is only read.

```
$PY route_elec.py $OLD unrouted.kicad_pcb electrodes.kicad_pcb
python3 resize_zones.py electrodes.kicad_pcb electrodes_resized.kicad_pcb
$PY route_v2.py electrodes_resized.kicad_pcb routed.kicad_pcb
$PY silk.py routed.kicad_pcb final.kicad_pcb
```

Check `final.kicad_pcb` with `kicad-cli pcb drc --schematic-parity` next to `form-factor.kicad_pro` before copying it over the project board. Close KiCad first.

## Files

| File | What it does |
|---|---|
| `unrouted.kicad_pcb` | Input: 4-layer board with parts placed, planes defined and no tracks. |
| `place.py` | How `unrouted.kicad_pcb` was made: outline, first placement and inner planes. Writes to the project board directly. |
| `route_elec.py` | Swaps 15 FFC pin pairs on J2, copies the 31 inner-ring vias and stubs under the Intan from `intan_connect`, then routes all 64 electrode lines on F.Cu and B.Cu. |
| `resize_zones.py` | Shrinks the plane outlines to the 27 x 29.2 mm board. |
| `route_v2.py` | Places the decoupling caps and SPI resistors under the Intan and the module below them, redraws the outline, routes SPI to matched length, adds the plane vias and routes the remaining nets. |
| `silk.py` | Sets the silkscreen: 0.8 mm reference designators and functional labels at fixed positions; hides designators that have no clear spot. |

## Notes

- The J2 pin swap in `route_elec.py` (ELEC1-14 and ELEC33-48, each with its neighbour) is also made in `../form-factor.kicad_sch`. The two must stay in step.
- Rules assumed: 0.1 mm track and clearance, 0.5 / 0.2 mm vias, 0.5 mm copper to board edge.
- SPI lengths count each via as 1.45 mm of path.
