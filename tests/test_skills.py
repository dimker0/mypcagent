# -*- coding: utf-8 -*-
import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from pcagent import prompts, skills, skills_sync
from tests.unit_base import UnitCase


class SkillLoader(UnitCase):
    def setUp(self):
        super().setUp()
        self.skills_dir = skills.default_skills_dir()
        vendor = self.skills_dir / "vendor"
        sources = {
            "awesome-gamedev-agent-skills": (
                ("router", "Routes any game-development request", "router"),
                ("skills/pygame-core", "Pygame core gameplay", "pygame-core"),
                ("skills/phaser-core", "Phaser browser game", "phaser-core"),
                ("skills/threejs-scene-setup", "Three.js scene setup", "threejs-scene-setup"),
                ("skills/godot-2d-movement", "Godot 2D movement", "godot-2d-movement"),
                ("skills/godot-3d-essentials", "Godot 3D essentials", "godot-3d-essentials"),
                ("skills/godot-gdscript", "Godot GDScript", "godot-gdscript"),
            ),
            "taste-skill": (("skills/taste-skill", "Frontend visual design", "design-taste-frontend"),),
            "impeccable": ((".agents/skills/impeccable", "Frontend design review", "impeccable"),),
            "skills": (("skills", "Frontend engineering", "emil-design-eng"),),
            "ui-ux-pro-max-skill": (("cli/assets/skills", "Frontend interface styling", "ui-styling"),),
        }
        for repository, entries in sources.items():
            repo_root = vendor / repository
            repo_root.mkdir(parents=True)
            (repo_root / "LICENSE").write_text("Test license", encoding="utf-8")
            for path, description, name in entries:
                skill_dir = repo_root / path
                skill_dir.mkdir(parents=True, exist_ok=True)
                (skill_dir / "SKILL.md").write_text(
                    f"---\nname: {name}\ndescription: {description}\n---\n{name}\n",
                    encoding="utf-8",
                )

    def test_windows_prompt_recommends_cmd_commands(self):
        with mock.patch.object(prompts.platform, "system", return_value="Windows"):
            text = prompts.system_prompt()
        self.assertIn("cmd.exe", text)
        self.assertIn("findstr", text)
        self.assertIn("python или py", text)
        self.assertIn("а не python3", text)
        self.assertNotIn("используй ls, grep или which", text)

    def test_frontmatter_lists_and_nested_skills_are_loaded(self):
        d = Path(tempfile.mkdtemp(prefix="pca_skills_"))
        skill_dir = d / "nested" / "review"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: review\n"
            "description: Reviews code safely\n"
            "keywords:\n  - c++\n  - \"[review]\"\n---\n"
            "Проверяй синтаксис, тесты и регрессии.\n",
            encoding="utf-8",
        )
        found = skills.discover_skills(d)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["keywords"], ["c++", "[review]"])
        self.assertTrue(skills.matches_skill(found[0], "compile with C++"))
        self.assertTrue(skills.matches_skill(found[0], "please [review] this"))
        self.assertIn("Проверяй синтаксис", skills.skill_prompt("проведи code review", d))
        self.assertEqual(skills.route_skills("сложи два числа", d), [])

    def test_gamedev_upstream_router_and_engine_skills_load(self):
        cases = (
            ("Создай игру на Pygame", "pygame-core"),
            ("Создай браузерную игру на Phaser", "phaser-core"),
            ("Сделай 3D игру в Three.js", "threejs-scene-setup"),
            ("Собери Godot-проект для платформера", "godot-2d-movement"),
        )
        for task, discipline in cases:
            with self.subTest(task=task):
                selected = skills.route_skills(task)
                names = [item["name"] for item in selected]
                self.assertEqual(names[0], "router")
                self.assertIn(discipline, names)
                self.assertTrue(all(
                    skills._vendor_repository(item) == "awesome-gamedev-agent-skills"
                    for item in selected
                ))
        prompt = skills.skill_prompt("Создай игру на Pygame")
        self.assertIn("Routes any game-development request", prompt)
        self.assertIn("Скилл: pygame-core", prompt)

    def test_upstream_frontend_skills_load_for_frontend_task(self):
        selected = skills.route_skills("Build a responsive frontend page with a polished UI")
        sources = {skills._vendor_repository(item) for item in selected}
        self.assertTrue({"taste-skill", "impeccable", "skills", "ui-ux-pro-max-skill"}.issubset(sources))
        prompt = prompts.system_prompt("Build a responsive frontend page")
        for name in ("design-taste-frontend", "impeccable", "emil-design-eng", "ui-styling"):
            self.assertIn("Скилл: " + name, prompt)
        self.assertNotIn("Скилл: router", prompt)

    def test_unrelated_task_does_not_load_special_skills(self):
        text = prompts.system_prompt("прочитай файл и посчитай строки")
        self.assertNotIn("АКТИВНЫЕ SKILL.md", text)
        self.assertEqual(skills.route_skills("прочитай файл и посчитай строки"), [])

    def test_backend_task_does_not_load_frontend_skills(self):
        names = [s["name"] for s in skills.route_skills("Исправь SQL-запрос и API-сервис")]
        self.assertNotIn("impeccable", names)
        self.assertNotIn("design-taste-frontend", names)

    def test_vendored_skills_work_without_network(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network access attempted")):
            names = [s["name"] for s in skills.route_skills("Создай игру на Pygame")]
        self.assertIn("router", names)
        self.assertIn("pygame-core", names)
        self.assertEqual(
            {path.parent.name for path in (self.skills_dir / "vendor").glob("*/LICENSE")},
            {"awesome-gamedev-agent-skills", "taste-skill", "impeccable", "skills", "ui-ux-pro-max-skill"},
        )

    def test_failed_sync_keeps_existing_vendor_tree(self):
        license_file = self.skills_dir / "vendor" / "awesome-gamedev-agent-skills" / "LICENSE"
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            with self.assertRaises(skills_sync.SkillsSyncError):
                skills_sync.sync_skills()
        self.assertTrue(license_file.is_file())
        self.assertIn("router", [item["name"] for item in skills.route_skills("Создай игру")])

    def test_sync_extracts_skills_and_legal_files_only(self):
        archive_bytes = io.BytesIO()
        with zipfile.ZipFile(archive_bytes, "w") as archive:
            archive.writestr("source-main/LICENSE", "MIT License")
            archive.writestr("source-main/NOTICE", "Attribution")
            archive.writestr("source-main/router/SKILL.md", "---\nname: router\n---\n")
            archive.writestr("source-main/router/references/guide.md", "Keep skill references.")
            archive.writestr("source-main/tests/fixture.txt", "Exclude tests.")
        destination = Path(tempfile.mkdtemp(prefix="pca_vendor_")) / "source"
        skills_sync._extract_repository(
            archive_bytes.getvalue(), "owner", "source", destination, ("router",)
        )
        self.assertTrue((destination / "LICENSE").is_file())
        self.assertTrue((destination / "NOTICE").is_file())
        self.assertTrue((destination / "router" / "references" / "guide.md").is_file())
        self.assertFalse((destination / "tests" / "fixture.txt").exists())

    def test_sync_accepts_matching_hash_and_rejects_mismatch(self):
        archive_bytes = io.BytesIO()
        with zipfile.ZipFile(archive_bytes, "w") as archive:
            archive.writestr("source-main/LICENSE", "MIT License")
            archive.writestr("source-main/router/SKILL.md", "---\nname: router\n---\n")
        payload = archive_bytes.getvalue()
        source = {
            "owner": "owner",
            "repo": "source",
            "commit": "abc123",
            "sha256": hashlib.sha256(payload).hexdigest(),
            "include_paths": ["router"],
        }
        response = mock.MagicMock()
        response.read.return_value = payload
        response.__enter__.return_value = response
        with mock.patch.object(skills_sync, "UPSTREAMS", [source]), \
                mock.patch.object(skills_sync.urllib.request, "urlopen", return_value=response):
            self.assertEqual(skills_sync.sync_skills(), ["source"])
        installed_license = self.skills_dir / "vendor" / "source" / "LICENSE"
        self.assertTrue(installed_license.is_file())

        source["sha256"] = "0" * 64
        with mock.patch.object(skills_sync, "UPSTREAMS", [source]), \
                mock.patch.object(skills_sync.urllib.request, "urlopen", return_value=response):
            with self.assertRaises(skills_sync.SkillsSyncError):
                skills_sync.sync_skills()
        self.assertTrue(installed_license.is_file(), "ошибка хэша не должна менять кэш")


if __name__ == "__main__":
    unittest.main()
