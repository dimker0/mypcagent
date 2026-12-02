# -*- coding: utf-8 -*-
"""Аудит-лог: строка на каждый вызов инструмента, статусы, вердикт песочницы, и никакого содержимого файлов и секретов."""
import json
import unittest
from unittest import mock

from pcagent import audit, fileops, registry, state
from tests.unit_base import UnitCase


def rows():
    audit._LOGGER["l"] and [h.flush() for h in audit._LOGGER["l"].handlers]
    with open(audit.path(), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


class Audit(UnitCase):
    def setUp(self):
        super().setUp()
        audit.reset()
        self.addCleanup(audit.reset)
        state.AUTO = True

    def test_one_line_per_tool_call_with_status_and_timing(self):
        registry.call_tool("list_dir", {"path": "."})
        registry.call_tool("nonexistent_tool", {})
        r = rows()
        self.assertEqual([x["tool"] for x in r], ["list_dir", "nonexistent_tool"])
        self.assertEqual([x["result"] for x in r], ["ok", "error"])
        self.assertTrue(all(isinstance(x["ms"], int) and x["ms"] >= 0 for x in r))
        self.assertTrue(all(x["ts"][:4].isdigit() for x in r))
        self.assertEqual(r[0]["sandbox"], "", "для инструментов без команд вердикт пустой")

    def test_file_content_is_never_written(self):
        secret_body = "ТАЙНОЕ_СОДЕРЖИМОЕ_" * 50
        fileops.t_write_file("note.txt", secret_body)
        registry.call_tool("write_file", {"path": "note.txt", "content": secret_body})
        with open(audit.path(), encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("ТАЙНОЕ_СОДЕРЖИМОЕ", raw)
        last = rows()[-1]
        self.assertTrue(str(last["args"]["content"]).startswith("<") and "симв." in last["args"]["content"])

    def test_secret_looking_keys_are_masked(self):
        s = audit.summarize_args({"api_key": "sk-123", "password": "pw", "path": "a.txt", "query": "x" * 500})
        self.assertEqual(s["api_key"], "***")
        self.assertEqual(s["password"], "***")
        self.assertEqual(s["path"], "a.txt")
        self.assertEqual(len(s["query"]), 160)

    def test_sandbox_verdict_is_recorded_for_commands(self):
        registry.call_tool("run_command", {"command": "echo hello"})
        registry.call_tool("run_command", {"command": "rm -rf /"})
        with mock.patch("pcagent.fileops.confirm", return_value=False):
            registry.call_tool("run_command", {"command": "rm -r build"})
        r = rows()
        self.assertEqual([x["sandbox"] for x in r], ["allow", "block", "confirm"])
        self.assertEqual([x["result"] for x in r], ["ok", "blocked", "declined"])

    def test_status_mapping(self):
        self.assertEqual(audit.result_status("Ошибка: что-то"), "error")
        self.assertEqual(audit.result_status("Неверные аргументы: x"), "error")
        self.assertEqual(audit.result_status("Команда заблокирована политикой безопасности: x"), "blocked")
        self.assertEqual(audit.result_status("Пользователь отклонил."), "declined")
        self.assertEqual(audit.result_status("Не выполнено: шаг прерван"), "skipped")
        self.assertEqual(audit.result_status("Записано: a.txt"), "ok")

    def test_audit_failure_never_breaks_a_tool(self):
        with mock.patch.object(audit, "_writer", side_effect=RuntimeError("диск недоступен")):
            out = registry.call_tool("list_dir", {"path": "."})
        self.assertFalse(out.startswith("Ошибка"), out[:80])

    def test_file_lives_in_logs_folder_and_rotates(self):
        self.assertEqual(audit.path().parent.name, "logs")
        self.assertEqual(audit.path().name, "audit.jsonl")
        self.assertEqual((audit.MAX_BYTES, audit.BACKUPS), (5 * 1024 * 1024, 3))


if __name__ == "__main__":
    unittest.main()
