# -*- coding: utf-8 -*-
"""Защита от перерасхода и зависаний: бюджет токенов, зацикливание, «остановился не закончив», выключатель автопилота."""
import json
import os
import pathlib
import sys
import tempfile
import unittest

from pcagent import agent, prompts, state
from tests.fakes import FakeLLM
from tests.harness import AgentCase
from tests.unit_base import UnitCase


def home_with(cfg):
    """Папка «домашняя» с готовым config.json (так задаются task_budget и autopilot_enabled)."""
    home = tempfile.mkdtemp(prefix="pca_home_")
    d = pathlib.Path(home) / ".pc_agent"
    d.mkdir()
    (d / "config.json").write_text(json.dumps({"profiles": {}, **cfg}), encoding="utf-8")
    return home


def valid_pairs(messages):
    ids = set()
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            ids = {tc["id"] for tc in m["tool_calls"]}
        if m["role"] == "tool" and m["tool_call_id"] not in ids:
            return False
    return True


class Budget(AgentCase):
    def _agent(self, llm, model, cfg=None):
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"}, home=home_with(cfg or {}))
        self.cloud(a, llm, model)
        return a

    def _task(self, a):
        a.clear()
        self.assertTrue(a.post("chat", {"message": "создай файл"}).get("ok"))
        self.assertTrue(a.wait_idle(20), "агент не остановился")

    def test_task_continues_past_old_300k_hard_stop(self):
        llm = self.serve(FakeLLM("x"))
        a = self._agent(llm, "burn")                      # каждый запрос «стоит» 120 000 токенов
        self._task(a)
        self.assertGreaterEqual(len(llm.requests), 3)
        self.assertFalse(any("Остановлено" in i["text"] for i in a.items("error")))
        # новое задание не зависит от старого жёсткого лимита
        self._task(a)
        self.assertGreater(len(llm.requests), 3)
        self.assertTrue(valid_pairs(llm.requests[-1]["messages"]))

    def test_custom_budget_from_config(self):
        llm = self.serve(FakeLLM("x"))
        a = self._agent(llm, "burn", {"task_budget": 150000})
        self._task(a)
        self.assertGreater(len(llm.requests), 0)
        self.assertFalse(any("Остановлено" in i["text"] for i in a.items("error")))

    def test_budget_works_even_when_server_reports_no_usage(self):
        llm = self.serve(FakeLLM("x"))
        a = self._agent(llm, "burn-nousage", {"task_budget": 6000})
        self._task(a)
        self.assertGreater(len(llm.requests), 0, "без счётчика сервера задача продолжается")
        self.assertFalse(any("Остановлено" in t for t in [i["text"] for i in a.items("error")]))
        usage = [e for e in a.events if e["type"] == "usage"][-1]
        self.assertGreater(usage["prompt"], 3000)


class BudgetUnit(UnitCase):
    def test_check_budget_counts_since_task_start(self):
        state.USAGE.update({"prompt": 500_000, "completion": 10_000})
        state.TASK["start"] = 505_000
        agent.check_budget()
        state.USAGE["prompt"] += 300_000
        agent.check_budget()

    def test_incomplete_tail_is_dropped(self):
        state.MESSAGES[:] = [{"role": "system", "content": "s"}, {"role": "user", "content": "задача"},
                             {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}]},
                             {"role": "tool", "tool_call_id": "1", "content": "ok"},
                             {"role": "assistant", "content": "", "tool_calls": [{"id": "2", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}]}]
        agent.drop_incomplete_tail()
        self.assertEqual(len(state.MESSAGES), 4)
        self.assertTrue(valid_pairs(state.MESSAGES))

    def test_loop_detector_needs_three_identical_in_a_row(self):
        state.LOOP.clear()
        a, b = ("write_file", "x"), ("list_dir", "y")
        self.assertEqual([agent.is_loop(a), agent.is_loop(a), agent.is_loop(a)], [False, False, True])
        state.LOOP.clear()
        self.assertEqual([agent.is_loop(a), agent.is_loop(a), agent.is_loop(b), agent.is_loop(a)], [False] * 4)


