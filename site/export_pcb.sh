#!/bin/sh
# Re-export the KiCad 3D view as site/form-factor.glb after the PCB changes,
# then write site/parts.json (each part's position in the model) so page markers follow the parts
cd "$(dirname "$0")"
PCB=../form-factor/form-factor.kicad_pcb
/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli pcb export glb \
  --subst-models --include-tracks --include-pads --include-zones --include-silkscreen --include-soldermask \
  -o form-factor.glb "$PCB"
python3 - "$PCB" <<'EOF'
# Positions come from the board file, not the model: parts without a 3D body (U1, U2) are missing from the model.
# The model uses metres with KiCad's x as x, KiCad's y as z, and y up from the board's top surface.
import json, re, struct, sys
glb = open("form-factor.glb", "rb").read()
n = struct.unpack("<I", glb[12:16])[0]
gltf = json.loads(glb[20:20 + n])
bn = struct.unpack("<I", glb[20 + n:24 + n])[0]
bin_ = bytearray(glb[28 + n:28 + n + bn])
nodes = gltf["nodes"]
top = max((nd["translation"][1] for nd in nodes if "translation" in nd), default=0.0016)
pcb = open(sys.argv[1]).read()
parts = {}
for m in re.finditer(r'\(footprint "[^"]+"\s*\(layer "([^"]+)"\)\s*\(uuid "[^"]+"\)\s*\(at ([-\d.]+) ([-\d.]+)', pcb):
    ref = re.search(r'\(property "Reference" "([^"]+)"', pcb[m.end():])
    y = top if m.group(1) == "F.Cu" else 0.0
    parts[ref.group(1)] = [float(m.group(2)) / 1000, y, float(m.group(3)) / 1000]
json.dump(parts, open("parts.json", "w"), indent=1)
print(f"parts.json: {len(parts)} parts")

# U1 and U2 have no 3D model in KiCad, so plain boxes stand in for them.
# (name, part, offset along KiCad y in mm, height above the board in mm, size x / height / y in mm, colour, metallic, roughness)
BODIES = [
    ("U2 body", "U2", 0.0, 0.0, (9.0, 0.9, 7.0), (0.05, 0.05, 0.06), 0.0, 0.6),          # RHD2164 BGA
    ("U1 module board", "U1", 0.0, 0.05, (10.0, 0.8, 16.2), (0.01, 0.05, 0.03), 0.0, 0.6),  # BM20BC, antenna end toward +y
    ("U1 shield", "U1", -2.8, 0.85, (9.0, 1.15, 9.6), (0.78, 0.78, 0.80), 1.0, 0.35),
]
def box(sx, sy, sz):
    h = (sx / 2, sy / 2, sz / 2); pos, nrm, idx = [], [], []
    for a in range(3):
        u, v = (a + 1) % 3, (a + 2) % 3
        for s in (1, -1):
            quad = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
            if s < 0: quad.reverse()
            k = len(pos)
            for cu, cv in quad:
                p = [0.0, 0.0, 0.0]; p[a] = s * h[a]; p[u] = cu * h[u]; p[v] = cv * h[v]; pos.append(p)
                nn = [0.0, 0.0, 0.0]; nn[a] = float(s); nrm.append(nn)
            idx += [k, k + 1, k + 2, k, k + 2, k + 3]
    return pos, nrm, idx
def view(data, target):
    while len(bin_) % 4: bin_.append(0)
    gltf["bufferViews"].append({"buffer": 0, "byteOffset": len(bin_), "byteLength": len(data), "target": target})
    bin_.extend(data); return len(gltf["bufferViews"]) - 1
root = gltf["scenes"][gltf.get("scene", 0)]["nodes"][0]
for name, part, dy, lift, (sx, sy, sz), rgb, metal, rough in BODIES:
    if part not in parts: continue
    pos, nrm, idx = box(sx / 1000, sy / 1000, sz / 1000)
    acc = len(gltf["accessors"])
    gltf["accessors"] += [
        {"bufferView": view(b"".join(struct.pack("<3f", *p) for p in pos), 34962), "componentType": 5126, "count": 24, "type": "VEC3",
         "min": [min(p[i] for p in pos) for i in range(3)], "max": [max(p[i] for p in pos) for i in range(3)]},
        {"bufferView": view(b"".join(struct.pack("<3f", *p) for p in nrm), 34962), "componentType": 5126, "count": 24, "type": "VEC3"},
        {"bufferView": view(struct.pack("<36H", *idx), 34963), "componentType": 5123, "count": 36, "type": "SCALAR"},
    ]
    gltf["materials"].append({"name": name, "pbrMetallicRoughness": {"baseColorFactor": [*rgb, 1.0], "metallicFactor": metal, "roughnessFactor": rough}})
    gltf["meshes"].append({"name": name, "primitives": [{"attributes": {"POSITION": acc, "NORMAL": acc + 1}, "indices": acc + 2, "material": len(gltf["materials"]) - 1}]})
    x, _, z = parts[part]
    nodes.append({"name": name, "mesh": len(gltf["meshes"]) - 1, "translation": [x, top + (lift + sy / 2) / 1000, z + dy / 1000]})
    nodes[root].setdefault("children", []).append(len(nodes) - 1)
while len(bin_) % 4: bin_.append(0)
gltf["buffers"][0]["byteLength"] = len(bin_)
js = json.dumps(gltf, separators=(",", ":")).encode()
js += b" " * (-len(js) % 4)
out = struct.pack("<4sII", b"glTF", 2, 28 + len(js) + len(bin_)) + struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(bin_), b"BIN\0") + bytes(bin_)
open("form-factor.glb", "wb").write(out)
print(f"form-factor.glb: added {len(BODIES)} stand-in bodies")
EOF
