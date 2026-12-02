# -*- coding: utf-8 -*-
"""Лёгкий 3D-инспектор: чтение OBJ, glTF и GLB и процедурная генерация OBJ (куб, сфера, ландшафт из PNG).

Без внешних библиотек: OBJ — текст, glTF — JSON, GLB — двоичный контейнер (struct), PNG-карта высот — zlib + struct.
numpy не нужен. Файлы больше лимита не читаются; внешние буферы glTF — только внутри рабочей папки.
"""
import base64
import json
import logging
import math
import os
import pathlib
import struct
import zlib

from . import docs, state, util

log = logging.getLogger(__name__)
MAX_INPUT = 80 * 1024 * 1024
MAX_GRID = 512                       # сторона карты высот, пикселей
MAX_SEGMENTS = 256
GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942


# ---------- OBJ ----------
def inspect_obj(text, base_dir=None):
    verts, faces, mtl_names, usemtl, mtllibs = [], 0, [], [], []
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        key = parts[0]
        if key == "v" and len(parts) >= 4:
            try:
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            except ValueError:
                continue
        elif key == "f" and len(parts) >= 4:
            faces += 1
        elif key == "usemtl" and len(parts) >= 2:
            usemtl.append(" ".join(parts[1:]))
        elif key == "mtllib" and len(parts) >= 2:
            mtllibs.append(" ".join(parts[1:]))
    for lib in mtllibs:                                   # имена материалов из .mtl рядом с .obj (если он в рабочей папке)
        if base_dir is None:
            continue
        try:
            mf = util.safe(os.path.relpath(pathlib.Path(base_dir) / lib, state.WS))
        except (ValueError, OSError):
            continue
        if mf.is_file():
            for line in util.read_text(mf)[0].splitlines():
                p = line.split()
                if len(p) >= 2 and p[0] == "newmtl":
                    mtl_names.append(" ".join(p[1:]))
    materials = list(dict.fromkeys(usemtl + mtl_names))
    return {"format": "OBJ", "vertices": len(verts), "polygons": faces,
            "bbox": _bbox(verts), "materials": materials, "mtllibs": mtllibs}


def _bbox(points):
    if not points:
        return None
    xs, ys, zs = zip(*points)
    return {"min": (min(xs), min(ys), min(zs)), "max": (max(xs), max(ys), max(zs))}


# ---------- glTF / GLB ----------
def _read_glb(data):
    if len(data) < 12:
        raise ValueError("файл слишком короткий для GLB")
    magic, version, length = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC:
        raise ValueError("нет заголовка glTF")
    if version != 2:
        raise ValueError(f"версия GLB {version} не поддерживается (нужна 2)")
    if length > len(data):
        raise ValueError("файл обрезан: длина в заголовке больше фактической")
    pos, js, binary = 12, None, None
    while pos + 8 <= min(length, len(data)):
        clen, ctype = struct.unpack_from("<II", data, pos)
        body = data[pos + 8:pos + 8 + clen]
        if len(body) != clen:
            raise ValueError("повреждён чанк GLB")
        if ctype == CHUNK_JSON and js is None:
            js = json.loads(body.decode("utf-8"))
        elif ctype == CHUNK_BIN and binary is None:
            binary = body
        pos += 8 + clen
    if js is None:
        raise ValueError("в GLB нет JSON-части")
    return js, binary


def _buffer_data(gltf, idx, binary, base_dir):
    buf = gltf.get("buffers", [])[idx]
    uri = buf.get("uri")
    if uri is None:
        return binary or b""
    if uri.startswith("data:"):
        return base64.b64decode(uri.split(",", 1)[1])
    try:
        f = util.safe(os.path.relpath(pathlib.Path(base_dir) / uri, state.WS))
    except (ValueError, OSError):
        return None
    if not f.is_file() or f.stat().st_size > MAX_INPUT:
        return None
    return f.read_bytes()


def _positions(gltf, accessor_idx, data_cache):
    acc = gltf["accessors"][accessor_idx]
    if acc.get("componentType") != 5126 or acc.get("type") != "VEC3" or "bufferView" not in acc:
        return None
    bv = gltf["bufferViews"][acc["bufferView"]]
    buf = data_cache.get(bv.get("buffer", 0))
    if buf is None:
        return None
    stride = bv.get("byteStride") or 12
    start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    out = []
    for i in range(acc["count"]):
        off = start + i * stride
        if off + 12 > len(buf):
            return None
        out.append(struct.unpack_from("<3f", buf, off))
    return out


