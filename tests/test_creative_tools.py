"""Creative 3D and pixel-art tools; external programs and APIs are mocked."""
import builtins
import pathlib
import subprocess
import zlib
from unittest import mock

from pcagent import api_core, fileops, generative3d, pixelart, registry, shell, state
from tests.unit_base import UnitCase


class Blender(UnitCase):
    def test_runs_confirmed_script_from_workspace_and_removes_temp_file(self):
        state.CFG["confirm_mode"] = "all"
        result = subprocess.CompletedProcess([], 0, stdout="rendered", stderr="")
        with mock.patch.object(shell.shutil, "which", return_value="/usr/bin/blender"), \
                mock.patch.object(fileops, "confirm", return_value=True) as confirm, \
                mock.patch.object(shell.subprocess, "run", return_value=result) as run:
            response = shell.t_run_blender("print('rendered')")

        self.assertIn("rendered", response)
        confirm.assert_called_once()
        confirmation = confirm.call_args.args[1]
        self.assertIn("без изоляции ОС", confirmation)
        self.assertIn("может читать и менять доступные пользователю файлы", confirmation)
        self.assertIn("print('rendered')", confirmation)
        args, kwargs = run.call_args
        self.assertEqual(args[0][:2], ["/usr/bin/blender", "--background"])
        self.assertEqual(args[0][2], "--python")
        script = pathlib.Path(args[0][3])
        self.assertEqual(script.parent, self.ws)
        self.assertFalse(script.exists())
        self.assertEqual(kwargs["cwd"], str(state.WS))
        self.assertEqual(kwargs["timeout"], 900)

    def test_missing_blender_is_explained_without_running_script(self):
        with mock.patch.object(shell.shutil, "which", return_value=None), \
                mock.patch.object(fileops, "confirm") as confirm, \
                mock.patch.object(shell.subprocess, "run") as run:
            response = shell.t_run_blender("print('hello')")
        self.assertIn("Blender не найден в PATH", response)
        confirm.assert_not_called()
        run.assert_not_called()

    def test_declined_blender_run_does_not_create_script(self):
        with mock.patch.object(shell.shutil, "which", return_value="/usr/bin/blender"), \
                mock.patch.object(fileops, "confirm", return_value=False), \
                mock.patch.object(shell.subprocess, "run") as run:
            response = shell.t_run_blender("print('hello')")
        self.assertIn("отклонил", response)
        self.assertEqual(list(self.ws.glob(".agent_blender_*.py")), [])
        run.assert_not_called()

    def test_oversized_script_is_rejected_before_confirmation(self):
        with mock.patch.object(shell.shutil, "which", return_value="/usr/bin/blender"), \
                mock.patch.object(fileops, "confirm") as confirm, \
                mock.patch.object(shell.subprocess, "run") as run:
            response = shell.t_run_blender("x" * (shell.BLENDER_SCRIPT_LIMIT + 1))
        self.assertIn("слишком большой для безопасной проверки", response)
        confirm.assert_not_called()
        run.assert_not_called()


