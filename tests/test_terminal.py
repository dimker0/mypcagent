# -*- coding: utf-8 -*-
"""Живой терминал: вывод команды приходит по строкам во время работы, остановка работает, страница содержит терминал."""
import pathlib
import re
import shutil
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from pcagent import events, registry, shell, state
from tests.fakes import FakeLLM
from tests.harness import AgentCase, ROOT
from tests.unit_base import UnitCase

SAMPLES = pathlib.Path(__file__).resolve().parent / "samples" / "shell"
HAS_PYTHON = shutil.which("python") is not None
WEB = ROOT / "pcagent" / "web"


def copy_samples(ws):
    for name in ("slow.py", "forever.py"):
        shutil.copy(SAMPLES / name, pathlib.Path(ws) / name)


@unittest.skipUnless(HAS_PYTHON, "нужен python в PATH")
class LiveUnit(UnitCase):
    def setUp(self):
        super().setUp()
        state.AUTO = True
        copy_samples(self.ws)
        self.ids = []
        p = mock.patch.object(events, "emit", side_effect=lambda ev: self.ids.append(ev) if ev.get("type") == "stream" else None)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: setattr(state.CANCEL, "_flag", False) if False else state.CANCEL.clear())

    def run_in_thread(self, command):
        box = {}

        def work():
            box["result"] = registry.call_tool("run_command", {"command": command})
        t = threading.Thread(target=work)
        t.start()
        return t, box

    def wait_stream(self, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if self.ids:
                return self.ids[-1]["id"]
            time.sleep(0.02)
        raise AssertionError("поток не начался")

    def test_output_arrives_line_by_line_while_the_command_runs(self):
        t0 = time.time()
        t, box = self.run_in_thread("python slow.py")
        sid = self.wait_stream()
        st = shell.get_stream(sid)
        first_at = done_at = None
        seen = 0
        end = time.time() + 15
        while time.time() < end and not st.done:
            total, items, done = st.since(0)
            if items and first_at is None:
                first_at = time.time()
            time.sleep(0.02)
        done_at = time.time()
        t.join(15)
        self.assertIsNotNone(first_at)
        self.assertLess(first_at - t0, done_at - t0 - 0.8, "первая строка должна прийти заметно раньше конца команды")
        out = [text for kind, text in st.since(0)[1] if kind == "out"]
        self.assertEqual(out, ["0", "1", "2", "3"])
        self.assertIn(("err", "err-line"), st.since(0)[1])
        self.assertEqual(st.code, 0)
        self.assertIn(f"[поток {sid}] [код 0]", box["result"])
        self.assertIn("0\n1\n2\n3", box["result"])

    def test_stop_ends_the_command_and_its_children(self):
        t, box = self.run_in_thread("python forever.py")
        sid = self.wait_stream()
        st = shell.get_stream(sid)
        end = time.time() + 10
        while st.total < 3 and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(shell.stop_stream(sid))
        t.join(10)
        self.assertFalse(t.is_alive(), "команда не остановилась")
        self.assertTrue(st.stopped)
        self.assertIn("остановлена пользователем", box["result"])
        self.assertIsNotNone(st.proc.poll(), "процесс должен завершиться")
        after = st.total
        time.sleep(0.4)
        self.assertEqual(st.total, after, "после остановки новых строк быть не должно")

    def test_global_stop_button_also_stops_it(self):
        t, box = self.run_in_thread("python forever.py")
        sid = self.wait_stream()
        st = shell.get_stream(sid)
        end = time.time() + 10
        while st.total < 2 and time.time() < end:
            time.sleep(0.02)
        self.assertGreaterEqual(st.total, 2, "вывод не пришёл")
        state.CANCEL.set()
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertTrue(st.stopped)

    def test_stop_unknown_or_finished_stream_is_refused(self):
        self.assertFalse(shell.stop_stream("нет-такого"))
        t, box = self.run_in_thread("python slow.py")
        sid = self.wait_stream()
        t.join(15)
        self.assertFalse(shell.stop_stream(sid), "уже завершённый поток остановить нельзя")

    def test_blocked_command_starts_no_stream(self):
        self.assertIn("заблокирована", registry.call_tool("run_command", {"command": "rm -rf /"}))
        self.assertEqual(self.ids, [])

    def test_result_is_returned_to_the_model_with_stream_id(self):
        out = registry.call_tool("run_command", {"command": "python slow.py"})
        self.assertRegex(out, r"^\[поток [0-9a-f]+\] \[код 0\]")
        self.assertIn("err-line", out)


@unittest.skipUnless(HAS_PYTHON, "нужен python в PATH")
class LiveThroughAgent(AgentCase):
    def _agent(self):
        copy_samples(self.ws)
        llm = self.serve(FakeLLM("sh"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, "shell")
        a.post("auto", {"value": True})
        return a

    def _stream_id(self, a, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            ids = [e["id"] for e in a.events if e["type"] == "stream"]
            if ids:
                return ids[-1]
            time.sleep(0.05)
        raise AssertionError("страница не получила событие потока")

    def test_sse_streams_lines_while_running_and_ends_with_code(self):
        a = self._agent()
        a.clear()
        a.post("chat", {"message": "запусти медленную команду"})
        sid = self._stream_id(a)
        items = a.sse(f"/api/stream/{sid}?t={a.token}")
        lines = [d["t"] for name, d, _ in items if name == "message" and d["k"] == "out"]
        self.assertEqual(lines, ["0", "1", "2", "3"])
        end = [d for name, d, _ in items if name == "end"]
        self.assertEqual(end, [{"code": 0, "stopped": False}])
        first = [t for name, d, t in items if name == "message"][0]
        last = [t for name, d, t in items if name == "end"][0]
        self.assertLess(first, last - 0.5, "строки должны приходить во время работы, а не все разом в конце")
        self.assertTrue(a.wait_idle(15))
        self.assertIn("команда выполнена", a.deltas())

    def test_stop_button_over_the_api_stops_the_stream(self):
        a = self._agent()
        a.clear()
        a.post("chat", {"message": "запусти бесконечную команду"})
        sid = self._stream_id(a)
        got = []
        t = threading.Thread(target=lambda: a.sse(f"/api/stream/{sid}?t={a.token}", on_event=got.append))
        t.start()
        end = time.time() + 15
        while time.time() < end and sum(1 for n, d, _ in got if n == "message") < 3:
            time.sleep(0.05)
        self.assertGreaterEqual(sum(1 for n, d, _ in got if n == "message"), 3)
        r = a.post("stream_stop", {"id": sid})
        self.assertTrue(r.get("ok"), r)
        t.join(15)
        self.assertFalse(t.is_alive(), "поток вывода не закрылся после остановки")
        end_ev = [d for n, d, _ in got if n == "end"]
        self.assertEqual(len(end_ev), 1)
        self.assertTrue(end_ev[0]["stopped"])
        self.assertTrue(a.wait_idle(15))
        self.assertIn("остановлена", " ".join(r2 for r2 in [e["patch"].get("result", "") for e in a.events if e["type"] == "update"]))

    def test_unknown_stream_is_404_and_stop_of_unknown_is_refused(self):
        a = self._agent()
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"{a.base}/api/stream/nope?t={a.token}")
        self.assertEqual(ctx.exception.code, 404)
        ctx.exception.close()
        self.assertEqual(a.post("stream_stop", {"id": "nope"}).get("_status"), 404)

    def test_stream_needs_the_page_token(self):
        a = self._agent()
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"{a.base}/api/stream/anything?t=wrong")
        self.assertEqual(ctx.exception.code, 403)
        ctx.exception.close()


class TerminalMarkup(unittest.TestCase):
    def test_page_has_terminal_with_stop_button_and_autoscroll(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for part in ('id="terminal"', 'id="tbody"', 'id="tstop"', 'id="tclose"', 'id="tcmd"', 'id="tstat"'):
            self.assertIn(part, html)
        js = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("scrollTop=body.scrollHeight", js, "автопрокрутка")
        self.assertIn("/api/stream/", js)
        self.assertIn("stream_stop", js)
        self.assertIn("e.type==='stream'", js.replace('"', "'"))


if __name__ == "__main__":
    unittest.main()
