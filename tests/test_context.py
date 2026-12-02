# -*- coding: utf-8 -*-
"""Управление контекстом: сжатие длинного чата, запасной конспект, обнаружение обрезки в Ollama."""
import json

from pcagent import api_core, context, llm, prompts, state
from tests.fakes import FakeLLM
from tests.unit_base import UnitCase


def long_history(n=40):
    ms = [{"role": "system", "content": "SYS"}]
    for i in range(n):
        ms.append({"role": "user", "content": f"задача {i}: сделай файл f{i}.js"})
        ms.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {
            "name": "write_file", "arguments": json.dumps({"path": f"f{i}.js", "content": "код " * 400})}}]})
        ms.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"Записано: f{i}.js"})
        ms.append({"role": "assistant", "content": f"Готово {i}. " + "текст " * 60})
    return ms


def pairs_valid(ms):
    """Каждый результат инструмента должен идти сразу после вызова с тем же id (иначе API откажет)."""
    ids = set()
    for m in ms:
        if m["role"] == "assistant" and m.get("tool_calls"):
            ids = {tc["id"] for tc in m["tool_calls"]}
        if m["role"] == "tool" and m["tool_call_id"] not in ids:
            return False
    return True


class Context(UnitCase):
    def setUp(self):
        super().setUp()
        self.llm = FakeLLM("t")
        self.addCleanup(self.llm.close)
        state.ACTIVE = {"model": "native", "base_url": f"http://127.0.0.1:{self.llm.port}", "api_key": "k",
                        "local": True, "ctx": 6000}
        (self.ws / "index.html").write_text("x")

    def test_compaction_keeps_structure_and_facts(self):
        state.MESSAGES[:] = long_history()
        before = context.est_tokens()
        self.assertGreater(before, 6000 * context.COMPACT_AT)
        context.manage_context()
        after = context.est_tokens()
        self.assertLess(after, 6000 * context.COMPACT_AT)
        self.assertTrue(pairs_valid(state.MESSAGES), "после сжатия остались осиротевшие результаты инструментов")
        self.assertEqual(state.MESSAGES[1]["content"], "задача 0: сделай файл f0.js", "исходная задача должна остаться первой")
        self.assertEqual(state.MESSAGES[2]["role"], "assistant")
        summary = state.MESSAGES[3]
        self.assertEqual(summary["role"], "user")
        for fragment in ("змейка", "f0.js", "read_file", "index.html"):   # конспект модели, файлы, напоминание, дерево папки
            self.assertIn(fragment, summary["content"])
        self.assertEqual(state.MESSAGES[-1]["content"][:9], "Готово 39")   # свежее не потеряно
        roles = [m["role"] for m in state.MESSAGES]
        self.assertFalse(any(a == b == "user" for a, b in zip(roles, roles[1:])), "две реплики пользователя подряд")
        self.assertTrue(any("История сжата" in n for n in self.notes()))

    def test_thresholds_are_60_and_80_percent(self):
        self.assertEqual((context.SHRINK_AT, context.COMPACT_AT), (0.6, 0.8))
        state.ACTIVE["ctx"] = 20000

        def fill(frac, big_tool_results):
            state.MESSAGES[:] = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "исходная задача"}]
            i = 0
            while context.est_tokens() < 20000 * frac:
                i += 1
                if big_tool_results:
                    state.MESSAGES.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]})
                    state.MESSAGES.append({"role": "tool", "tool_call_id": f"c{i}", "content": "данные " * 300})
                else:
                    state.MESSAGES.append({"role": "user" if i % 2 else "assistant", "content": "обычный текст " * 70})
            return list(state.MESSAGES)

        before = fill(0.55, True)                                   # ниже 60%: ничего не трогаем
        context.manage_context()
        self.assertEqual(state.MESSAGES, before)
        fill(0.7, True)                                              # 60–80%: только дешёвое уменьшение старых результатов
        tokens = context.est_tokens()
        context.manage_context()
        self.assertLess(context.est_tokens(), tokens)
        self.assertFalse(any(str(m.get("content")).startswith("[КОНСПЕКТ") for m in state.MESSAGES), "сжатие раньше 80%")
        fill(0.95, False)                                            # выше 80%, и уменьшать нечего: сжатие в конспект
        context.manage_context()
        self.assertTrue(any(str(m.get("content")).startswith("[КОНСПЕКТ") for m in state.MESSAGES))

    def test_original_task_is_never_deleted_or_cut(self):
        task = "ИСХОДНАЯ ЗАДАЧА: " + "очень подробное описание " * 400          # длиннее порога обрезки старых сообщений
        self.assertGreater(len(task), 6000)
        history = long_history()
        history[1] = {"role": "user", "content": task}
        state.MESSAGES[:] = history
        context.shrink_old(keep=2)
        self.assertEqual(state.MESSAGES[1]["content"], task, "shrink_old обрезал исходную задачу")
        for _ in range(2):                                           # два сжатия подряд: задача всё равно на месте
            context.compact_history(6000)
            self.assertEqual(state.MESSAGES[1]["content"], task)
            self.assertTrue(pairs_valid(state.MESSAGES))
            state.MESSAGES.extend(long_history(15)[1:])
        self.assertEqual(sum(1 for m in state.MESSAGES if m["content"] == task), 1)

    def test_fallback_summary_when_model_is_down(self):
        state.ACTIVE["base_url"] = "http://127.0.0.1:9"          # никто не слушает
        state.MESSAGES[:] = long_history()
        context.manage_context()
        self.assertTrue(pairs_valid(state.MESSAGES))
        self.assertIn("подробный конспект составить не удалось", state.MESSAGES[3]["content"])
        self.assertLess(context.est_tokens(), 6000 * context.COMPACT_AT)

    def test_short_chat_is_left_alone(self):
        state.ACTIVE["ctx"] = 20000                      # реальное окно модели; 6000 слишком мало даже для инструкций
        state.MESSAGES[:] = long_history(2)
        n = len(state.MESSAGES)
        context.manage_context()
        self.assertEqual(len(state.MESSAGES), n)

    def test_old_file_contents_are_shrunk(self):
        state.MESSAGES[:] = long_history(10)
        context.shrink_old(keep=6)
        old_args = state.MESSAGES[2]["tool_calls"][0]["function"]["arguments"]
        self.assertLess(len(old_args), 600)
        self.assertIn("файл уже записан", old_args)

    def test_ollama_truncation_is_detected_and_budget_adjusted(self):
        state.ACTIVE = {"model": "trunc", "base_url": f"http://127.0.0.1:{self.llm.port}", "api_key": "k", "local": True}
        state.MESSAGES[:] = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "привет " * 5000}]
        llm.chat_stream()
        self.assertEqual(state.ACTIVE["ctx"], int(4090 * 0.85))
        self.assertTrue(any("OLLAMA_CONTEXT_LENGTH" in n for n in self.notes()))

    def test_project_map_is_in_system_prompt(self):
        self.assertIn("index.html", prompts.system_prompt())

    def test_token_budget_clamps_to_model_window(self):
        state.CFG["token_budget"] = 500000
        state.ACTIVE["ctx"] = 32000
        requested, effective, model_max = context.effective_budget(state.ACTIVE)
        self.assertEqual((requested, effective, model_max), (500000, 32000, 32000))
        event = context.ctx_event()
        self.assertEqual(event["budget"], 32000)
        self.assertTrue(event["warning"])

    def test_compact_threshold_is_configurable(self):
        state.CFG["compact_threshold"] = 0.75
        self.assertEqual(context.compact_threshold(), 0.75)
        state.CFG["compact_threshold"] = 0.1
        self.assertEqual(context.compact_threshold(), 0.5)

    def test_soft_limit_does_not_raise_or_stop(self):
        state.MESSAGES[:] = long_history()
        state.CFG["token_budget"] = 6000
        state.CFG["compact_threshold"] = 0.8
        context.manage_context()
        self.assertTrue(any("контекст" in str(n).lower() or "сжат" in str(n).lower() for n in self.notes()))

    def test_token_budget_api_saves_config(self):
        response, code = api_core.api_ctx_set({"token_budget": "64000", "compact_threshold": "0.75"})
        self.assertEqual(code, 200)
        self.assertEqual((state.CFG["token_budget"], state.CFG["compact_threshold"]), (64000, 0.75))


if __name__ == "__main__":
    import unittest
    unittest.main()
