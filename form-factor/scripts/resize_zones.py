"""Shrink the inner-plane outlines of an electrodes-only form-factor board to the 27 x 29.2 mm outline used by route_v2.py.

Plain text edit inside the (zone ...) blocks only; route_v2.py refills the planes at the end.
usage: python3 resize_zones.py in.kicad_pcb out.kicad_pcb
"""
import sys

src, dst = sys.argv[1:3]
s = open(src).read()
out, i, n = [], 0, 0
while True:
    j = s.find("\n\t(zone", i)
    if j < 0:
        out.append(s[i:])
        break
    out.append(s[i:j])
    d, k = 0, j + 1
    while True:                                   # walk to the parenthesis that closes this zone
        c = s[k]
        if c == "(":
            d += 1
        elif c == ")":
            d -= 1
            if d == 0:
                break
        k += 1
    blk = s[j:k + 1]
    # board bottom 132 -> 129.2 (plane inset 0.3), +3V3_A / +3V3_D split 118.4 -> 117.9
    blk = blk.replace(" 131.7)", " 128.9)").replace(" 118.2)", " 117.7)").replace(" 118.6)", " 118.1)")
    out.append(blk)
    n += 1
    i = k + 1
open(dst, "w").write("".join(out))
print("zones edited", n)