class PixelArt(UnitCase):
    def test_creates_png_in_assets(self):
        with mock.patch.object(fileops, "confirm", return_value=True):
            response = pixelart.t_create_pixel_art("огненный герой", 16, 24)
        self.assertIn("Пиксель-арт создан: assets/pixel-art-", response)
        name = response.splitlines()[0].split(": ", 1)[1]
        data = (self.ws / name).read_bytes()
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual((int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")), (16, 24))

    def test_png_fallback_works_without_pillow(self):
        original_import = builtins.__import__

        def without_pillow(name, *args, **kwargs):
            if name == "PIL":
                raise ImportError("Pillow omitted")
            return original_import(name, *args, **kwargs)

        pixels = [(20, 40, 60, 255)] * 64
        with mock.patch("builtins.__import__", side_effect=without_pillow):
            data = pixelart._png_bytes(8, 8, pixels)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual((int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")), (8, 8))
        offset, raw = 8, b""
        while offset < len(data):
            size = int.from_bytes(data[offset:offset + 4], "big")
            kind = data[offset + 4:offset + 8]
            if kind == b"IDAT":
                raw += data[offset + 8:offset + 8 + size]
            offset += size + 12
        self.assertEqual(len(zlib.decompress(raw)), 8 * (1 + 8 * 4))

    def test_rejects_output_outside_workspace(self):
        response = pixelart.t_create_pixel_art("tree", 16, 16, "../outside.png")
        self.assertIn("за пределами рабочей папки", response)

    def test_texture_kind_and_palette_are_selectable(self):
        colors = pixelart._pixels("sprite", 16, 16, "texture", "fire", "classic")
        self.assertTrue(all(color[3] == 255 for color in colors))
        self.assertLessEqual({color[:3] for color in colors}, set(pixelart.PALETTES["fire"]))
        self.assertIn("Неизвестная палитра", pixelart.t_create_pixel_art("hero", palette="unknown"))

    def test_outlined_sprite_adds_a_dark_outline(self):
        classic = pixelart._pixels("hero", 24, 24, "sprite", "pastel", "classic")
        outlined = pixelart._pixels("hero", 24, 24, "sprite", "pastel", "outlined")
        self.assertGreater(sum(color[3] == 255 for color in outlined),
                           sum(color[3] == 255 for color in classic))
        self.assertIn((12, 14, 22, 255), outlined)


class ModelGeneration(UnitCase):
    def test_creates_glb_from_meshy_result_and_registers_undo(self):
        state.CFG["creative_3d"] = {"provider": "meshy", "meshy_api_key": "test-key"}
        glb = b"glTF" + b"\x02\x00\x00\x00" + b"\x0c\x00\x00\x00"
        with mock.patch.object(fileops, "confirm", return_value=True), \
                mock.patch.object(generative3d, "_meshy", return_value="https://assets.meshy.ai/model.glb") as mesh, \
                mock.patch.object(generative3d, "_download_glb", return_value=glb):
            response = generative3d.t_generate_3d_model("low-poly tree", output="assets/tree.glb")
        self.assertIn("assets/tree.glb", response)
        self.assertEqual((self.ws / "assets" / "tree.glb").read_bytes(), glb)
        self.assertEqual(mesh.call_args.args[0], "low-poly tree")
        self.assertIn("file", [record["kind"] for record in state.UNDO.values()])

    def test_missing_api_key_does_not_prompt_or_call_provider(self):
        state.CFG["creative_3d"] = {"provider": "meshy"}
        with mock.patch.object(fileops, "confirm") as confirm, \
                mock.patch.object(generative3d, "_meshy") as mesh:
            response = generative3d.t_generate_3d_model("tree")
        self.assertIn("Не настроен API-ключ Meshy", response)
        confirm.assert_not_called()
        mesh.assert_not_called()

    def test_api_errors_are_readable_and_bounded(self):
        error = generative3d._api_error({"message": "  provider   failed\nwith detail "})
        self.assertEqual(error, "provider failed with detail")
        self.assertEqual(len(generative3d._api_error("x" * 1000)), 500)


class CreativeSettings(UnitCase):
    def test_saves_provider_and_keys_without_returning_secrets(self):
        with mock.patch.object(api_core.config, "save_cfg") as save:
            response, status = api_core.api_creative_3d({
                "provider": "replicate",
                "replicate_api_key": "secret-token",
                "replicate_model": "owner/model",
            })
        self.assertEqual(status, 200)
        self.assertTrue(response["replicate_configured"])
        self.assertNotIn("secret-token", str(response))
        self.assertEqual(state.CFG["creative_3d"]["replicate_api_key"], "secret-token")
        save.assert_called_once()

    def test_invalid_settings_are_rejected_without_partial_mutation(self):
        state.CFG["creative_3d"] = {"provider": "meshy"}
        before = dict(state.CFG["creative_3d"])
        with mock.patch.object(api_core.config, "save_cfg") as save:
            response, status = api_core.api_creative_3d({
                "provider": "replicate",
                "meshy_api_key": "new-key",
                "replicate_model": "not-a-model",
            })
        self.assertEqual(status, 400)
        self.assertEqual(state.CFG["creative_3d"], before)
        save.assert_not_called()

    def test_creative_tools_are_registered(self):
        tools = {item["function"]["name"] for item in registry.TOOLS}
        for name in ("run_blender", "generate_3d_model", "create_pixel_art"):
            self.assertIn(name, tools)
            self.assertIn(name, registry.IMPL)
        art = next(item for item in registry.TOOLS if item["function"]["name"] == "create_pixel_art")
        props = art["function"]["parameters"]["properties"]
        self.assertEqual(props["kind"]["enum"], ["auto", "sprite", "texture"])
        self.assertIn("neon", props["palette"]["enum"])