def inspect_gltf_json(gltf, binary=None, base_dir=None, fmt="glTF"):
    accessors = gltf.get("accessors", [])
    meshes = gltf.get("meshes", [])
    materials = [m.get("name") or f"материал {i}" for i, m in enumerate(gltf.get("materials", []))]
    used = set()
    vert_total = poly_total = 0
    boxes = []
    cache = {}
    for mesh in meshes:
        for prim in mesh.get("primitives", []):
            pos_idx = prim.get("attributes", {}).get("POSITION")
            if pos_idx is None or pos_idx >= len(accessors):
                continue
            acc = accessors[pos_idx]
            vcount = acc.get("count", 0)
            vert_total += vcount
            if "min" in acc and "max" in acc and len(acc["min"]) == 3:
                boxes.append((tuple(acc["min"]), tuple(acc["max"])))
            elif "bufferView" in acc:
                for bi in range(len(gltf.get("buffers", []))):
                    if bi not in cache:
                        cache[bi] = _buffer_data(gltf, bi, binary, base_dir or ".")
                pts = _positions(gltf, pos_idx, cache)
                if pts:
                    b = _bbox(pts)
                    boxes.append((b["min"], b["max"]))
            mode = prim.get("mode", 4)
            if "indices" in prim:
                n = accessors[prim["indices"]].get("count", 0)
            else:
                n = vcount
            if mode == 4:
                poly_total += n // 3
            elif mode in (5, 6):
                poly_total += max(0, n - 2)
            if "material" in prim:
                used.add(prim["material"])
    bbox = None
    if boxes:
        mins = [min(b[0][i] for b in boxes) for i in range(3)]
        maxs = [max(b[1][i] for b in boxes) for i in range(3)]
        bbox = {"min": tuple(mins), "max": tuple(maxs)}
    names = [materials[i] for i in sorted(used) if i < len(materials)] or materials
    return {"format": fmt, "vertices": vert_total, "polygons": poly_total, "bbox": bbox,
            "materials": list(dict.fromkeys(names)), "meshes": len(meshes)}


def inspect_gltf_file(path):
    data = path.read_bytes()
    if data[:4] == b"glTF":
        gltf, binary = _read_glb(data)
        return inspect_gltf_json(gltf, binary, path.parent, "GLB (двоичный glTF)")
    gltf = json.loads(data.decode("utf-8"))
    return inspect_gltf_json(gltf, None, path.parent, "glTF (JSON)")


