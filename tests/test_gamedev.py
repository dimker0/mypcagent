"""Tests for optional browser playtests, generated UI kits, and Godot exports."""
import pathlib
import json
import subprocess
import sys
import types
from unittest import mock

from pcagent import fileops, gamedev, state
from tests.unit_base import UnitCase


class Playtest(UnitCase):
    def test_playtest_captures_three_stages_keys_and_browser_errors(self):
        game = self.ws / "game.html"
        game.write_text("<html></html>", encoding="utf-8")
        page = _FakePage()
        browser = _FakeBrowser(page)
        playwright = types.ModuleType("playwright")
        sync_api = types.ModuleType("playwright.sync_api")
        sync_api.sync_playwright = lambda: _FakePlaywright(browser)

        with mock.patch.object(gamedev.pagepreview, "make_preview",
                               return_value=("http://127.0.0.1:8000/", "game.html", [])), \
                mock.patch.dict(sys.modules, {"playwright": playwright, "playwright.sync_api": sync_api}):
            report = gamedev.t_playtest_game("game.html")

        self.assertIn("Ошибок console: 1; ошибок страницы: 1.", report)
        self.assertIn("console failure", report)
        self.assertIn("game failure", report)
        self.assertEqual(len(list((self.ws / ".agent_shots").glob("playtest-*.png"))), 3)
        self.assertEqual(len([item for item in self.items if item["role"] == "image"]), 3)
        self.assertEqual(page.keyboard.keys, ["ArrowRight", "ArrowUp", "Space", "ArrowLeft",
                                              "ArrowDown", "Space", "ArrowRight", "Space"])
        self.assertEqual(browser.closed, 1)

    def test_playtest_reports_missing_optional_playwright_and_rejects_escape(self):
        (self.ws / "game.html").write_text("<html></html>", encoding="utf-8")
        with mock.patch.object(gamedev.pagepreview, "make_preview",
                               return_value=("http://127.0.0.1/", "game.html", [])), \
                mock.patch.dict(sys.modules, {"playwright": None, "playwright.sync_api": None}):
            response = gamedev.t_playtest_game("game.html")
        self.assertIn("Playwright не установлен", response)
        self.assertIn("без зависимостей", response)
        self.assertIn("пределами рабочей папки", gamedev.t_playtest_game("../outside.html"))


class UIKits(UnitCase):
    def test_generates_confined_css_and_svg_assets_after_confirmation(self):
        with mock.patch.object(fileops, "confirm", return_value=True) as confirm:
            response = gamedev.t_generate_ui_kit("cyberpunk")
        self.assertIn("assets/ui-kit (cyberpunk; CSS и 4 SVG-иконки)", response)
        self.assertIn("--ui-accent: #38f5ed", (self.ws / "assets/ui-kit/theme.css").read_text())
        icon = (self.ws / "assets/ui-kit/icons/play.svg").read_text()
        self.assertIn("<svg", icon)
        self.assertIn("#38f5ed", icon)
        self.assertEqual(len(state.UNDO), 5)
        confirm.assert_called_once()

    def test_rejects_unknown_style_and_paths_outside_assets(self):
        with mock.patch.object(fileops, "confirm") as confirm:
            self.assertIn("Стиль должен быть", gamedev.t_generate_ui_kit("unknown"))
            self.assertIn("подпапку рабочей assets/", gamedev.t_generate_ui_kit("dark", "generated"))
        confirm.assert_not_called()


class GodotBuild(UnitCase):
    def setUp(self):
        super().setUp()
        self.project = self.ws / "game"
        self.project.mkdir()
        (self.project / "project.godot").write_text("[application]", encoding="utf-8")

    def test_runs_confirmed_headless_export_with_safe_project_paths(self):
        result = subprocess.CompletedProcess([], 0, stdout="export complete", stderr="")
        with mock.patch.object(gamedev.shutil, "which", side_effect=[None, "/usr/bin/godot4"]), \
                mock.patch.object(fileops, "confirm", return_value=True) as confirm, \
                mock.patch.object(gamedev.subprocess, "run", return_value=result) as run:
            response = gamedev.t_godot_build("game", "Linux", "game/build/game.x86_64")

        self.assertIn("Сборка Godot завершена: game/build/game.x86_64", response)
        self.assertIn("export complete", response)
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["/usr/bin/godot4", "--headless", "--path", str(self.project),
                                   "--export-release", "Linux", str(self.project / "build/game.x86_64")])
        self.assertEqual(kwargs["cwd"], str(self.project))
        self.assertEqual(kwargs["timeout"], 1200)
        self.assertIn("может выполнять editor-скрипты", confirm.call_args.args[1])
        self.assertTrue((self.project / "build").is_dir())

    def test_missing_godot_and_declined_or_escaping_builds_never_run(self):
        with mock.patch.object(gamedev.shutil, "which", return_value=None), \
                mock.patch.object(fileops, "confirm") as confirm, \
                mock.patch.object(gamedev.subprocess, "run") as run:
            self.assertIn("Godot CLI не найден", gamedev.t_godot_build("game", "Linux", "game/out.bin"))
            self.assertIn("за пределами рабочей папки", gamedev.t_godot_build("game", "Linux", "../outside.bin"))
            confirm.assert_not_called()
            run.assert_not_called()

        with mock.patch.object(gamedev.shutil, "which", return_value="/usr/bin/godot"), \
                mock.patch.object(fileops, "confirm", return_value=False), \
                mock.patch.object(gamedev.subprocess, "run") as run:
            self.assertIn("отклонил", gamedev.t_godot_build("game", "Linux", "game/out.bin"))
        run.assert_not_called()


