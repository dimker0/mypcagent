"""Создаёт образцы для тестов 3D-инспектора. Запуск: python make_samples.py (перезаписывает файлы этой папки)."""
import base64
import json
import pathlib
import struct
import zlib

HERE = pathlib.Path(__file__).resolve().parent
CUBE8 = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
CUBE_QUADS = [(1, 2, 3, 4), (5, 8, 7, 6), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 8, 4), (4, 8, 5, 1)]

# OBJ: куб 2x2x2, два материала в файле .mtl
(HERE / "cube.obj").write_text(
    "# образец: куб размером 2\nmtllib cube.mtl\no Cube\n"
    + "".join(f"v {x} {y} {z}\n" for x, y, z in CUBE8)
    + "usemtl Red\n" + "".join("f " + " ".join(map(str, q)) + "\n" for q in CUBE_QUADS[:3])
    + "usemtl Blue\n" + "".join("f " + " ".join(map(str, q)) + "\n" for q in CUBE_QUADS[3:]), encoding="utf-8")
(HERE / "cube.mtl").write_text("newmtl Red\nKd 1 0 0\n\nnewmtl Blue\nKd 0 0 1\n", encoding="utf-8")

# glTF с буфером в base64: один треугольник, материал «Green»
tri = [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.0, 3.0, 1.0)]
buf = struct.pack("<9f", *[c for p in tri for c in p]) + struct.pack("<3H", 0, 1, 2)
gltf = {
    "asset": {"version": "2.0"},
    "buffers": [{"byteLength": len(buf), "uri": "data:application/octet-stream;base64," + base64.b64encode(buf).decode()}],
    "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 6}],
    "accessors": [
        {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
         "min": [0.0, 0.0, 0.0], "max": [2.0, 3.0, 1.0]},
        {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"}],
    "materials": [{"name": "Green", "pbrMetallicRoughness": {"baseColorFactor": [0, 1, 0, 1]}}],
    "meshes": [{"name": "Triangle", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
    "nodes": [{"mesh": 0}], "scenes": [{"nodes": [0]}], "scene": 0}
(HERE / "tri.gltf").write_text(json.dumps(gltf, indent=2), encoding="utf-8")

# GLB (бинарный): куб 2x2x2, 12 треугольников, материал «Shiny». min/max НЕ указаны — инспектор должен прочитать буфер.
pos = struct.pack("<24f", *[c for p in CUBE8 for c in p])
tris = []
for q in CUBE_QUADS:
    a, b, c, d = [i - 1 for i in q]
    tris += [a, b, c, a, c, d]
idx = struct.pack(f"<{len(tris)}H", *tris)
binary = pos + idx + b"\0" * ((4 - len(idx) % 4) % 4)
glb_json = {
    "asset": {"version": "2.0"},
    "buffers": [{"byteLength": len(binary)}],
    "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(pos), "byteStride": 12},
                    {"buffer": 0, "byteOffset": len(pos), "byteLength": len(idx)}],
    "accessors": [{"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3"},
                  {"bufferView": 1, "componentType": 5123, "count": len(tris), "type": "SCALAR"}],
    "materials": [{"name": "Shiny"}],
    "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
    "nodes": [{"mesh": 0}], "scenes": [{"nodes": [0]}], "scene": 0}
js = json.dumps(glb_json).encode()
js += b" " * ((4 - len(js) % 4) % 4)
chunks = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(binary), 0x004E4942) + binary
(HERE / "cube.glb").write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + len(chunks)) + chunks)

# PNG 4x4 в оттенках серого. Строки закодированы разными фильтрами (0–4), чтобы проверить все ветки декодера.
gray = [[0, 40, 90, 255],
        [10, 50, 100, 200],
        [20, 60, 120, 150],
        [30, 70, 140, 100],
        [45, 80, 160, 90]]          # 5 строк: строка 4 закодирована фильтром Paeth (тип 4)


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else (b if pb <= pc else c)


def encode_png(rows, path):
    w, h = len(rows[0]), len(rows)
    raw = bytearray()
    prev = [0] * w
    for y, row in enumerate(rows):
        ft = y % 5
        out = bytearray([ft])
        for x, v in enumerate(row):
            a = row[x - 1] if x else 0
            b = prev[x]
            c = prev[x - 1] if x else 0
            pred = {0: 0, 1: a, 2: b, 3: (a + b) // 2, 4: paeth(a, b, c)}[ft]
            out.append((v - pred) & 255)
        raw += out
        prev = row

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))
    path.write_bytes(data)


encode_png(gray, HERE / "height4.png")
print("samples written:", sorted(p.name for p in HERE.iterdir()))
