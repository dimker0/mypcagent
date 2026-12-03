# -*- coding: utf-8 -*-
"""Правила проекта: AGENTS.md и .pcrules попадают в системный промпт перед базовым текстом; лимит 4000 символов;
файл, созданный агентом или пользователем, виден в следующем задании."""
import os
import pathlib
import unittest

from pcagent import prompts
from tests.fakes import FakeLLM
from tests.harness import AgentCase
from tests.unit_base import UnitCase

BASE_START = "Ты — ПК-агент, Senior Game Developer"


class PromptUnit(UnitCase):
    def test_rules_come_before_base_prompt(self):
        (self.ws / "AGENTS.md").write_text("МАРКЕР_ПРАВИЛО: отвечай кратко\n", encoding="utf-8")
        s = prompts.system_prompt()
        self.assertTrue(s.startswith("ПРАВИЛА ПРОЕКТА"), s[:60])
        self.assertLess(s.index("МАРКЕР_ПРАВИЛО"), s.index(BASE_START))

    def test_pcrules_is_read_too_and_order_is_fixed(self):
        (self.ws / ".pcrules").write_text("ИЗ_PCRULES\n", encoding="utf-8")
        (self.ws / "AGENTS.md").write_text("ИЗ_AGENTS\n", encoding="utf-8")
        text, files = prompts.project_rules()
        self.assertEqual(files, ["AGENTS.md", ".pcrules"])
        self.assertLess(text.index("ИЗ_AGENTS"), text.index("ИЗ_PCRULES"))

    def test_limit_is_4000_characters(self):
        (self.ws / "AGENTS.md").write_text("а" * 9000, encoding="utf-8")
        text, _ = prompts.project_rules()
        body = text.split("--- AGENTS.md ---\n", 1)[1]
        self.assertLessEqual(len(body.split("\n\n")[0]), prompts.RULES_LIMIT + 60)
        self.assertIn("обрезаны до 4000", text)

    def test_no_rules_no_block(self):
        self.assertEqual(prompts.project_rules(), ("", []))
        self.assertTrue(prompts.system_prompt().startswith(BASE_START))

    def test_old_appended_position_is_gone(self):
        (self.ws / "AGENTS.md").write_text("ПРАВИЛО_ОДИН_РАЗ\n", encoding="utf-8")
        self.assertEqual(prompts.system_prompt().count("ПРАВИЛО_ОДИН_РАЗ"), 1)

    def test_game_development_and_3d_are_primary_specialties(self):
        prompt = prompts.system_prompt()
        self.assertIn("GameDev", prompt)
        self.assertIn("3D", prompt)
        for requirement in ("стартовый экран", "паузу", "сохранение прогресса",
                            "мобильные экраны", "свет, тени", "Three.js", "Blender Python API"):
            self.assertIn(requirement, prompt)


class RulesThroughAgent(AgentCase):
    def setUp(self):
        super().setUp()
        self.ws = pathlib.Path(self.ws)

    def _agent(self):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, "rulesmaker")
        a.post("auto", {"value": True})
        return a, llm

    def test_file_created_by_the_agent_is_seen_in_the_next_task(self):
        a, llm = self._agent()
        a.clear()
        a.post("chat", {"message": "создай правила проекта"})
        self.assertTrue(a.wait_idle(15))
        self.assertTrue(os.path.exists(os.path.join(self.ws, "AGENTS.md")), "агент должен был создать файл правил")
        a.clear()
        a.post("chat", {"message": "сделай следующий шаг"})
        self.assertTrue(a.wait_idle(15))
        system = llm.requests[-1]["messages"][0]["content"]
        self.assertIn("ПРАВИЛО_ОТ_АГЕНТА: всегда пиши тесты", system, "агент не увидел файл, который сам создал")
        self.assertTrue(system.startswith("ПРАВИЛА ПРОЕКТА"))

    def test_file_created_by_the_user_is_seen_immediately(self):
        (self.ws / "AGENTS.md").write_text("ПРАВИЛО_ОТ_ПОЛЬЗОВАТЕЛЯ: без комментариев\n", encoding="utf-8")
        a, llm = self._agent()
        a.clear()
        a.post("chat", {"message": "привет"})
        self.assertTrue(a.wait_idle(15))
        self.assertIn("ПРАВИЛО_ОТ_ПОЛЬЗОВАТЕЛЯ", llm.requests[0]["messages"][0]["content"])

    def test_rules_button_creates_file_and_agent_sees_it(self):
        a, llm = self._agent()
        a.post("rules", {})
        self.assertTrue(os.path.exists(os.path.join(self.ws, "AGENTS.md")))
        a.clear()
        a.post("chat", {"message": "привет"})
        self.assertTrue(a.wait_idle(15))
        self.assertIn("Отвечай по-русски", llm.requests[0]["messages"][0]["content"])


if __name__ == "__main__":
    unittest.main()
