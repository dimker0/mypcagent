import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parent.parent


class WindowsBootstrap(unittest.TestCase):
    def test_launchers_use_shared_bootstrap_with_correct_mode(self):
        chat = (ROOT / "start_chat.bat").read_text(encoding="utf-8")
        phone = (ROOT / "start_phone.bat").read_text(encoding="utf-8")

        self.assertIn('bootstrap.ps1" -Mode chat %*', chat)
        self.assertIn('bootstrap.ps1" -Mode phone %*', phone)

    def test_bootstrap_checks_python_and_installs_runtime_extra(self):
        bootstrap = (ROOT / "bootstrap.ps1").read_text(encoding="utf-8")

        self.assertIn("Python.Python.3.14", bootstrap)
        self.assertIn("sys.version_info >= (3, 11)", bootstrap)
        self.assertIn('pip install ".[all]"', bootstrap)
        self.assertIn("pcagent-dependencies.sha256", bootstrap)