class Loops(AgentCase):
    def test_third_identical_call_is_not_executed_and_model_is_told_to_change_approach(self):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, "loop")
        a.post("auto", {"value": True})
        a.clear()
        a.post("chat", {"message": "создай файл a.txt"})
        self.assertTrue(a.wait_idle(20))
        paths = [i["args"]["path"] for i in a.items("tool")]
        self.assertEqual(paths, ["a.txt", "a.txt", "b.txt"], "третий одинаковый вызов не должен выполняться")
        self.assertTrue(any("повторил" in n for n in a.notes()))
        backups = os.listdir(os.path.join(self.ws, ".agent_backup"))
        self.assertEqual(len(backups), 1, "запись a.txt должна выполниться ровно два раза")
        last = llm.requests[-1]["messages"]
        self.assertTrue(any(m["role"] == "user" and str(m["content"]).startswith("СТОП, смени подход") for m in last))
        self.assertTrue(valid_pairs(last))
        self.assertIn("Готово", a.deltas())
        self.assertTrue(os.path.exists(os.path.join(self.ws, "b.txt")))


class Nudges(AgentCase):
    def _run(self, model, task="создай файл a.txt"):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, model)
        a.post("auto", {"value": True})
        a.clear()
        a.post("chat", {"message": task})
        self.assertTrue(a.wait_idle(20))
        return a, llm

    def test_nudge_fires_mid_task_when_model_stops_without_saying_done(self):
        a, llm = self._run("stopper")
        self.assertEqual(len(llm.requests), 4)                       # файл → «продолжу позже» → толчок → второй файл → «Готово»
        pushed = [m for m in llm.requests[2]["messages"] if m["role"] == "user" and str(m["content"]).startswith("Ты остановился")]
        self.assertEqual(len(pushed), 1)
        self.assertTrue(os.path.exists(os.path.join(self.ws, "b.txt")), "после толчка работа не продолжилась")

    def test_no_nudge_when_model_asks_a_question(self):
        a, llm = self._run("asker")
        self.assertEqual(len(llm.requests), 1)

    def test_no_nudge_for_plain_conversation(self):
        a, llm = self._run("silent", task="привет, как дела?")
        self.assertEqual(len(llm.requests), 1)

    def test_nudges_are_limited(self):
        a, llm = self._run("silent")                                  # модель молчит «Хорошо.» — не бесконечно
        self.assertEqual(len(llm.requests), 1 + agent.MAX_NUDGES)

    def test_done_words(self):
        for text in ("Готово.", "Все файлы созданы, задача выполнена", "Сделано", "работа завершена"):
            self.assertTrue(prompts.DONE_RE.search(text), text)
        for text in ("Хорошо.", "Продолжу позже", "Я создал первый файл"):
            self.assertFalse(prompts.DONE_RE.search(text), text)


class AutopilotSwitch(AgentCase):
    def test_global_autopilot_is_refused_with_error(self):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, "native")
        r = a.post("autopilot", {"value": True})
        self.assertEqual(r.get("_status"), 400)
        self.assertIn("отключён", r["error"])

    def test_old_saved_setting_gives_error_once_and_runs_nothing(self):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"}, home=home_with({"autopilot": True}))
        self.cloud(a, llm, "native")
        a.clear()
        a.post("chat", {"message": "создай заметку"})
        self.assertTrue(a.wait_idle(10))
        self.assertEqual(llm.requests, [], "при выключенном автопилоте модель не должна вызываться")
        self.assertIn("Автопилот отключён", a.items("error")[0]["text"])
        a.clear()                                                    # настройка сброшена: следующее задание идёт как обычно
        a.post("auto", {"value": True})
        a.post("chat", {"message": "создай заметку"})
        self.assertTrue(a.wait_idle(10))
        self.assertTrue(os.path.exists(os.path.join(self.ws, "notes.txt")))

    def test_game_button_falls_back_to_normal_mode_with_confirmations(self):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, "game")
        a.clear()
        r = a.post("make_game", {"idea": "змейка"})
        self.assertTrue(r.get("ok") and r["autopilot"] is False)
        self.assertTrue(a.wait(lambda: a.items("diff")), "в обычном режиме запись файла должна запрашивать разрешение")
        self.assertTrue(any("Автопилот отключён" in n for n in a.notes()))
        self.assertEqual([e["value"] for e in a.events if e["type"] == "auto"], [], "права автопилота не выданы")
        a.post("diff_answer", {"id": a.items("diff")[0]["id"], "mode": "none"})
        a.wait_idle(15)

    def test_can_be_enabled_explicitly(self):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"}, home=home_with({"autopilot_enabled": True}))
        self.cloud(a, llm, "native")
        self.assertTrue(a.post("autopilot", {"value": True}).get("ok"))
        snap = [e for e in a.events if e["type"] == "snapshot"][-1]
        self.assertTrue(snap["autopilot_enabled"])


if __name__ == "__main__":
    unittest.main()