# ---------- PNG (только для карт высот) ----------
def read_png_gray(data, max_side=MAX_GRID):
    """Возвращает (ширина, высота, строки значений 0..255). Поддержка: 8 бит, без чередования."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("не PNG-файл")
    pos, idat, ihdr = 8, [], None
    while pos + 8 <= len(data):
        length, ctype = struct.unpack_from(">I4s", data, pos)
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"IDAT":
            idat.append(chunk)
        elif ctype == b"IEND":
            break
    if ihdr is None or not idat:
        raise ValueError("повреждённый PNG")
    w, h, depth, ctype_, _, _, interlace = ihdr
    if depth != 8 or interlace != 0:
        raise ValueError("нужен PNG глубиной 8 бит без чередования (сохрани карту в обычном формате)")
    if w > max_side or h > max_side or w < 2 or h < 2:
        raise ValueError(f"карта должна быть от 2 до {max_side} пикселей по стороне (сейчас {w}x{h})")
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(ctype_)
    if channels is None:
        raise ValueError("неподдерживаемый тип PNG (палитра не поддерживается)")
    raw = zlib.decompress(b"".join(idat))
    stride = w * channels
    rows, prev = [], bytearray(stride)
    p = 0
    for _ in range(h):
        ftype = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        for i in range(stride):
            a = line[i - channels] if i >= channels else 0
            b = prev[i]
            c = prev[i - channels] if i >= channels else 0
            x = line[i]
            if ftype == 1:
                x = (x + a) & 255
            elif ftype == 2:
                x = (x + b) & 255
            elif ftype == 3:
                x = (x + (a + b) // 2) & 255
            elif ftype == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                x = (x + pred) & 255
            elif ftype != 0:
                raise ValueError("повреждённый PNG (неизвестный фильтр)")
            line[i] = x
        prev = line
        if channels == 1:
            vals = list(line)
        elif channels == 2:
            vals = list(line[0::2])
        elif channels == 3:
            vals = [(line[i] + line[i + 1] + line[i + 2]) // 3 for i in range(0, stride, 3)]
        else:
            vals = [(line[i] + line[i + 1] + line[i + 2]) // 3 for i in range(0, stride, 4)]
        rows.append(vals)
    return w, h, rows


# ---------- генерация ----------
def obj_text(vertices, faces, name="model"):
    out = [f"# создано ПК-агентом: {name}", f"o {name}"]
    out += [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in vertices]
    out += ["f " + " ".join(str(i) for i in f) for f in faces]
    return "\n".join(out) + "\n"


def cube(size):
    h = size / 2
    v = [(-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h), (-h, -h, h), (h, -h, h), (h, h, h), (-h, h, h)]
    f = [(1, 2, 3, 4), (5, 8, 7, 6), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 8, 4), (4, 8, 5, 1)]
    return v, f


def sphere(radius, segments):
    sectors = max(3, segments)
    rings = max(2, sectors // 2)
    v = [(0.0, 0.0, radius)]                                      # северный полюс
    for r in range(1, rings):
        phi = math.pi * r / rings
        for s in range(sectors):
            theta = 2 * math.pi * s / sectors
            v.append((radius * math.sin(phi) * math.cos(theta), radius * math.sin(phi) * math.sin(theta), radius * math.cos(phi)))
    v.append((0.0, 0.0, -radius))                                 # южный полюс
    south = len(v)
    f = []
    def idx(r, s):
        return 2 + (r - 1) * sectors + (s % sectors)
    for s in range(sectors):                                      # верхняя крышка
        f.append((1, idx(1, s), idx(1, s + 1)))
    for r in range(1, rings - 1):                                  # средние полосы
        for s in range(sectors):
            f.append((idx(r, s), idx(r + 1, s), idx(r + 1, s + 1), idx(r, s + 1)))
    for s in range(sectors):                                      # нижняя крышка
        f.append((south, idx(rings - 1, s + 1), idx(rings - 1, s)))
    return v, f


def landscape(gray, height_scale):
    h, w = len(gray), len(gray[0])
    v = []
    for y in range(h):
        for x in range(w):
            v.append((x - (w - 1) / 2, gray[y][x] / 255 * height_scale, y - (h - 1) / 2))
    f = []
    for y in range(h - 1):
        for x in range(w - 1):
            a = y * w + x + 1
            f.append((a, a + w, a + w + 1, a + 1))
    return v, f


def t_read_3d(path):
    try:
        f = util.safe(path)
    except ValueError as e:
        return "Ошибка: " + str(e)
    if not f.is_file():
        return "Файл не найден: " + path
    if f.stat().st_size > MAX_INPUT:
        return f"Файл больше {MAX_INPUT // 1024 // 1024} МБ — слишком большой для просмотра."
    ext = f.suffix.lower()
    try:
        if ext == ".obj":
            info = inspect_obj(util.read_text(f)[0], f.parent)
        elif ext in (".gltf", ".glb"):
            info = inspect_gltf_file(f)
        else:
            return "Умею читать .obj, .gltf и .glb. Получено: " + ext
    except (ValueError, KeyError, IndexError, json.JSONDecodeError, struct.error, UnicodeDecodeError) as e:
        return f"Не удалось прочитать {path}: {e}"
    b = info["bbox"]
    if b:
        size = tuple(round(b["max"][i] - b["min"][i], 4) for i in range(3))
        box = (f"min ({', '.join(f'{x:.4g}' for x in b['min'])}), max ({', '.join(f'{x:.4g}' for x in b['max'])}), "
               f"размер ({', '.join(f'{x:.4g}' for x in size)})")
    else:
        box = "нет данных о вершинах"
    mats = ", ".join(info["materials"]) if info["materials"] else "нет"
    lines = [f"{path} — {info['format']}", f"Вершин: {info['vertices']}", f"Полигонов: {info['polygons']}",
             f"Bounding box: {box}", f"Материалы: {mats}"]
    if "meshes" in info:
        lines.insert(3, f"Мешей: {info['meshes']}")
    return "\n".join(lines)


def t_make_voxel(kind, output="model.obj", size=1.0, radius=1.0, segments=16, heightmap="", height_scale=1.0):
    kind = str(kind or "").lower()
    try:
        out_rel = str(output or "model.obj")
        if kind == "куб":
            kind = "cube"
        if kind == "cube":
            s = float(size)
            if not 0 < s <= 10000:
                return "Размер куба — от 0 до 10000."
            v, f = cube(s)
            name = f"куб {s:g}"
        elif kind == "sphere":
            r, seg = float(radius), int(segments)
            if not 0 < r <= 10000:
                return "Радиус сферы — от 0 до 10000."
            if not 3 <= seg <= MAX_SEGMENTS:
                return f"Сегменты сферы — от 3 до {MAX_SEGMENTS}."
            v, f = sphere(r, seg)
            name = f"сфера r={r:g}"
        elif kind == "landscape":
            if not heightmap:
                return "Для ландшафта укажи heightmap: PNG-файл карты высот (светлее = выше)."
            hf = util.safe(heightmap)
            if not hf.is_file():
                return "Карта высот не найдена: " + heightmap
            if hf.stat().st_size > MAX_INPUT:
                return "Карта высот слишком большая."
            _, _, gray = read_png_gray(hf.read_bytes())
            scale = float(height_scale)
            if not 0 < scale <= 10000:
                return "Масштаб высоты — от 0 до 10000."
            v, f = landscape(gray, scale)
            name = f"ландшафт {len(gray[0])}x{len(gray)}"
        else:
            return "Виды: cube (куб), sphere (сфера), landscape (ландшафт из PNG-карты высот)."
    except (ValueError, TypeError) as e:
        return f"Не удалось построить модель: {e}"
    data = obj_text(v, f, name).encode("utf-8")
    try:
        res = docs._write_doc(out_rel, data, ".obj", f"Создать 3D-модель {name}: {len(v)} вершин, {len(f)} полигонов")
    except ValueError as e:
        return "Ошибка: " + str(e)
    if res.startswith("Создан: "):
        return f"Модель создана: {res.split(': ', 1)[1]} — {name}, вершин {len(v)}, полигонов {len(f)}."
    return res
