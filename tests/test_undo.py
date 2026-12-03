# -*- coding: utf-8 -*-
"""Проверка отката задачи и порядка операций."""
from pcagent import fileops, state
from tests.unit_base import UnitCase


class TaskUndo(UnitCase):
    def setUp(self):
        super().setUp()
        state.TASK["id"] = "task-1"

    def test_group_undo_restores_edits_and_removes_new_files(self):
        existing = self.ws / "existing.txt"
        existing.write_text("before", encoding="utf-8")
        backup = fileops.backup(existing)
        existing.write_text("after", encoding="utf-8")
        fileops.set_undo({"kind": "file", "path": str(existing), "bak": str(backup)})

        created = self.ws / "created.txt"
        created.write_text("new", encoding="utf-8")
        fileops.set_undo({"kind": "file", "path": str(created), "bak": None})

        self.assertTrue(all(rec["task_id"] == "task-1" for rec in state.UNDO.values()))
        self.assertIsNone(fileops.do_undo_task("task-1"))
        self.assertEqual(existing.read_text(encoding="utf-8"), "before")
        self.assertFalse(created.exists())
        self.assertFalse(state.UNDO)
        self.assertTrue(list((self.ws / ".agent_trash").glob("*")))

    def test_invalid_operation_prevents_any_group_undo(self):
        created = self.ws / "created.txt"
        created.write_text("new", encoding="utf-8")
        fileops.set_undo({"kind": "file", "path": str(created), "bak": None})
        outside = self.tmp / "outside.txt"
        state.UNDO["unsafe"] = {
            "kind": "file",
            "path": str(outside),
            "bak": None,
            "task_id": "task-1",
        }

        error = fileops.do_undo_task("task-1")

        self.assertIn("вне рабочей папки", error)
        self.assertTrue(created.is_file())
        self.assertEqual(len(state.UNDO), 2)

    def test_group_undo_removes_new_nested_directories(self):
        state.AUTO = True
        fileops.ensure_dirs(self.ws / "new" / "nested")
        created = self.ws / "new" / "nested" / "file.txt"
        created.write_text("new", encoding="utf-8")
        fileops.set_undo({"kind": "file", "path": str(created), "bak": None})

        self.assertIsNone(fileops.do_undo_task("task-1"))
        self.assertFalse((self.ws / "new").exists())