class GameDevWorkbench(UnitCase):
    def test_tool_status_and_narrow_html_checks_are_explicit(self):
        tools = gamedev.check_gamedev_tools()
        self.assertEqual(set(tools), {"playwright", "chromium", "godot", "blender"})
        (self.ws / "game.html").write_text('<script src="missing.js"></script>', encoding="utf-8")
        report = gamedev.t_gamedev_checks(["game.html"])
        self.assertTrue(report["failed"])
        self.assertIn("missing.js", report["failed"][0]["reason"])

    def test_start_and_stop_html_preview(self):
        (self.ws / "game.html").write_text("<html><body>game</body></html>", encoding="utf-8")
        started = gamedev.t_start_game_project("game.html", "html")
        self.assertIn("Проект запущен:", started)
        status = gamedev.t_gamedev_status()
        self.assertEqual(status["status"], "running")
        self.assertIn("127.0.0.1", status["url"])
        self.assertIn("Процесс остановлен", gamedev.t_stop_game_project())

    def test_godot_launch_requires_confirmation_and_runs_without_shell(self):
        project = self.ws / "game"
        project.mkdir()
        (project / "project.godot").write_text("[application]", encoding="utf-8")

        class FakeProcess:
            pid = 321
            stdout = None
            stderr = None
            def poll(self): return None
            def terminate(self): pass
            def wait(self, timeout=None): return 0
            def kill(self): pass
            def communicate(self, timeout=None): return "", ""

        with mock.patch.object(gamedev.shutil, "which", side_effect=lambda name: "/usr/bin/godot"
                               if name in ("godot", "godot4") else None), \
                mock.patch.object(fileops, "confirm", return_value=True) as confirm, \
                mock.patch.object(gamedev.subprocess, "Popen", return_value=FakeProcess()) as popen:
            response = gamedev.t_start_game_project("game", "godot")

        self.assertIn("PID 321", response)
        popen.assert_called_once()
        self.assertFalse(popen.call_args.kwargs["shell"]) if "shell" in popen.call_args.kwargs else None
        confirm.assert_called_once()

    def test_save_scene_creates_sidecar_and_never_changes_glb(self):
        glb = self.ws / "assets" / "hero.glb"
        glb.parent.mkdir()
        original = b"original-glb"
        glb.write_bytes(original)
        scene = {"objects": [{"name": "Hero", "position": [1, 2, 3],
                              "rotation": [0, 90, 0], "scale": [1, 1, 1]}],
                 "camera": {"position": [3, 2, 4]}}
        with mock.patch.object(fileops, "confirm", return_value=True):
            response = gamedev.t_save_scene("assets/hero.glb", scene)
        self.assertIn("GLB не изменён", response)
        self.assertEqual(glb.read_bytes(), original)
        sidecars = list((self.ws / ".agent_scenes").glob("*.scene.json"))
        self.assertEqual(len(sidecars), 1)
        saved = json.loads(sidecars[0].read_text(encoding="utf-8"))
        self.assertEqual(saved["asset"], "assets/hero.glb")
        self.assertEqual(saved["objects"][0]["position"], [1, 2, 3])


class _FakeKeyboard:
    def __init__(self):
        self.keys = []

    def press(self, key):
        self.keys.append(key)


class _FakePage:
    def __init__(self):
        self.keyboard = _FakeKeyboard()
        self.handlers = {}

    def on(self, name, callback):
        self.handlers[name] = callback
        if name == "console":
            callback(types.SimpleNamespace(type="error", text="console failure"))
        elif name == "pageerror":
            callback(RuntimeError("game failure"))

    def goto(self, *args, **kwargs):
        pass

    def wait_for_timeout(self, _):
        pass

    def screenshot(self, path, **kwargs):
        pathlib.Path(path).write_bytes(b"test screenshot")


class _FakeBrowser:
    def __init__(self, page):
        self.page = page
        self.closed = 0

    def new_page(self, **kwargs):
        return self.page

    def close(self):
        self.closed += 1


class _FakeChromium:
    def __init__(self, browser):
        self.browser = browser

    def launch(self, **kwargs):
        return self.browser


class _FakePlaywright:
    def __init__(self, browser):
        self.chromium = _FakeChromium(browser)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass
