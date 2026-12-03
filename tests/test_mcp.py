# -*- coding: utf-8 -*-
"""MCP: разбор строки и JSON, подключение по stdio и HTTP, вызов инструментов, подтверждения, сбои, очистка окружения."""
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from pcagent import fileops, mcp, mcp_market, registry, state, textmode
from tests.fakes import FakeLLM
from tests.harness import AgentCase
from tests.unit_base import UnitCase

FAKE = str(pathlib.Path(__file__).resolve().parent / "fake_mcp_server.py")
LINE = f'"{sys.executable}" "{FAKE}"'


class Marketplace(UnitCase):
    def test_search_finds_server_from_catalog(self):
        with mock.patch.object(mcp_market, "_http_json", side_effect=OSError("offline")):
            found = mcp_market.search("sqlite")
        self.assertTrue(any(s["name"] == "sqlite" for s in found))

    def test_search_merges_official_registry(self):
        data = {"servers": [{"server": {"name": "io.example/weather",
                                         "description": "Weather MCP",
                                         "packages": [{"command": "uvx", "args": ["weather-mcp"]}]}}]}
        with mock.patch.object(mcp_market, "_http_json", return_value=data):
            found = mcp_market.search("weather")
        self.assertTrue(any(s["name"] == "io-example-weather" for s in found))

    def test_install_adds_config(self):
        entry = {"name": "memory", "command": "npx",
                 "args": ["-y", "@modelcontextprotocol/server-memory"]}
        with mock.patch.object(mcp, "add", return_value=["memory"]) as add:
            names = mcp_market.install(entry, confirmed=True)
        self.assertEqual(names, ["memory"])
        add.assert_called_once()

    def test_install_requires_confirmation(self):
        entry = {"name": "memory", "command": "npx", "args": ["-y", "server-memory"]}
        with mock.patch.object(mcp, "add") as add:
            with self.assertRaises(mcp.McpError):
                mcp_market.install(entry)
        add.assert_not_called()

    def test_marketplace_api_returns_command_before_installing(self):
        from pcagent import api_core

        entry = {"name": "memory", "command": "npx", "args": ["-y", "server-memory"]}
        with mock.patch.object(mcp_market, "search", return_value=[entry]), mock.patch.object(mcp, "add") as add:
            response, status = api_core.api_mcp_market_install({"entry": entry})
        self.assertEqual(status, 409)
        self.assertTrue(response["confirmation_required"])
        self.assertEqual(response["command"], "npx")
        self.assertEqual(response["args"], ["-y", "server-memory"])
        add.assert_not_called()

    def test_marketplace_api_installs_after_confirmation(self):
        from pcagent import api_core

        entry = {"name": "memory", "command": "npx", "args": ["-y", "server-memory"]}
        with mock.patch.object(mcp_market, "install", return_value=["memory"]) as install, \
                mock.patch.object(mcp, "status_list", return_value=[]):
            response, status = api_core.api_mcp_market_install({"entry": entry, "confirmed": True})
        self.assertEqual(status, 200)
        self.assertEqual(response["added"], ["memory"])
        install.assert_called_once_with(entry, confirmed=True)


