# -*- coding: utf-8 -*-
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from pcagent import prompts, skills, skills_sync
from tests.unit_base import UnitCase


class SkillLoader(UnitCase):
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
            {path.parent.name for path in (skills.SKILLS_DIR / "vendor").glob("*/LICENSE")},
            {"awesome-gamedev-agent-skills", "taste-skill", "impeccable", "skills", "ui-ux-pro-max-skill"},
        )

    def test_failed_sync_keeps_existing_vendor_tree(self):
        license_file = skills.SKILLS_DIR / "vendor" / "awesome-gamedev-agent-skills" / "LICENSE"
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


if __name__ == "__main__":
    unittest.main()
