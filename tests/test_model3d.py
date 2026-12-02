# -*- coding: utf-8 -*-
"""3D-инспектор: чтение OBJ, glTF, GLB по образцам из tests/samples/3d, декодер PNG, генерация моделей."""
import math
import pathlib
import shutil
import struct
import unittest
from unittest import mock

from pcagent import fileops, model3d, registry, state
from tests.unit_base import UnitCase

SAMPLES = pathlib.Path(__file__).resolve().parent / "samples" / "3d"


class Samples(UnitCase):
    def setUp(self):
        super().setUp()
        state.AUTO = True
        for f in SAMPLES.iterdir():
            if f.suffix in (".obj", ".mtl", ".gltf", ".glb", ".png"):
                shutil.copy(f, self.ws / f.name)

    def test_obj_counts_bbox_and_materials(self):
        out = model3d.t_read_3d("cube.obj")
        self.assertIn("Вершин: 8", out)
        self.assertIn("Полигонов: 6", out)
        self.assertIn("min (-1, -1, -1), max (1, 1, 1), размер (2, 2, 2)", out)
        self.assertIn("Материалы: Red, Blue", out)
        info = model3d.inspect_obj((self.ws / "cube.obj").read_text(encoding="utf-8"), self.ws)
        self.assertEqual(info["materials"], ["Red", "Blue"])

    def test_obj_tolerates_bad_lines(self):
        text = "v 0 0 0\nv 1 nope 0\nv 1 1 1\nf 1 2 3\nf 1 2\n# комментарий\nusemtl Solo\n"
        info = model3d.inspect_obj(text)
        self.assertEqual(info["vertices"], 2)
        self.assertEqual(info["polygons"], 1)
        self.assertEqual(info["materials"], ["Solo"])

    def test_obj_empty_has_no_bbox(self):
        info = model3d.inspect_obj("# пусто\n")
        self.assertIsNone(info["bbox"])

    def test_gltf_with_base64_buffer(self):
        out = model3d.t_read_3d("tri.gltf")
        self.assertIn("Вершин: 3", out)
        self.assertIn("Полигонов: 1", out)
        self.assertIn("min (0, 0, 0), max (2, 3, 1)", out)
        self.assertIn("Материалы: Green", out)
        self.assertIn("glTF (JSON)", out)

    def test_glb_binary_reads_buffer_when_bounds_are_missing(self):
        out = model3d.t_read_3d("cube.glb")
        self.assertIn("GLB (двоичный glTF)", out)
        self.assertIn("Вершин: 8", out)
        self.assertIn("Полигонов: 12", out)
        self.assertIn("min (-1, -1, -1), max (1, 1, 1)", out, "границы должны быть посчитаны по данным буфера")
        self.assertIn("Материалы: Shiny", out)

    def test_broken_glb_is_reported_not_crashing(self):
        good = (self.ws / "cube.glb").read_bytes()
        cases = {
            "bad magic": b"NOPE" + good[4:],
            "wrong version": good[:4] + struct.pack("<I", 1) + good[8:],
            "truncated": good[:len(good) // 2],
            "tiny": b"glTF",
        }
        for name, data in cases.items():
            (self.ws / "bad.glb").write_bytes(data)
            out = model3d.t_read_3d("bad.glb")
            self.assertTrue(out.startswith("Не удалось прочитать") or out.startswith("Ошибка"), (name, out))

    def test_external_buffer_outside_workspace_is_refused(self):
        import json
        g = json.loads((SAMPLES / "tri.gltf").read_text(encoding="utf-8"))
        g["buffers"][0] = {"byteLength": 42, "uri": "../secret.bin"}
        for k in ("min", "max"):                                 # без границ в описании инспектор обязан читать буфер
            g["accessors"][0].pop(k, None)
        (self.ws / "ext.gltf").write_text(json.dumps(g), encoding="utf-8")
        out = model3d.t_read_3d("ext.gltf")
        self.assertIn("Вершин: 3", out)                       # число вершин берётся из описания, файла нет — не падаем
        self.assertIn("нет данных о вершинах", out)

    def test_unsupported_and_missing_files(self):
        (self.ws / "x.fbx").write_bytes(b"x")
        self.assertIn("Умею читать", model3d.t_read_3d("x.fbx"))
        self.assertIn("не найден", model3d.t_read_3d("ghost.obj"))
        self.assertTrue(model3d.t_read_3d("../cube.obj").startswith("Ошибка"))

    def test_registered_as_tool(self):
        names = {t["function"]["name"] for t in registry.TOOLS}
        self.assertIn("read_3d", names)
        self.assertIn("make_voxel", names)
        self.assertIn("read_3d", registry.IMPL)
        self.assertIn("make_voxel", registry.IMPL)
        self.assertIn("Вершин: 8", registry.call_tool("read_3d", {"path": "cube.obj"}))


class PngDecoder(UnitCase):
    def test_gray_values_decode_exactly_with_all_filters(self):
        w, h, gray = model3d.read_png_gray((SAMPLES / "height4.png").read_bytes())
        self.assertEqual((w, h), (4, 5))
        self.assertEqual(gray, [[0, 40, 90, 255], [10, 50, 100, 200], [20, 60, 120, 150],
                                [30, 70, 140, 100], [45, 80, 160, 90]])

    def test_rejects_non_png_and_oversized(self):
        with self.assertRaises(ValueError):
            model3d.read_png_gray(b"not a png at all")
        with self.assertRaises(ValueError) as ctx:
            model3d.read_png_gray((SAMPLES / "height4.png").read_bytes(), max_side=3)
        self.assertIn("от 2 до 3", str(ctx.exception))

    def test_palette_png_is_explained(self):
        data = bytearray((SAMPLES / "height4.png").read_bytes())
        data[25] = 3                                        # тип цвета «палитра» в IHDR (смещение 25)
        with self.assertRaises(ValueError) as ctx:
            model3d.read_png_gray(bytes(data))
        self.assertIn("палитра", str(ctx.exception))


class Generation(UnitCase):
    def setUp(self):
        super().setUp()
        state.AUTO = True
        shutil.copy(SAMPLES / "height4.png", self.ws / "height4.png")

    def test_cube_round_trip(self):
        out = model3d.t_make_voxel("cube", "c.obj", size=2)
        self.assertIn("Модель создана: c.obj", out)
        info = model3d.inspect_obj((self.ws / "c.obj").read_text(encoding="utf-8"))
        self.assertEqual((info["vertices"], info["polygons"]), (8, 6))
        self.assertEqual(info["bbox"]["min"], (-1, -1, -1))
        self.assertEqual(info["bbox"]["max"], (1, 1, 1))

    def test_sphere_counts_and_radius(self):
        model3d.t_make_voxel("sphere", "s.obj", radius=1.5, segments=8)
        info = model3d.inspect_obj((self.ws / "s.obj").read_text(encoding="utf-8"))
        rings, sectors = 4, 8
        self.assertEqual(info["vertices"], (rings - 1) * sectors + 2)
        self.assertEqual(info["polygons"], sectors + sectors + (rings - 2) * sectors)
        text = (self.ws / "s.obj").read_text(encoding="utf-8")
        pts = [tuple(map(float, l.split()[1:4])) for l in text.splitlines() if l.startswith("v ")]
        for p in pts:
            self.assertAlmostEqual(math.sqrt(sum(c * c for c in p)), 1.5, places=4)
        self.assertAlmostEqual(info["bbox"]["max"][2], 1.5, places=4)
        self.assertAlmostEqual(info["bbox"]["min"][2], -1.5, places=4)

    def test_sphere_validation(self):
        self.assertIn("от 3", model3d.t_make_voxel("sphere", "s.obj", radius=1, segments=2))
        self.assertIn("от 0", model3d.t_make_voxel("sphere", "s.obj", radius=-1, segments=8))
        self.assertIn("от 0", model3d.t_make_voxel("cube", "c.obj", size=0))
        self.assertFalse((self.ws / "s.obj").exists())

    def test_landscape_from_png_heightmap(self):
        out = model3d.t_make_voxel("landscape", "land.obj", heightmap="height4.png", height_scale=10)
        self.assertIn("Модель создана", out)
        info = model3d.inspect_obj((self.ws / "land.obj").read_text(encoding="utf-8"))
        self.assertEqual((info["vertices"], info["polygons"]), (20, 12))
        self.assertAlmostEqual(info["bbox"]["max"][1], 10.0, places=4, msg="самая светлая точка — максимальная высота")
        self.assertEqual(info["bbox"]["min"][1], 0.0)

    def test_landscape_input_errors(self):
        self.assertIn("heightmap", model3d.t_make_voxel("landscape", "x.obj"))
        self.assertIn("не найдена", model3d.t_make_voxel("landscape", "x.obj", heightmap="none.png"))
        (self.ws / "fake.png").write_bytes("нет".encode("utf-8"))
        self.assertIn("не PNG", model3d.t_make_voxel("landscape", "x.obj", heightmap="fake.png"))
        self.assertIn("Виды", model3d.t_make_voxel("torus", "x.obj"))

    def test_declined_writes_nothing(self):
        with mock.patch.object(fileops, "confirm", return_value=False):
            self.assertIn("отклонил", model3d.t_make_voxel("cube", "no.obj", size=1))
        self.assertFalse((self.ws / "no.obj").exists())

    def test_undo_removes_generated_model(self):
        model3d.t_make_voxel("cube", "u.obj", size=1)
        self.assertTrue((self.ws / "u.obj").exists())
        self.assertIsNone(fileops.do_undo(list(state.UNDO)[-1]))
        self.assertFalse((self.ws / "u.obj").exists())

    def test_output_outside_workspace_is_refused(self):
        self.assertTrue(model3d.t_make_voxel("cube", "../evil.obj", size=1).startswith("Ошибка"))
        self.assertFalse((self.tmp / "evil.obj").exists())


if __name__ == "__main__":
    unittest.main()
