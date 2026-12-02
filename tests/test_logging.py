# -*- coding: utf-8 -*-
"""Журнал: файл с ротацией, пропущенные ошибки попадают в журнал, работа продолжается как раньше."""
import logging
import logging.handlers
import unittest.mock
import pathlib
import unittest

from pcagent import logsetup, rag, state
from tests.unit_base import UnitCase


class Journal(UnitCase):
    def setUp(self):
        super().setUp()
        logsetup.reset()
        self.addCleanup(logsetup.reset)

    def test_file_handler_with_rotation_limits(self):
        path = logsetup.setup()
        self.assertEqual(path, state.CONF_DIR / "logs" / "agent.log")
        handlers = [h for h in logging.getLogger("pcagent").handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
        self.assertEqual(len(handlers), 1)
        self.assertEqual(handlers[0].maxBytes, 5 * 1024 * 1024)
        self.assertEqual(handlers[0].backupCount, 3)
        self.assertEqual(logging.getLogger("pcagent").level, logging.INFO)
        logsetup.setup()
        self.assertEqual(len([h for h in logging.getLogger("pcagent").handlers if isinstance(h, logging.handlers.RotatingFileHandler)]), 1,
                         "повторный вызов не должен дублировать запись")

    def test_rotation_really_happens(self):
        logsetup.reset()
        with unittest.mock.patch.object(logsetup, "MAX_BYTES", 2000):
            path = logsetup.setup()
            log = logging.getLogger("pcagent.test")
            for i in range(300):
                log.info("строка журнала номер %d с заметным хвостом %s", i, "x" * 40)
            for h in logging.getLogger("pcagent").handlers:
                h.flush()
        self.assertTrue(path.exists())
        self.assertTrue(pathlib.Path(str(path) + ".1").exists(), "после лимита должна появиться первая копия")

    def test_swallowed_error_is_now_visible(self):
        """Раньше это место молча пропускало ошибку. Теперь она попадает в журнал, а поведение прежнее."""
        logsetup.setup()
        outside = self.tmp / "outside.py"
        outside.write_text("x = 1\n")
        with self.assertLogs("pcagent", level="INFO") as cap:
            rag.touch(outside)                                      # файл вне рабочей папки: внутри ошибка, которую глотали
        self.assertTrue(any("пропущена ошибка" in r for r in cap.output), cap.output)

    def test_journal_file_receives_the_record(self):
        path = logsetup.setup()
        logging.getLogger("pcagent.test").info("проверочная запись 123")
        for h in logging.getLogger("pcagent").handlers:
            h.flush()
        with open(path, encoding="utf-8") as f:
            self.assertIn("проверочная запись 123", f.read())

    def test_every_module_logs_through_its_own_logger(self):
        root = pathlib.Path(__file__).resolve().parent.parent / "pcagent"
        for f in root.glob("*.py"):
            text = f.read_text(encoding="utf-8")
            if "logging.getLogger(__name__)" in text or f.name == "logsetup.py":
                continue
            self.assertNotRegex(text, r"except[^\n]*:\s*pass\s*$", f"{f.name}: ошибка пропускается без журнала")


if __name__ == "__main__":
    unittest.main()