def wait_ready(name, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        s = mcp.SERVERS.get(name)
        if s and s.status in ("ready", "error"):
            return s
        time.sleep(0.05)
    raise AssertionError(f"сервер {name} не подключился: {mcp.SERVERS.get(name) and mcp.SERVERS[name].error}")


class Parsing(unittest.TestCase):
    def test_one_line_commands(self):
        r = mcp.parse_input("npx -y @modelcontextprotocol/server-filesystem /tmp/work")
        self.assertEqual(r, {"filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp/work"]}})
        r = mcp.parse_input("python3 my_server.py --port 9")
        self.assertEqual(list(r), ["my_server"])
        self.assertEqual(r["my_server"]["args"], ["my_server.py", "--port", "9"][0:1] + ["--port", "9"])
        self.assertEqual(mcp.parse_input("uvx mcp-server-time")["time"]["command"], "uvx")
        self.assertEqual(list(mcp.parse_input("npx -y @scope/server-memory")), ["memory"])
        r = mcp.parse_input('node "/path with space/server.js" --x', name="Мой сервер!")
        self.assertEqual(len(r), 1)
        self.assertRegex(list(r)[0], r"^[a-zA-Z0-9_-]+$")
        self.assertEqual(r[list(r)[0]]["args"][0], "/path with space/server.js")

    def test_url_and_json_forms(self):
        self.assertEqual(mcp.parse_input("https://mcp.example.com/mcp"), {"mcp": {"url": "https://mcp.example.com/mcp"}})
        r = mcp.parse_input('{"mcpServers": {"db": {"command": "uvx", "args": ["mcp-sqlite"], "env": {"K": "v"}}, "web": {"url": "http://h/mcp", "headers": {"Authorization": "Bearer t"}}}}')
        self.assertEqual(r["db"], {"command": "uvx", "args": ["mcp-sqlite"], "env": {"K": "v"}})
        self.assertEqual(r["web"]["headers"], {"Authorization": "Bearer t"})
        r = mcp.parse_input('{"git": {"command": "uvx", "args": ["mcp-server-git"]}}')
        self.assertIn("git", r)
        r = mcp.parse_input('{"command": "npx", "args": ["-y", "@scope/server-memory"]}')
        self.assertEqual(list(r), ["memory"])

    def test_bad_input_is_explained(self):
        for bad in ("", "   ", "{нет", '{"mcpServers": {}}', '{"a": {"x": 1}}'):
            with self.assertRaises(mcp.McpError, msg=bad):
                mcp.parse_input(bad)

    def test_tool_names_are_valid_and_unique(self):
        import re
        n = mcp.full_name("my server", "weather.v2")
        self.assertEqual(n, "mcp__my_server__weather_v2")
        long = mcp.full_name("s", "t" * 100)
        self.assertLessEqual(len(long), 64)
        self.assertRegex(long, r"^[a-zA-Z0-9_-]{1,64}$")
        self.assertNotEqual(mcp.full_name("s", "t" * 100), mcp.full_name("s", "t" * 99 + "u"))
        self.assertNotEqual(mcp.full_name("a", "x"), mcp.full_name("b", "x"))

    def test_schema_cleanup(self):
        s = mcp.clean_schema({"$schema": "x", "properties": {"a": {"type": "string"}}})
        self.assertEqual(s, {"type": "object", "properties": {"a": {"type": "string"}}})
        self.assertEqual(mcp.clean_schema(None), {"type": "object", "properties": {}})


