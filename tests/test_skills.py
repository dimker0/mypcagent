# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from pcagent import prompts, skills
from tests.unit_base import UnitCase


class SkillLoader(UnitCase):
    def test_skill_loads_for_matching_task_only(self):
        d = Path(tempfile.mkdtemp(prefix="pca_skills_"))
        skill_dir = d / "review"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            "---\nname: review\nkeywords: проверка кода, code review\n---\n"
            "Проверяй синтаксис, тесты и регрессии.\n",
            encoding="utf-8",
        )
        self.assertEqual(skills.route_skills("сделай проверка кода", d)[0]["name"], "review")
        self.assertEqual(skills.route_skills("сложи два числа", d), [])
        self.assertIn("Проверяй синтаксис", skills.skill_prompt("проведи code review", d))

    def test_gamedev_skill_activates_for_game_task(self):
        names = [s["name"] for s in skills.route_skills("Создай игру на Pygame")]
        self.assertIn("gamedev", names)
        for task in ("Создай браузерную игру на Phaser", "Сделай 3D игру в Three.js",
                     "Собери Godot-проект для платформера"):
            self.assertIn("gamedev", [s["name"] for s in skills.route_skills(task)])
        text = prompts.system_prompt("Создай игру на Pygame")
        self.assertIn("Скилл: gamedev", text)
        self.assertIn("Pygame для настольной 2D-игры", text)

    def test_design_skill_activates_for_frontend_task(self):
        names = [s["name"] for s in skills.route_skills("Сделай красивую frontend страницу и адаптивный UI")]
        self.assertIn("design", names)
        text = prompts.system_prompt("Сделай красивую frontend страницу")
        self.assertIn("Скилл: design", text)
        self.assertNotIn("Скилл: gamedev", text)

    def test_unrelated_task_does_not_load_special_skills(self):
        text = prompts.system_prompt("прочитай файл и посчитай строки")
        self.assertNotIn("АКТИВНЫЕ SKILL.md", text)
        self.assertNotIn("Правила gamedev", text)
        self.assertNotIn("Правила дизайна Taste", text)

    def test_backend_task_does_not_load_design_skill(self):
        names = [s["name"] for s in skills.route_skills("Исправь SQL-запрос и API-сервис")]
        self.assertNotIn("design", names)


if __name__ == "__main__":
    unittest.main()
