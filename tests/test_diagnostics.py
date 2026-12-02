# -*- coding: utf-8 -*-
"""Ошибки подключений и инструментов должны быть видны, а не превращаться в пустой результат."""
import urllib.error
from unittest import mock

from pcagent import api_core, providers, registry, state
from tests.unit_base import UnitCase


class ModelDiagnostics(UnitCase):
    def test_model_list_failure_returns_actionable_error_and_logs_details(self):
        state.CFG["profiles"] = {
            "local": {"local": True, "base_url": "http://127.0.0.1:11434/v1", "api_key": "local"}
        }
        with mock.patch.object(providers, "list_models", side_effect=urllib.error.URLError("Connection refused")):
            with self.assertLogs("pcagent.api_core", level="ERROR") as cap:
                body, status = api_core.api_models({"profile": "local"})

        self.assertEqual(status, 502)
        self.assertIn("локальный сервер", body["error"])
        self.assertIn("URLError", body["error"])
        self.assertTrue(any("список моделей профиля local" in line for line in cap.output))

    def test_local_scan_shows_last_connection_failure(self):
        with mock.patch.object(providers, "LOCAL_CANDIDATES", [("Ollama", "http://127.0.0.1:11434/v1")]), \
                mock.patch.object(providers, "list_models", side_effect=OSError("Connection refused")):
            body, status = api_core.api_local_scan({})

        self.assertEqual(status, 200)
        self.assertEqual(body["servers"], [])
        self.assertIn("ollama serve", body["error"])
        self.assertIn("Connection refused", body["error"])


class ToolDiagnostics(UnitCase):
    def test_builtin_tool_failure_is_logged_and_returned(self):
        def fail(**kwargs):
            raise RuntimeError("tool failure details")

        with mock.patch.object(registry, "IMPL", {"broken_tool": fail}):
            with self.assertLogs("pcagent.registry", level="ERROR") as cap:
                result = registry._call_tool("broken_tool", {})

        self.assertEqual(result, "Ошибка: tool failure details")
        self.assertTrue(any("ошибка инструмента broken_tool" in line for line in cap.output))


if __name__ == "__main__":
    import unittest
    unittest.main()