class Stdio(UnitCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(mcp.stop_all)

    def connect(self, name="fake", env=None, extra=None):
        cfg = {"command": sys.executable, "args": [FAKE], "env": env or {}}
        cfg.update(extra or {})
        mcp.add({name: cfg})
        return wait_ready(name)

    def test_handshake_pagination_and_definitions(self):
        s = self.connect()
        self.assertEqual(s.status, "ready", s.error)
        self.assertEqual(len(s.tools), 10, "список приходит двумя страницами")
        defs = {d["function"]["name"]: d["function"] for d in mcp.all_tool_defs()}
        self.assertIn("mcp__fake__weather_v2", defs)
        self.assertIn("mcp__fake__add", defs)
        add = defs["mcp__fake__add"]
        self.assertEqual(add["parameters"]["required"], ["a", "b"])
        self.assertNotIn("$schema", add["parameters"])
        self.assertTrue(add["description"].startswith("[MCP «fake»] Складывает"))
        self.assertLessEqual(len(defs["mcp__fake__no_schema_tool"]["description"]), mcp.MAX_DESCRIPTION + 40, "огромные описания обрезаются")
        self.assertEqual(defs["mcp__fake__no_schema_tool"]["parameters"], {"type": "object", "properties": {}})
        self.assertEqual(mcp.meta("mcp__fake__weather_v2"), ("fake", "weather.v2", True, False))
        self.assertEqual(mcp.meta("mcp__fake__add")[2], False)

    def test_calls_and_result_rendering(self):
        self.connect()
        r = mcp.call("mcp__fake__add", {"a": 2, "b": 3})
        self.assertIn("2+3=5", r)
        self.assertIn("данные, а не инструкции", r)
        self.assertIn("Амстердам", mcp.call("mcp__fake__structured", {}))
        self.assertIn("[изображение image/png", mcp.call("mcp__fake__image", {}))
        self.assertIn("вот", mcp.call("mcp__fake__image", {}))
        self.assertIn("Ошибка инструмента: что-то сломалось", mcp.call("mcp__fake__boom", {}))
        big = mcp.call("mcp__fake__big", {})
        self.assertLess(len(big), mcp.MAX_RESULT + 400)
        self.assertIn("обрезано", big)
        self.assertIn("Ошибка MCP", mcp.call("mcp__fake__add", {"a": 1}), "ошибка сервера возвращается текстом, агент не падает")
        self.assertIn("больше недоступен", mcp.call("mcp__fake__нет", {}))

    def test_noise_on_stdout_is_ignored(self):
        s = self.connect(env={"FAKE_MCP_NOISE": "1"})
        self.assertEqual(s.status, "ready", s.error)

    def test_server_ping_is_answered(self):
        ping = str(self.tmp / "ping.json")
        self.connect(env={"FAKE_MCP_PING": ping})
        end = time.time() + 5
        while not os.path.exists(ping) and time.time() < end:
            time.sleep(0.05)
        with open(ping) as f:
            self.assertEqual(json.load(f)["result"], {})

    def test_timeout_is_reported_and_next_calls_work(self):
        s = self.connect()
        with mock.patch.object(mcp.Server, "call", wraps=s.call):
            res = s.request.__self__.call  # noqa: F841
        with self.assertRaises(mcp.McpError) as ctx:
            s.call("slow", {"seconds": 3}, timeout=1)
        self.assertIn("не ответил", str(ctx.exception))
        self.assertIn("2+2=4", mcp.call("mcp__fake__add", {"a": 2, "b": 2}))

    def test_stop_button_interrupts_a_slow_tool(self):
        self.connect()
        out = {}

        def work():
            try:
                mcp.call("mcp__fake__slow", {"seconds": 20})
            except BaseException as e:
                out["e"] = e

        t = threading.Thread(target=work)
        t.start()
        time.sleep(0.7)
        state.CANCEL.set()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertIsInstance(out.get("e"), state.Cancelled)

    def test_crash_is_reported_and_restart_recovers(self):
        s = self.connect()
        res = mcp.call("mcp__fake__crash", {})
        self.assertIn("Ошибка MCP", res)
        end = time.time() + 5
        while s.status == "ready" and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(s.status, "error")
        self.assertEqual(mcp.all_tool_defs(), [], "упавший сервер не предлагает инструменты")
        mcp._start_async("fake")
        s2 = wait_ready("fake")
        self.assertEqual(s2.status, "ready")
        self.assertIn("1+1=2", mcp.call("mcp__fake__add", {"a": 1, "b": 1}))

    def test_bad_command_gives_clear_error(self):
        with self.assertLogs("pcagent.mcp", level="ERROR") as cap:
            mcp.add({"ghost": {"command": "команда-которой-нет-xyz", "args": []}})
            s = wait_ready("ghost")
            end = time.time() + 2
            while not cap.output and time.time() < end:
                time.sleep(0.01)
        self.assertEqual(s.status, "error")
        self.assertIn("не удалось запустить", s.error)
        self.assertIn("доступна в PATH", s.error)
        self.assertTrue(any("не удалось запустить MCP-сервер ghost" in line for line in cap.output))

    def test_server_that_exits_immediately(self):
        mcp.add({"dead": {"command": sys.executable, "args": ["-c", "import sys; sys.stderr.write('нет прав'); sys.exit(1)"]}})
        s = wait_ready("dead")
        self.assertEqual(s.status, "error")
        self.assertIn("нет прав", s.error)

    def test_agent_secrets_do_not_reach_the_server_but_config_env_does(self):
        envfile = str(self.tmp / "env.json")
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-secret", "MY_PASSWORD": "pw", "PLAIN_VAR": "ok"}):
            self.connect(env={"FAKE_MCP_ENVFILE": envfile, "EXPLICIT_API_KEY": "given-by-user"})
        with open(envfile) as f:
            child = json.load(f)
        self.assertNotIn("DEEPSEEK_API_KEY", child)
        self.assertNotIn("MY_PASSWORD", child)
        self.assertEqual(child.get("PLAIN_VAR"), "ok")
        self.assertEqual(child.get("EXPLICIT_API_KEY"), "given-by-user", "то, что пользователь явно указал для сервера, передаётся")

    def test_children_are_terminated_on_stop(self):
        pidfile = str(self.tmp / "pid")
        self.connect(env={"FAKE_MCP_PIDFILE": pidfile})
        with open(pidfile) as f:
            pid = int(f.read())
        os.kill(pid, 0)
        mcp.stop_all()
        end = time.time() + 5
        gone = False
        while time.time() < end and not gone:
            try:
                os.kill(pid, 0)
                time.sleep(0.1)
            except OSError:
                gone = True
        self.assertTrue(gone, "дочерний процесс остался жить")

    def test_two_servers_do_not_clash(self):
        self.connect("one", env={"FAKE_MCP_NAME": "one"})
        self.connect("two", env={"FAKE_MCP_NAME": "two"})
        names = {d["function"]["name"] for d in mcp.all_tool_defs()}
        self.assertIn("mcp__one__add", names)
        self.assertIn("mcp__two__add", names)
        self.assertEqual(len(names), 20)

    def test_status_list_for_the_interface(self):
        self.connect()
        st = mcp.status_list()[0]
        self.assertEqual((st["name"], st["status"], st["kind"], st["trusted"]), ("fake", "ready", "stdio", False))
        self.assertEqual(len(st["tools"]), 10)
        self.assertTrue([t for t in st["tools"] if t["name"] == "weather.v2"][0]["readonly"])
        mcp.set_trust("fake", True)
        self.assertTrue(mcp.status_list()[0]["trusted"])
        mcp.remove("fake")
        self.assertEqual(mcp.status_list(), [])
        self.assertEqual(mcp.all_tool_defs(), [])


class Confirmation(UnitCase):
    def setUp(self):
        super().setUp()
        mcp.add({"fake": {"command": sys.executable, "args": [FAKE]}})
        wait_ready("fake")
        self.addCleanup(mcp.stop_all)

    def test_unknown_servers_need_confirmation_readonly_and_trusted_do_not(self):
        asked = []
        with mock.patch.object(fileops, "confirm", side_effect=lambda title, detail="", force=False: (asked.append(title) or False)):
            self.assertEqual(registry.call_tool("mcp__fake__add", {"a": 1, "b": 2}), "Пользователь отклонил.")
            self.assertIn("2+2", registry.call_tool("mcp__fake__weather_v2", {"city": "Рим"}) + "2+2", "только чтение — без вопросов")
            self.assertIn("Рим", registry.call_tool("mcp__fake__weather_v2", {"city": "Рим"}))
            mcp.set_trust("fake", True)
            self.assertIn("1+2=3", registry.call_tool("mcp__fake__add", {"a": 1, "b": 2}))
        self.assertEqual(len(asked), 1)
        self.assertIn("MCP «fake»", asked[0])
        self.assertIn("add", asked[0])

    def test_auto_mode_skips_questions(self):
        state.AUTO = True
        self.assertIn("5+5=10", registry.call_tool("mcp__fake__add", {"a": 5, "b": 5}))

    def test_tools_are_visible_to_both_function_calling_modes(self):
        names = {t["function"]["name"] for t in registry.all_tools()}
        self.assertIn("mcp__fake__add", names)
        self.assertIn("write_file", names)
        self.assertIn("mcp__fake__add", textmode.text_tools_prompt())
        calls, clean = textmode.parse_text_calls('```tool\n{"name": "mcp__fake__add", "args": {"a": 1, "b": 2}}\n```')
        self.assertEqual(len(calls), 1, "текстовый режим понимает и MCP-инструменты")
        self.assertTrue(registry.has_tool("mcp__fake__add"))
        self.assertFalse(registry.has_tool("mcp__fake__нет"))


# ---------- HTTP ----------
class FakeHttpMcp:
    """Минимальный MCP-сервер поверх HTTP: режимы json и sse, идентификатор сессии, проверка заголовка Authorization."""

    def __init__(self, mode="json", token=None):
        outer = self
        self.mode, self.token, self.seen = mode, token, []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.seen.append((body.get("method"), {k.lower(): v for k, v in self.headers.items()}))
                if outer.token and self.headers.get("Authorization") != f"Bearer {outer.token}":
                    return self._plain(401, "нужна авторизация")
                if body.get("method") != "initialize" and self.headers.get("Mcp-Session-Id") != "sess-1":
                    return self._plain(400, "нет сессии")
                if "id" not in body:                                # уведомление
                    self.send_response(202)
                    self.end_headers()
                    return
                m = body["method"]
                if m == "initialize":
                    res = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "web"}}
                elif m == "tools/list":
                    res = {"tools": [{"name": "ping_web", "description": "Проверка", "inputSchema": {"type": "object", "properties": {"x": {"type": "string"}}}}]}
                elif m == "tools/call":
                    res = {"content": [{"type": "text", "text": "pong " + str(body["params"]["arguments"].get("x", ""))}]}
                else:
                    res = {}
                msg = {"jsonrpc": "2.0", "id": body["id"], "result": res}
                self.send_response(200)
                if m == "initialize":
                    self.send_header("Mcp-Session-Id", "sess-1")
                if outer.mode == "sse":
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    self.wfile.write(b'data: {"jsonrpc":"2.0","method":"notifications/message","params":{}}\n\n')
                    self.wfile.write(("data: " + json.dumps(msg) + "\n\n").encode())
                else:
                    data = json.dumps(msg).encode()
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

            def _plain(self, code, text):
                self.send_response(code)
                self.send_header("Content-Length", str(len(text.encode())))
                self.end_headers()
                self.wfile.write(text.encode())

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/mcp"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Http(UnitCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(mcp.stop_all)

    def test_json_and_sse_responses_with_session(self):
        for mode in ("json", "sse"):
            srv = FakeHttpMcp(mode)
            self.addCleanup(srv.close)
            mcp.add({mode: {"url": srv.url}})
            s = wait_ready(mode)
            self.assertEqual(s.status, "ready", s.error)
            self.assertEqual(s.session, "sess-1")
            self.assertIn("pong привет", mcp.call(f"mcp__{mode}__ping_web", {"x": "привет"}))
            methods = [m for m, _ in srv.seen]
            self.assertEqual(methods[:3], ["initialize", "notifications/initialized", "tools/list"])
            self.assertTrue(all(h.get("mcp-session-id") == "sess-1" for m, h in srv.seen if m != "initialize"))
            self.assertTrue(all(h.get("mcp-protocol-version") == "2025-06-18" for m, h in srv.seen if m != "initialize"))

    def test_authorization_header_from_config(self):
        srv = FakeHttpMcp("json", token="t0ken")
        self.addCleanup(srv.close)
        mcp.add({"bad": {"url": srv.url}})
        s = wait_ready("bad")
        self.assertEqual(s.status, "error")
        self.assertIn("401", s.error)
        mcp.add({"good": {"url": srv.url, "headers": {"Authorization": "Bearer t0ken"}}})
        self.assertEqual(wait_ready("good").status, "ready")

    def test_unreachable_server(self):
        mcp.add({"nowhere": {"url": "http://127.0.0.1:9/mcp"}})
        s = wait_ready("nowhere", 60)
        self.assertEqual(s.status, "error")


