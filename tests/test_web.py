# -*- coding: utf-8 -*-
"""Веб-интерфейс: файлы страницы, синтаксис скриптов, предпросмотр и его защита."""
import json
import pathlib
import re
import shutil
import subprocess
import unittest
import urllib.error
import urllib.request

from tests.fakes import FakeLLM
from tests.harness import AgentCase, ROOT

WEB = ROOT / "pcagent" / "web"


class StaticFiles(unittest.TestCase):
    def test_context_budget_slider_has_presets_edges_and_descriptions(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="token-budget"', page)
        self.assertIn('id="token-budget-description"', page)
        self.assertIn('min="0"', page)
        self.assertIn('max="9"', page)
        self.assertIn('<span>100</span>', page)
        self.assertIn('<span>1M</span>', page)
        for text in ("Минимум:", "Экономно:", "Баланс:", "Максимум:"):
            self.assertIn(text, js)
        self.assertIn("1000000", js)

    def test_all_elements_used_by_script_exist_in_page(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        ids = set(re.findall(r'id="([\w-]+)"', page))
        used = set(re.findall(r"\$\('#([\w-]+)'\)", js)) | {u.lstrip("#") for u in re.findall(r"\['(#[\w-]+)'", js)}
        self.assertEqual(sorted(used - ids), [], "скрипт обращается к несуществующим элементам")
        dups = [i for i in ids if page.count(f'id="{i}"') > 1]
        self.assertEqual(dups, [], "повторяющиеся id")
        self.assertIn("__TOKEN__", page)
        self.assertIn("/static/app.js", page)

    def test_workspace_editor_and_terminal_controls_are_wired(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        for element_id in ("workbench", "editor-panel", "editor-content", "editor-save",
                           "editor-new", "terminal-panel", "terminal-tab"):
            self.assertIn(f'id="{element_id}"', page)
        self.assertIn("editor_read", js)
        self.assertIn("editor_save", js)
        self.assertIn("workbenchShow('terminal')", js)

    def test_task_summary_offers_group_undo(self):
        js = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("task-undo", js)
        self.assertIn("api('undo',{task_id:", js)
        self.assertIn("it.undo_task", js)

    def test_pixel_art_dialog_exposes_size_type_palette_and_style(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        for element_id in ("pixelart-prompt", "pixelart-width", "pixelart-height",
                           "pixelart-kind", "pixelart-palette", "pixelart-style"):
            self.assertIn(f'id="{element_id}"', page)
        for option in ("value=\"texture\"", "value=\"neon\"", "value=\"outlined\""):
            self.assertIn(option, page)
        self.assertIn("create_pixel_art", js)
        self.assertIn("Открыть GLB", js)

    def test_assets_gallery_and_model_viewer_are_wired(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        for element_id in ("assets-view", "assets-grid", "assets-refresh", "assets-search",
                           "asset-viewer", "asset-model-stage", "asset-model-canvas",
                           "asset-save-scene", "asset-model-objects"):
            self.assertIn(f'id="{element_id}"', page)
        self.assertIn('data-section="assets"', page)
        self.assertIn("assets_list", js)
        self.assertIn("import('three')", js)
        self.assertIn("closeAssetViewer", js)

    def test_gamedev_workbench_controls_and_checks_are_wired(self):
        page = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        for element_id in ("gamedev-view", "gamedev-path", "gamedev-type",
                           "gamedev-start", "gamedev-reload", "gamedev-stop",
                           "gamedev-playtest", "gamedev-checks", "gamedev-log",
                           "gamedev-tools-status", "gamedev-tool-install",
                           "gamedev-playtest-details", "gamedev-console-errors",
                           "gamedev-page-errors", "gamedev-shots"):
            self.assertIn(f'id="{element_id}"', page)
        self.assertIn('data-section="gamedev"', page)
        self.assertIn("gamedev_start", js)
        self.assertIn("gamedev_status", js)
        self.assertIn("gamedev_playtest", js)
        self.assertIn("gamedev_save_scene", js)
        self.assertIn("Raycaster", js)
        self.assertIn("gamedev_install", js)

    @unittest.skipUnless(shutil.which("node"), "node не установлен")
    def test_javascript_syntax(self):
        r = subprocess.run(["node", "--check", str(WEB / "app.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_module_imports_on_its_own(self):
        """Модули ссылаются друг на друга по кругу: каждый должен загружаться и в одиночку."""
        for f in sorted((ROOT / "pcagent").glob("*.py")):
            if f.stem == "__init__":
                continue
            r = subprocess.run([__import__("sys").executable, "-c", f"import pcagent.{f.stem}"], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{f.stem}: {r.stderr[-300:]}")

    def test_registry_is_consistent(self):
        from pcagent import registry, routes
        tools = {t["function"]["name"] for t in registry.TOOLS}
        self.assertTrue(tools <= set(registry.IMPL), "у инструмента нет реализации: " + str(tools - set(registry.IMPL)))
        for name, fn in routes.ROUTES.items():
            self.assertTrue(callable(fn), name)
        self.assertGreaterEqual(len(routes.ROUTES), 40)


class Server(AgentCase):
    def test_static_serving_and_traversal(self):
        a = self.start()
        for name, ctype in (("app.js", "javascript"), ("style.css", "text/css")):
            r = urllib.request.urlopen(f"{a.base}/static/{name}")
            self.assertEqual(r.status, 200)
            self.assertIn(ctype, r.headers["Content-Type"])
        for bad in ("../state.py", "other.py", "..%2fstate.py"):
            with self.assertRaises(urllib.error.HTTPError, msg=bad) as ctx:
                urllib.request.urlopen(f"{a.base}/static/{bad}")
            self.assertEqual(ctx.exception.code, 404)
        page = urllib.request.urlopen(a.base + "/").read().decode()
        self.assertNotIn("__TOKEN__", page)

    def test_asset_listing_and_authenticated_file_serving_are_confined(self):
        import os

        assets = pathlib.Path(self.ws) / "assets"
        nested = assets / "textures"
        nested.mkdir(parents=True)
        (nested / "hero sprite.png").write_bytes(b"png-test")
        (assets / "ship.glb").write_bytes(b"glb-test")
        (assets / "ignored.txt").write_text("not an asset", encoding="utf-8")
        outside_assets = pathlib.Path(self.ws) / "outside.png"
        outside_assets.write_bytes(b"outside")
        linked = assets / "linked.png"
        try:
            os.symlink(outside_assets, linked)
        except (OSError, NotImplementedError):
            linked = None

        agent = self.start()
        response = agent.post("assets_list")
        self.assertEqual({item["path"] for item in response["assets"]},
                         {"assets/textures/hero sprite.png", "assets/ship.glb"})
        self.assertFalse(response["truncated"])

        url = agent.base + "/assets/textures/hero%20sprite.png?t=" + agent.token
        image = urllib.request.urlopen(url)
        self.assertEqual(image.status, 200)
        self.assertEqual(image.headers["Content-Type"], "image/png")
        self.assertEqual(image.read(), b"png-test")
        model = urllib.request.urlopen(agent.base + "/assets/ship.glb?t=" + agent.token)
        self.assertEqual(model.headers["Content-Type"], "model/gltf-binary")
        self.assertEqual(model.read(), b"glb-test")

        for bad_url in (agent.base + "/assets/ship.glb", agent.base + "/assets/%2e%2e/README.md?t=" + agent.token):
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(bad_url)
        if linked is not None:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(agent.base + "/assets/linked.png?t=" + agent.token)
            self.assertEqual(ctx.exception.code, 403)

    def test_preview_injects_error_catcher_and_blocks_traversal(self):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, "script")
        a.post("auto", {"value": True})
        a.clear()
        a.post("chat", {"message": "сделай страницу"})
        self.assertTrue(a.wait_idle())
        url = a.items("link")[0]["url"]
        page = urllib.request.urlopen(url).read().decode()
        self.assertIn("/__log", page, "перехватчик ошибок не вставлен")
        base = "/".join(url.split("/")[:3])
        req = urllib.request.Request(base + "/__log", data=json.dumps({"m": "TypeError: x"}).encode(), method="POST")
        self.assertEqual(urllib.request.urlopen(req).status, 204)
        self.assertTrue(a.wait(lambda: any(e["type"] == "preview_errors" and e["count"] == 1 for e in a.events)))
        for bad in ("/..%2f..%2fetc/passwd", "/%2e%2e/%2e%2e/etc/passwd"):
            with self.assertRaises(urllib.error.HTTPError, msg=bad) as ctx:
                urllib.request.urlopen(base + bad)
            self.assertIn(ctx.exception.code, (403, 404))
        # чужой сайт не может слать «ошибки» с другого адреса
        req = urllib.request.Request(base + "/__log", data=b'{"m":"x"}', method="POST", headers={"Origin": "http://evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        self.assertEqual(ctx.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
