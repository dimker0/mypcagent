# -*- coding: utf-8 -*-
"""Построчный просмотр изменений: движок сравнения, интерфейс (Node) и сквозной сценарий через агента."""
import os
import random
import shutil
import subprocess
import unittest

from pcagent import diffing, state
from tests.fakes import FakeLLM
from tests.harness import AgentCase, ROOT

OLD = "a\nb\nc\nd\ne\nf\ng\nh\n"
NEW = "a\nB\nc\nd\ne\nf\nG\nh\n"


def decisions(view, rm=None, ad=None):
    """Все строки приняты, кроме перечисленных: rm/ad = {id блока: [индексы отклонённых строк]}."""
    out = {"rm": {}, "ad": {}}
    for b in view["blocks"]:
        if b["t"] == "ch":
            out["rm"][str(b["id"])] = [i not in (rm or {}).get(b["id"], []) for i in range(len(b["rm"]))]
            out["ad"][str(b["id"])] = [i not in (ad or {}).get(b["id"], []) for i in range(len(b["ad"]))]
    return out


class Engine(unittest.TestCase):
    def test_view_structure_and_context(self):
        v = diffing.build_view(OLD, NEW)
        self.assertEqual((v["add"], v["del"]), (2, 2))
        kinds = [b["t"] for b in v["blocks"]]
        self.assertEqual(kinds, ["eq", "ch", "eq", "ch", "eq"])
        first_eq = v["blocks"][0]
        self.assertEqual((first_eq["head"], first_eq["tail"]), ([], [(1, "a")]))        # перед первым изменением — только хвост контекста
        mid = v["blocks"][2]
        self.assertEqual([t for _, t in mid["head"]], ["c", "d", "e"][:3 - 1 + 1][:3])
        self.assertEqual(mid["hidden"], 0)
        ch = v["blocks"][1]
        self.assertEqual((ch["rm"], ch["ad"], ch["a_no"]), (["b"], ["B"], 2))

    def test_long_unchanged_runs_are_collapsed(self):
        old = "".join(f"line{i}\n" for i in range(100))
        new = old.replace("line50\n", "CHANGED\n")
        v = diffing.build_view(old, new)
        eq = [b for b in v["blocks"] if b["t"] == "eq"]
        self.assertEqual(len(eq[0]["tail"]), 3)
        self.assertEqual(eq[0]["hidden"], 50 - 3)
        self.assertEqual(eq[1]["hidden"], 49 - 3)

    def test_accept_all_and_reject_all_are_exact_for_random_files(self):
        random.seed(7)
        words = ["alpha", "beta", "gamma", "delta", "eps", "zeta"]
        for _ in range(1500):
            def make(n):
                return "".join(random.choice(words) + random.choice(["\n", "\r\n"]) for _ in range(n))
            old, new = make(random.randint(0, 12)), make(random.randint(0, 12))
            if random.random() < .3:
                new = old.replace("beta", "BETA", 1)
            if random.random() < .2:
                old = old.rstrip("\r\n")                                  # файл без перевода строки в конце
            v = diffing.build_view(old, new)
            self.assertEqual(diffing.apply(old, new), new)
            self.assertEqual(diffing.apply(old, new, decisions(v, {b["id"]: list(range(len(b["rm"]))) for b in v["blocks"] if b["t"] == "ch"},
                                                             {b["id"]: list(range(len(b["ad"]))) for b in v["blocks"] if b["t"] == "ch"})), old)

    def test_partial_by_block_and_by_line(self):
        v = diffing.build_view(OLD, NEW)
        self.assertEqual(diffing.apply(OLD, NEW, decisions(v, {1: [0]}, {1: [0]})), "a\nB\nc\nd\ne\nf\ng\nh\n")   # второй блок отклонён
        self.assertEqual(diffing.apply(OLD, NEW, decisions(v, {0: [0]}, {})), "a\nb\nB\nc\nd\ne\nf\nG\nh\n")      # B добавлено, но b не удалено
        self.assertEqual(diffing.apply(OLD, NEW, decisions(v, {}, {0: [0], 1: [0]})), "a\nc\nd\ne\nf\nh\n")        # только удаления
        self.assertEqual(diffing.apply("", "x\ny\n", {"rm": {}, "ad": {"0": [False, True]}}), "y\n")               # частично принятый новый файл

    def test_missing_end_of_line_in_the_middle_is_repaired(self):
        out = diffing.apply("a\nlast", "a\nlast\nnew\n")
        self.assertEqual(out, "a\nlast\nnew\n")
        self.assertEqual(diffing.apply("a\r\nb", "a\r\nb\r\nc\r\n"), "a\r\nb\r\nc\r\n")

    def test_tally_reports_what_was_rejected(self):
        v = diffing.build_view(OLD, NEW)
        accepted, total, rejected = diffing.tally(v, decisions(v, {1: [0]}, {1: [0]}))
        self.assertEqual((accepted, total), (2, 4))
        self.assertTrue(any("g" in r for r in rejected) and any("G" in r for r in rejected))

    def test_huge_files_fall_back(self):
        big = "x\n" * (diffing.MAX_LINES + 1)
        self.assertIsNone(diffing.build_view(big, big + "y\n"))
        self.assertEqual(diffing.apply(big, big + "y\n"), big + "y\n")

    def test_view_text_for_messengers(self):
        text = diffing.view_text(diffing.build_view(OLD, NEW))
        self.assertIn("- b", text)
        self.assertIn("+ B", text)