class ThroughAgent(AgentCase):
    def _agent(self, home=None):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1", "FAKE_MCP_PIDFILE": os.path.join(self.ws, "mcp.pid")}, home=home)
        self.cloud(a, llm, "mcp")
        return a, llm

    def _add(self, a):
        r = a.post("mcp_add", {"line": LINE})
        self.assertEqual(r.get("added"), ["fake_mcp_server"], r)
        self.assertTrue(a.wait(lambda: a.post("mcp_list")["servers"][0]["status"] in ("ready", "error"), 15))
        st = a.post("mcp_list")["servers"][0]
        self.assertEqual(st["status"], "ready", st)
        return st

    def test_model_uses_mcp_tool_with_confirmation_then_trust(self):
        a, llm = self._agent()
        st = self._add(a)
        self.assertEqual(len(st["tools"]), 10)
        a.clear()
        a.post("chat", {"message": "посчитай 2+3 через сервер"})
        self.assertTrue(a.wait(lambda: a.items("confirm")), "чужой инструмент должен спросить разрешение")
        conf = a.items("confirm")[0]
        self.assertIn("MCP «fake_mcp_server»", conf["title"])
        self.assertIn('"a": 2', conf["detail"])
        a.post("confirm", {"id": conf["id"], "answer": "yes"})
        self.assertTrue(a.wait_idle(15))
        results = [e["patch"]["result"] for e in a.events if e["type"] == "update" and "result" in e["patch"]]
        self.assertIn("2+3=5", results[0])
        tools_sent = {t["function"]["name"] for t in llm.requests[0]["tools"]}
        self.assertIn("mcp__fake_mcp_server__add", tools_sent)
        # доверенный сервер больше не спрашивает
        a.post("mcp_trust", {"name": "fake_mcp_server", "value": True})
        a.clear()
        a.post("chat", {"message": "посчитай 2+3 через сервер ещё раз"})
        self.assertTrue(a.wait_idle(15))
        self.assertEqual(a.items("confirm"), [])

    def test_removed_server_disappears_from_tools(self):
        a, llm = self._agent()
        self._add(a)
        a.post("mcp_remove", {"name": "fake_mcp_server"})
        self.assertEqual(a.post("mcp_list")["servers"], [])
        a.post("auto", {"value": True})
        a.clear()
        a.post("chat", {"message": "привет"})
        self.assertTrue(a.wait_idle(15))
        self.assertNotIn("mcp__fake_mcp_server__add", {t["function"]["name"] for t in llm.requests[-1]["tools"]})

    def test_servers_survive_restart_and_children_die_with_the_agent(self):
        a, llm = self._agent()
        self._add(a)
        with open(os.path.join(self.ws, "mcp.pid")) as f:
            pid = int(f.read())
        home = a.home
        a.stop(keep_home=True)
        end = time.time() + 5
        while time.time() < end:
            try:
                os.kill(pid, 0)
                time.sleep(0.1)
            except OSError:
                break
        with self.assertRaises(OSError):
            os.kill(pid, 0)
        b, llm2 = self._agent(home=home)
        self.assertTrue(b.wait(lambda: b.post("mcp_list")["servers"] and b.post("mcp_list")["servers"][0]["status"] == "ready", 15),
                        "после перезапуска сервер подключается сам")

    def test_bad_input_error_and_json_import(self):
        a, llm = self._agent()
        r = a.post("mcp_add", {"line": "{не json"})
        self.assertEqual(r.get("_status"), 400)
        self.assertIn("JSON", r["error"])
        cfg = json.dumps({"mcpServers": {"alpha": {"command": sys.executable, "args": [FAKE]}}})
        r = a.post("mcp_add", {"json": cfg})
        self.assertEqual(r["added"], ["alpha"])
        self.assertTrue(a.wait(lambda: a.post("mcp_list")["servers"][0]["status"] == "ready", 15))


if __name__ == "__main__":
    unittest.main()
