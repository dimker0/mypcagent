# -*- coding: utf-8 -*-
"""Окно «MCP-серверы»: все маршруты, которые вызывает интерфейс, есть на сервере и отдают поля, которые он читает."""
import pathlib
import re
import sys
import unittest

from pcagent import mcp, routes
from tests.harness import ROOT

WEB = ROOT / "pcagent" / "web"


class WindowContract(unittest.TestCase):
    def test_every_route_the_window_calls_exists(self):
        js = (WEB / "app.js").read_text(encoding="utf-8")
        called = set(re.findall(r"api\('(mcp_\w+)'", js))
        self.assertEqual(called, {"mcp_list", "mcp_add", "mcp_remove", "mcp_restart", "mcp_trust",
                                  "mcp_market_search", "mcp_market_install"})
        for name in called:
            self.assertIn(name, routes.ROUTES, name)

    def test_status_fields_the_window_reads(self):
        js = (WEB / "app.js").read_text(encoding="utf-8")
        for field in ("s.name", "s.status", "s.trusted", "s.kind", "s.line", "s.error", "s.tools", "x.readonly", "x.name", "x.description"):
            self.assertIn(field, js, field)
        mcp.configured().clear()
        mcp.configured()["demo"] = {"command": sys.executable, "args": ["-c", "pass"]}
        row = mcp.status_list()[0]
        for key in ("name", "status", "trusted", "kind", "line", "error", "tools"):
            self.assertIn(key, row)
        mcp.configured().clear()

    def test_window_markup(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for part in ('id="mcp"', 'id="mcplist"', 'id="mcpinput"', 'id="mcpadd"', 'id="mcpclose"', 'id="mcpbtn"',
                     'id="mcp-market-query"', 'id="mcp-market-search"', 'id="mcp-market-results"'):
            self.assertIn(part, html)

    def test_marketplace_install_requires_visible_confirmation(self):
        js = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("confirmation_required", js)
        self.assertIn("confirm(`Запустить MCP-сервер", js)
        self.assertIn("x.command", js)
        self.assertIn("x.args", js)
        self.assertIn("confirmed:true", js)


if __name__ == "__main__":
    unittest.main()