@unittest.skipUnless(shutil.which("node"), "node не установлен")
class Interface(unittest.TestCase):
    def test_diff_component(self):
        r = subprocess.run(["node", str(ROOT / "tests" / "js" / "test_diff.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("JS diff tests OK", r.stdout)


class ThroughAgent(AgentCase):
    def _agent(self, auto=False):
        (open(os.path.join(self.ws, "list.txt"), "w", encoding="utf-8")).write(OLD)
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, "editor")
        a.post("auto", {"value": auto})
        a.clear()
        a.post("chat", {"message": "измени файл list.txt"})
        return a

    def _read(self):
        return open(os.path.join(self.ws, "list.txt"), encoding="utf-8").read()

    def test_nothing_is_written_until_the_user_decides_then_partial_apply(self):
        a = self._agent()
        self.assertTrue(a.wait(lambda: a.items("diff")))
        item = a.items("diff")[0]
        self.assertEqual((item["state"], item["path"]), ("pending", "list.txt"))
        self.assertEqual((item["view"]["add"], item["view"]["del"]), (2, 2))
        self.assertEqual(self._read(), OLD, "файл изменён до решения пользователя")
        dec = decisions(item["view"], {1: [0]}, {1: [0]})                  # принять первый блок, отклонить второй
        a.post("diff_answer", {"id": item["id"], "mode": "partial", **dec})
        self.assertTrue(a.wait_idle())
        self.assertEqual(self._read(), "a\nB\nc\nd\ne\nf\ng\nh\n")
        patch = [e["patch"] for e in a.events if e["type"] == "update" and e["id"] == item["id"]][-1]
        self.assertEqual(patch["state"], "partial")
        self.assertIn("decisions", patch)
        tool_result = [e["patch"]["result"] for e in a.events if e["type"] == "update" and "result" in e["patch"]][0]
        self.assertIn("принял 2 из 4", tool_result)
        self.assertIn("не добавлять: G", tool_result)                        # модель узнаёт, что отклонено

    def test_line_level_choice(self):
        a = self._agent()
        self.assertTrue(a.wait(lambda: a.items("diff")))
        item = a.items("diff")[0]
        a.post("diff_answer", {"id": item["id"], "mode": "partial", **decisions(item["view"], {0: [0]}, {1: [0]})})
        self.assertTrue(a.wait_idle())
        # b не удалено (удаление отклонено), B добавлено; g удалено (принято), а G не добавлено (отклонено)
        self.assertEqual(self._read(), "a\nb\nB\nc\nd\ne\nf\nh\n")

    def test_reject_all_keeps_file_and_all_keeps_model_text(self):
        a = self._agent()
        self.assertTrue(a.wait(lambda: a.items("diff")))
        a.post("diff_answer", {"id": a.items("diff")[0]["id"], "mode": "none"})
        self.assertTrue(a.wait_idle())
        self.assertEqual(self._read(), OLD)
        self.assertIn("отклонил", [e["patch"]["result"] for e in a.events if e["type"] == "update" and "result" in e["patch"]][0])

    def test_all_and_always_and_legacy_confirm_button(self):
        a = self._agent()
        self.assertTrue(a.wait(lambda: a.items("diff")))
        a.post("confirm", {"id": a.items("diff")[0]["id"], "answer": "yes"})        # старые кнопки «Разрешить» тоже работают
        self.assertTrue(a.wait_idle())
        self.assertEqual(self._read(), NEW)
        open(os.path.join(self.ws, "list.txt"), "w", encoding="utf-8").write(OLD)
        a.clear()
        a.post("chat", {"message": "измени файл list.txt ещё раз"})
        self.assertTrue(a.wait(lambda: a.items("diff")))
        a.post("diff_answer", {"id": a.items("diff")[0]["id"], "mode": "always"})
        self.assertTrue(a.wait_idle())
        self.assertTrue(any(e["type"] == "auto" and e["value"] is True for e in a.events), "«Всегда принимать» включает автопринятие")

    def test_auto_mode_applies_but_still_shows_the_diff(self):
        a = self._agent(auto=True)
        self.assertTrue(a.wait_idle())
        self.assertEqual(self._read(), NEW)
        item = a.items("diff")[0]
        self.assertEqual(item["state"], "applied")
        self.assertEqual(item["view"]["add"], 2)

    def test_new_file_is_reviewed_too(self):
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, "native")
        a.clear()
        a.post("chat", {"message": "создай заметку"})
        self.assertTrue(a.wait(lambda: a.items("diff")))
        item = a.items("diff")[0]
        self.assertTrue(item["new_file"])
        self.assertEqual(item["view"]["blocks"][0]["ad"], ["привет"])
        self.assertFalse(os.path.exists(os.path.join(self.ws, "notes.txt")))
        a.post("diff_answer", {"id": item["id"], "mode": "all"})
        self.assertTrue(a.wait_idle())
        self.assertEqual(open(os.path.join(self.ws, "notes.txt"), encoding="utf-8").read(), "привет")

    def test_undo_still_restores_after_partial_apply(self):
        a = self._agent()
        self.assertTrue(a.wait(lambda: a.items("diff")))
        item = a.items("diff")[0]
        a.post("diff_answer", {"id": item["id"], "mode": "all"})
        self.assertTrue(a.wait_idle())
        undo = [e["patch"]["undo"] for e in a.events if e["type"] == "update" and e["patch"].get("undo")][0]
        self.assertTrue(a.post("undo", {"id": undo}).get("ok"))
        self.assertEqual(self._read(), OLD)


if __name__ == "__main__":
    unittest.main()
