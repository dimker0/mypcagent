# -*- coding: utf-8 -*-
import io
import tempfile
import unittest
from unittest.mock import patch

from pcagent import config, state, tunnel


class FakeProcess:
    def __init__(self):
        self.stdout = io.BytesIO()
        self.stderr = io.BytesIO(
            b'2026-12-02T00:00:00Z INF + https://calm-example.trycloudflare.com\n'
        )
        self.terminated = False
        self.killed = False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.killed = True


class TunnelTests(unittest.TestCase):
    def setUp(self):
        self.old_cfg = state.CFG
        self.old_dir = state.CONF_DIR
        self.old_file = state.CONF_FILE
        self.old_port = state.PORT
        self.old_pin = state.PIN
        self.old_lan = state.LAN
        state.CFG = {}
        state.CONF_DIR = __import__("pathlib").Path(tempfile.mkdtemp())
        state.CONF_FILE = state.CONF_DIR / "config.json"
        state.PORT = 8765
        state.PIN = ""
        state.LAN = False
        tunnel.stop()

    def tearDown(self):
        tunnel.stop()
        state.CFG = self.old_cfg
        state.CONF_DIR = self.old_dir
        state.CONF_FILE = self.old_file
        state.PORT = self.old_port
        state.PIN = self.old_pin
        state.LAN = self.old_lan

    def test_parse_url(self):
        self.assertEqual(
            tunnel.parse_url("https://quiet-lake.trycloudflare.com"),
            "https://quiet-lake.trycloudflare.com",
        )

    @patch("pcagent.tunnel.find_cloudflared")
    @patch("pcagent.tunnel.subprocess.Popen")
    def test_start_and_stop(self, popen, find):
        proc = FakeProcess()
        popen.return_value = proc
        find.return_value = "cloudflared"
        status, err = tunnel.start(8765)
        self.assertEqual(err, "")
        self.assertTrue(status["running"])
        self.assertTrue(state.LAN)
        self.assertRegex(state.PIN, r"^\d{6}$")

        stopped = tunnel.stop()
        self.assertFalse(stopped["running"])
        self.assertFalse(stopped["enabled"])
        self.assertTrue(proc.terminated)

    def test_missing_cloudflared(self):
        with patch("pcagent.tunnel.find_cloudflared", return_value=None):
            status, err = tunnel.start(8765)
        self.assertIn("cloudflared", err)
        self.assertFalse(status["running"])


if __name__ == "__main__":
    unittest.main()
