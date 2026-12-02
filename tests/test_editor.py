import threading
import time
import unittest

from pcagent import api_core
from tests.unit_base import UnitCase


class EditorApi(UnitCase):
    def test_reads_text_and_rejects_files_outside_workspace(self):
        source = self.ws / "hello.txt"
        source.write_text("привет\n", encoding="utf-8")

        result, status = api_core.api_editor_read({"path": "hello.txt"})
        self.assertEqual(status, 200)
        self.assertEqual(result["content"], "привет\n")
        self.assertEqual(result["newline"], "\n")
        self.assertEqual(len(result["hash"]), 64)

        result, status = api_core.api_editor_read({"path": "../outside.txt"})
        self.assertEqual(status, 400)
        self.assertIn("за пределами", result["error"])

    def test_rejects_binary_and_large_files(self):
        (self.ws / "binary.dat").write_bytes(b"abc\0def")
        (self.ws / "large.txt").write_bytes(b"x" * 1_000_001)

        result, status = api_core.api_editor_read({"path": "binary.dat"})
        self.assertEqual(status, 415)
        result, status = api_core.api_editor_read({"path": "large.txt"})
        self.assertEqual(status, 413)

    def test_saves_with_backup_and_rejects_stale_edits(self):
        source = self.ws / "note.txt"
        source.write_text("before\n", encoding="utf-8")
        opened, _ = api_core.api_editor_read({"path": "note.txt"})

        source.write_text("changed elsewhere\n", encoding="utf-8")
        result, status = api_core.api_editor_save({
            "path": "note.txt", "content": "after\n", "hash": opened["hash"],
        })
        self.assertEqual(status, 409)
        self.assertIn("изменился", result["error"])
        self.assertEqual(source.read_text(encoding="utf-8"), "changed elsewhere\n")

        source.write_text("before\n", encoding="utf-8")
        opened, _ = api_core.api_editor_read({"path": "note.txt"})
        from pcagent import state
        state.AUTO = True
        result, status = api_core.api_editor_save({
            "path": "note.txt", "content": "after\n", "hash": opened["hash"],
        })
        self.assertEqual(status, 200)
        self.assertTrue(result["ok"])
        self.assertEqual(source.read_text(encoding="utf-8"), "after\n")
        self.assertTrue(list((self.ws / ".agent_backup").glob("note.txt.*.bak")))

    def test_save_rejects_busy_agent_and_nonexistent_parent(self):
        from pcagent import state
        state.BUSY = True
        result, status = api_core.api_editor_save({"path": "new.txt", "content": "x", "hash": ""})
        self.assertEqual(status, 409)
        state.BUSY = False

        result, status = api_core.api_editor_save({
            "path": "missing/new.txt", "content": "x", "hash": "",
        })
        self.assertEqual(status, 400)
        self.assertIn("Папка", result["error"])

    def test_save_waits_for_the_existing_diff_confirmation(self):
        source = self.ws / "review.txt"
        source.write_text("before\n", encoding="utf-8")
        opened, _ = api_core.api_editor_read({"path": "review.txt"})
        from pcagent import state
        pending_before = set(state.PENDING)
        result = {}

        def save():
            result["response"] = api_core.api_editor_save({
                "path": "review.txt", "content": "after\n", "hash": opened["hash"],
            })

        worker = threading.Thread(target=save)
        worker.start()
        deadline = time.time() + 3
        pending = None
        while pending is None and time.time() < deadline:
            pending = next((key for key in state.PENDING if key not in pending_before), None)
            time.sleep(0.01)
        if pending is None:
            state.CANCEL.set()
            worker.join(timeout=1)
            self.fail("editor save did not request diff confirmation")
        self.assertEqual(source.read_text(encoding="utf-8"), "before\n")

        api_core.api_diff_answer({"id": pending, "mode": "all"})
        worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result["response"][1], 200)
        self.assertEqual(source.read_text(encoding="utf-8"), "after\n")


if __name__ == "__main__":
    unittest.main()
