# -*- coding: utf-8 -*-
"""Generate small game sprites and tile textures without mandatory image packages."""
import hashlib
import random
import struct
import zlib

from . import fileops, state, util

MAX_SIDE = 256
PALETTES = {
    "water": [(18, 38, 86), (28, 83, 142), (46, 145, 183), (149, 223, 224)],
    "fire": [(69, 25, 55), (173, 47, 43), (239, 103, 45), (255, 215, 91)],
    "grass": [(47, 64, 54), (67, 117, 55), (118, 166, 65), (207, 204, 104)],
    "stone": [(44, 49, 65), (83, 94, 113), (143, 152, 162), (215, 214, 193)],
    "pastel": [(83, 74, 115), (162, 126, 164), (226, 172, 171), (255, 222, 189)],
    "neon": [(34, 20, 72), (112, 31, 130), (235, 50, 145), (75, 238, 222)],
    "monochrome": [(28, 32, 39), (73, 82, 94), (151, 160, 170), (232, 235, 239)],
    "default": [(31, 42, 68), (56, 95, 137), (121, 177, 190), (236, 199, 123)],
}


def _palette(prompt, name="auto"):
    if name != "auto":
        return PALETTES[name]
    text = prompt.lower()
    for words, key in ((("water", "вода", "океан", "море", "лед", "лёд"), "water"),
                       (("fire", "огонь", "лава", "огн"), "fire"),
                       (("grass", "трава", "лес", "лист", "растени"), "grass"),
                       (("stone", "камень", "скала", "металл", "сталь"), "stone")):
        if any(word in text for word in words):
            return PALETTES[key]
    return PALETTES["default"]


def _pixels(prompt, width, height, kind="auto", palette="auto", style="classic"):
    seed = int.from_bytes(hashlib.sha256(prompt.encode("utf-8")).digest()[:8], "big")
    rng = random.Random(seed)
    colors = _palette(prompt, palette)
    texture = kind == "texture" or (kind == "auto" and
                                    any(word in prompt.lower() for word in ("texture", "текстур", "tile", "тайл", "паттерн")))
    pixels = [(0, 0, 0, 0)] * (width * height)

    if texture:
        cell = max(2, min(width, height) // 8)
        for y in range(height):
            for x in range(width):
                block_x, block_y = x // cell, y // cell
                index = (block_x * 3 + block_y * 5 + rng.randrange(2)) % len(colors)
                pixels[y * width + x] = (*colors[index], 255)
        return _apply_style(pixels, width, height, style)

    cx = width // 2
    head_y = max(2, height // 4)
    head_rx = max(2, width // 6)
    head_ry = max(2, height // 7)
    body_y = height // 2
    body_rx = max(2, width // 3)
    body_ry = max(2, height // 3)
    for y in range(height):
        body_width = body_rx + (1 if y % 3 == 0 else 0)
        for x in range(width):
            head = ((x - cx) / head_rx) ** 2 + ((y - head_y) / head_ry) ** 2 <= 1
            body = abs(x - cx) <= body_width and body_y - body_ry <= y <= body_y + body_ry
            if head or body:
                shade = 1 if rng.random() < 0.18 else 2
                if y < head_y:
                    shade = 3 if rng.random() < 0.15 else 2
                pixels[y * width + x] = (*colors[shade], 255)
    eye_y = min(height - 1, head_y)
    eye_offset = max(1, head_rx // 2)
    for eye_x in (cx - eye_offset, cx + eye_offset):
        if 0 <= eye_x < width:
            pixels[eye_y * width + eye_x] = (18, 20, 28, 255)
    for _ in range(max(1, width * height // 180)):
        x, y = rng.randrange(width), rng.randrange(height)
        if pixels[y * width + x][3]:
            pixels[y * width + x] = (*colors[rng.randrange(len(colors))], 255)
    return _apply_style(pixels, width, height, style)


def _apply_style(pixels, width, height, style):
    if style != "outlined":
        return pixels
    outlined = list(pixels)
    for y in range(height):
        for x in range(width):
            index = y * width + x
            if pixels[index][3]:
                continue
            if any(0 <= nx < width and 0 <= ny < height and pixels[ny * width + nx][3]
                   for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))):
                outlined[index] = (12, 14, 22, 255)
    return outlined


def _png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _png_bytes(width, height, pixels):
    try:
        from PIL import Image
    except ImportError:
        rows = bytearray()
        for y in range(height):
            rows.append(0)
            for r, g, b, a in pixels[y * width:(y + 1) * width]:
                rows.extend((r, g, b, a))
        header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", header)
                + _png_chunk(b"IDAT", zlib.compress(bytes(rows), 9))
                + _png_chunk(b"IEND", b""))
    import io
    image = Image.new("RGBA", (width, height))
    image.putdata(pixels)
    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def t_create_pixel_art(prompt, width=32, height=32, output="", kind="auto", palette="auto", style="classic"):
    prompt = str(prompt or "").strip()
    if not prompt:
        return "Опиши, какую пиксельную текстуру или спрайт создать."
    try:
        width, height = int(width), int(height)
    except (TypeError, ValueError):
        return "Ширина и высота должны быть целыми числами."
    if not 8 <= width <= MAX_SIDE or not 8 <= height <= MAX_SIDE:
        return f"Размеры должны быть от 8 до {MAX_SIDE} пикселей."
    kind, palette, style = str(kind or "auto").lower(), str(palette or "auto").lower(), str(style or "classic").lower()
    if kind not in ("auto", "sprite", "texture"):
        return "Тип результата должен быть auto, sprite или texture."
    if palette not in ("auto", "water", "fire", "grass", "stone", "pastel", "neon", "monochrome"):
        return "Неизвестная палитра пиксель-арта."
    if style not in ("classic", "outlined", "monochrome"):
        return "Стиль должен быть classic, outlined или monochrome."
    if style == "monochrome":
        palette = "monochrome"
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:10]
    rel_path = str(output or f"assets/pixel-art-{digest}.png")
    try:
        path = util.safe(rel_path)
    except ValueError as exc:
        return "Ошибка: " + str(exc)
    if path.suffix.lower() != ".png":
        return "Пиксель-арт сохраняется в PNG-файл."
    if not fileops.confirm(
            f"Создать пиксель-арт {rel_path} ({width}x{height})",
            f"Будет создан локальный PNG ({kind}, палитра {palette}, стиль {style}) в стиле 8-bit."):
        return "Пользователь отклонил."
    try:
        data = _png_bytes(width, height, _pixels(prompt, width, height, kind, palette, style))
        fileops.ensure_dirs(path.parent)
        backup = fileops.backup(path)
        path.write_bytes(data)
        fileops.set_undo({"kind": "file", "path": str(path), "bak": str(backup) if backup else None})
    except (OSError, ValueError) as exc:
        return f"Не удалось сохранить пиксель-арт: {exc}"
    return f"Пиксель-арт создан: {path.relative_to(state.WS).as_posix()}\nРазмер: {width}x{height}, PNG · {kind} · {palette} · {style}"
