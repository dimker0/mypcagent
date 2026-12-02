# -*- coding: utf-8 -*-
"""Настраиваемый проверяющий проход: модель проверки и набор критериев из настроек, галочки в интерфейсе."""
import os
import unittest

from pcagent import agent, prompts, state
from tests.fakes import FakeLLM
from tests.harness import AgentCase
from tests.unit_base import UnitCase


class ReviewUnit(UnitCase):
    def test_defaults_match_old_behaviour(self):
        self.assertEqual(state.DEFAULT_REVIEW_MODEL, "cloud")
        self.assertEqual(agent.review_criteria(), ["errors", "task"])

    def test_unknown_criteria_are_dropped(self):
        state.CFG["review_criteria"] = ["errors", "несуществующий", "style"]
        self.assertEqual(agent.review_criteria(), ["errors", "style"])

    def test_prompt_contains_only_chosen_criteria(self):
        p = prompts.review_prompt("задание", ["a.py"], ["security"])
        self.assertIn(state.REVIEW_CRITERIA["security"], p)
        self.assertNotIn(state.REVIEW_CRITERIA["style"], p)
        self.assertIn("a.py", p)
        self.assertIn("[ПРОВЕРКА]", p)
        self.assertIn("не выбраны", prompts.review_prompt("задание", ["a.py"], []))

    def test_reviewer_choice(self):
        profs = {"cloud": {"provider": "C", "model": "c"}, "local": {"provider": "L", "model": "l"}}
        state.CFG["profiles"] = profs
        state.ACTIVE = profs["local"]
        self.assertIs(agent.review_reviewer()[0], profs["cloud"])
        state.CFG["review_model"] = "local"
        self.assertIs(agent.review_reviewer()[0], profs["local"])
        state.CFG["review_model"] = "same"
        self.assertIs(agent.review_reviewer()[0], profs["local"])
        state.CFG["review_model"] = "gone"
        reviewer, note = agent.review_reviewer()
        self.assertIs(reviewer, profs["local"])
        self.assertIn("не подключена", note)

    def test_cloud_default_falls_back_with_note_when_missing(self):
        state.CFG["profiles"] = {"local": {"provider": "L", "model": "l"}}
        state.ACTIVE = state.CFG["profiles"]["local"]
        reviewer, note = agent.review_reviewer()
        self.assertIs(reviewer, state.ACTIVE)
        self.assertTrue(note)


class ReviewThroughAgent(AgentCase):
    def _agent(self):
        cloud = self.serve(FakeLLM("cloud"))
        local = self.serve(FakeLLM("local"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, cloud, "native")
        a.post("local_setup", {"base_url": f"127.0.0.1:{local.port}", "model": "native"})
        a.post("auto", {"value": True})
        a.post("verify", {"value": True})
        return a, cloud, local

    def _review_request(self, llm):
        for req in llm.requests:
            last = req["messages"][-1]
            if isinstance(last.get("content"), str) and last["content"].startswith("[ПРОВЕРКА]"):
                return last["content"]
        return None

    def test_chosen_model_and_criteria_are_used(self):
        a, cloud, local = self._agent()
        self.assertEqual(a.post("review_set", {"model": "local", "criteria": ["visual", "tests"]})["model"], "local")
        a.clear()
        a.post("chat", {"message": "создай заметку"})
        self.assertTrue(a.wait_idle(20))
        self.assertIsNotNone(self._review_request(local), "проверку должна делать выбранная модель")
        self.assertIsNone(self._review_request(cloud))
        prompt = self._review_request(local)
        self.assertIn(state.REVIEW_CRITERIA["visual"], prompt)
        self.assertIn(state.REVIEW_CRITERIA["tests"], prompt)
        self.assertNotIn(state.REVIEW_CRITERIA["security"], prompt)
        self.assertTrue(any("Проверяющий проход" in n and "Внешний вид" in n for n in a.notes()))

    def test_empty_criteria_skips_review(self):
        a, cloud, local = self._agent()
        a.post("review_set", {"criteria": []})
        a.clear()
        a.post("chat", {"message": "создай заметку"})
        self.assertTrue(a.wait_idle(20))
        self.assertIsNone(self._review_request(cloud))
        self.assertIsNone(self._review_request(local))
        self.assertTrue(any("пропущен: не выбраны критерии" in n for n in a.notes()))

    def test_api_validation(self):
        a, _, _ = self._agent()
        self.assertEqual(a.post("review_set", {"model": "нет-такой"}).get("_status"), 400)
        self.assertEqual(a.post("review_set", {"criteria": ["bogus"]}).get("_status"), 400)
        r = a.post("review_set", {"criteria": ["style", "style"]})
        self.assertEqual(r["criteria"], ["style"], "дубликаты убираются")

    def test_settings_reach_the_interface(self):
        a, _, _ = self._agent()
        a.post("review_set", {"model": "same", "criteria": ["security"]})
        a.clear()
        a.post("reset", {})                                   # reset рассылает снимок состояния всем страницам
        self.assertTrue(a.wait(lambda: any(e["type"] == "snapshot" for e in a.events), 5))
        snap = [e for e in a.events if e["type"] == "snapshot"][-1]
        self.assertEqual(snap["review_model"], "same")
        self.assertEqual(snap["review_criteria"], ["security"])
        self.assertIn("security", snap["review_options"])
        self.assertIn("same", snap["review_profiles"])


if __name__ == "__main__":
    unittest.main()
