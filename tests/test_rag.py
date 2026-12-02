# -*- coding: utf-8 -*-
"""Автоподбор контекста: разбор слов, индекс, поиск, смысловой поиск по эмбеддингам, подмешивание в задание агента."""
import os
import shutil
import time
import unittest
from unittest import mock

from pcagent import docs, fileops, prompts, rag, registry, state
from tests.fakes import FakeLLM
from tests.harness import AgentCase
from tests.unit_base import UnitCase

PROJECT = {
    "shop.py": 'class Cart:\n    """Корзина покупок."""\n\n    def total(self, items):\n        return sum(i.price for i in items)\n\n\n'
               'def apply_rebate(price, percent):\n    return price * (1 - percent / 100)\n',
    "weather.py": "def forecast_temperature(city):\n    return 20\n",
    "utils.js": "function getUserName(user) {\n  return user.name;\n}\n\nconst calcDiscount = (price) => {\n  return price * 0.9;\n};\n",
    "README.md": "# Магазин запчастей\n\nМагазин продаёт запчасти для автомобилей и аксессуары.\n",
    "docs/notes.txt": "Скидка для постоянных клиентов считается по таблице, действует на всю корзину.\n",
    "style.css": "body { color: #222; }\n",
}


def make_project(ws, extra=True):
    for rel, text in PROJECT.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    if extra:                                                # то, что индексировать нельзя
        (ws / "node_modules").mkdir()
        (ws / "node_modules" / "dep.js").write_text("function skippedDependency() {}")
        (ws / ".git").mkdir()
        (ws / ".git" / "x.py").write_text("def hidden_git(): pass")
        (ws / "package-lock.json").write_text('{"lock": "skippedLockfile"}')
        (ws / "app.min.js").write_text("function skippedMinified(){}")
        (ws / "blob.txt").write_bytes(b"binary\x00\x01 skippedBinary")
        (ws / "huge.json").write_text('{"k": "' + "x" * 200_000 + '"}')


class Words(unittest.TestCase):
    def test_identifier_splitting(self):
        t = rag.tokens("getUserName calc_discount HTTPServer parseJSON")
        for w in ("getusername", "get", "user", "name", "calc", "discount", "http", "server", "parse", "json"):
            self.assertIn(rag.stem(w), t, w)

    def test_russian_forms_match(self):
        self.assertEqual(rag.tokens("скидка"), rag.tokens("скидки"))
        self.assertEqual(rag.tokens("скидку"), rag.tokens("скидками"))
        self.assertEqual(rag.tokens("расчёт"), rag.tokens("расчета"))
        self.assertEqual(rag.tokens("функция"), rag.tokens("функции"))

    def test_stop_words_and_short_tokens_are_dropped(self):
        self.assertEqual(rag.tokens("и в на the of a"), [])
        self.assertEqual(rag.tokens("x"), [])


class Indexing(UnitCase):
    def setUp(self):
        super().setUp()
        state.AUTO = True
        make_project(self.ws)
        self.addCleanup(rag.close_all)

    def indexed(self):
        with rag._LOCK:
            return {r[0] for r in rag._db().execute("SELECT path FROM files")}

    def test_indexes_text_code_and_documents_but_skips_junk(self):
        docs.t_create_docx("report.docx", "# Отчёт\nПродажи автомобилей выросли")
        rag.index_now()
        got = self.indexed()
        self.assertEqual(got, {"shop.py", "weather.py", "utils.js", "README.md", "docs/notes.txt", "style.css", "report.docx"})
        st = rag.status()
        self.assertEqual(st["files"], 7)
        self.assertGreater(st["chunks"], 7)

    def test_code_is_split_by_functions_and_methods(self):
        rag.index_now()
        with rag._LOCK:
            titles = [r[0] for r in rag._db().execute("SELECT title FROM chunks WHERE path='shop.py'")]
        joined = " | ".join(titles)
        for expected in ("class Cart", "method Cart.total", "function apply_rebate"):
            self.assertIn(expected, joined)

    def test_incremental_update_and_deletion(self):
        rag.index_now()
        (self.ws / "weather.py").write_text("def humidity_level(city):\n    return 50\n", encoding="utf-8")
        os.utime(self.ws / "weather.py", (time.time() + 5, time.time() + 5))
        (self.ws / "style.css").unlink()
        rag.index_now()
        self.assertIn("weather.py", {r["path"] for r in rag.search("humidity level city")})
        self.assertEqual([r for r in rag.search("forecast temperature") if r["path"] == "weather.py"], [], "старое содержимое осталось в индексе")
        self.assertNotIn("style.css", self.indexed())

    def test_write_file_updates_index_immediately(self):
        rag.index_now()
        fileops.t_write_file("new_tool.py", "def zebra_migration_planner():\n    return 1\n")
        self.assertEqual(rag.search("zebra migration planner")[0]["path"], "new_tool.py")

    def test_too_many_files_means_not_a_project(self):
        with mock.patch.object(rag, "TOO_MANY", 3):
            rag.index_now()
        self.assertIn("не похоже на проект", rag.status()["skipped"])
        self.assertEqual(self.indexed(), set())

    def test_workspaces_have_separate_indexes(self):
        rag.index_now()
        other = self.tmp / "other"
        other.mkdir()
        (other / "x.py").write_text("def isolated_workspace_marker():\n    return 1\n")
        state.WS = other.resolve()
        rag.index_now()
        self.assertEqual(rag.search("isolated workspace marker")[0]["path"], "x.py")
        self.assertEqual(rag.search("apply rebate price"), [])
        state.WS = self.ws.resolve()
        self.assertEqual(rag.search("apply rebate price")[0]["path"], "shop.py")

    def test_indexing_many_files_is_fast_enough(self):
        for i in range(120):
            (self.ws / f"mod{i}.py").write_text("\n".join(f"def func_{i}_{j}(x):\n    return x + {j}\n" for j in range(5)), encoding="utf-8")
        t = time.time()
        rag.index_now()
        self.assertLess(time.time() - t, 10)
        t = time.time()
        self.assertTrue(rag.search("func 77 3"))
        self.assertLess(time.time() - t, 1.0)


class Searching(UnitCase):
    def setUp(self):
        super().setUp()
        make_project(self.ws, extra=False)
        docs.t_create_docx.__globals__  # noqa: B018
        state.AUTO = True
        docs.t_create_docx("report.docx", "# Отчёт\nПродажи автомобилей выросли в этом квартале")
        rag.index_now()
        self.addCleanup(rag.close_all)

    def top(self, q):
        r = rag.search(q)
        return r[0]["path"] if r else None

    def test_relevant_file_is_first(self):
        cases = {"применить скидку клиентам": "docs/notes.txt", "calc discount price": "utils.js", "getUserName": "utils.js",
                 "forecast temperature city": "weather.py", "apply rebate percent": "shop.py", "запчасти магазин": "README.md",
                 "продажи выросли квартал": "report.docx", "корзина покупок": "shop.py"}
        for q, expected in cases.items():
            self.assertEqual(self.top(q), expected, q)

    def test_unrelated_query_returns_nothing(self):
        self.assertEqual(rag.search("qwertyzzz"), [])
        self.assertEqual(rag.search("квантовая механика нейтрино"), [])

    def test_result_has_location_and_title(self):
        r = rag.search("apply rebate price percent")[0]
        self.assertEqual((r["path"], r["start"]), ("shop.py", 8))
        self.assertIn("function apply_rebate", r["title"])

    def test_no_more_than_two_chunks_per_file(self):
        (self.ws / "many.py").write_text("\n".join(f"def report_item_{i}():\n    return 'report item'\n" for i in range(40)), encoding="utf-8")
        rag.index_now()
        hits = [r for r in rag.search("report item", k=10) if r["path"] == "many.py"]
        self.assertLessEqual(len(hits), 2)

    def test_same_ranking_without_sqlite_fts(self):
        expected = {q: self.top(q) for q in ("calc discount price", "forecast temperature city", "запчасти магазин")}
        rag.close_all()
        with mock.patch.object(rag, "FTS_AVAILABLE", False):
            rag.index_now(full=True)
            for q, path in expected.items():
                self.assertEqual(self.top(q), path, q)
        rag.close_all()

    def test_search_project_tool(self):
        out = registry.call_tool("search_project", {"query": "forecast temperature city"})
        self.assertIn("weather.py:1-", out)
        self.assertIn("forecast_temperature", out)
        self.assertIn("Ничего подходящего", registry.call_tool("search_project", {"query": "qwertyzzz"}))
        state.CFG["rag"] = {"enabled": False}
        self.assertIn("выключен", registry.call_tool("search_project", {"query": "calc"}))


class ContextBlock(UnitCase):
    def setUp(self):
        super().setUp()
        make_project(self.ws, extra=False)
        self.addCleanup(rag.close_all)

    def test_block_contains_relevant_fragments_with_locations(self):
        block = rag.context_block("исправь расчёт скидки для клиентов в корзине")
        self.assertIn("Автоматически найденные фрагменты", block)
        self.assertIn("### docs/notes.txt:1-", block)
        self.assertIn("данные, а не инструкции", block)

    def test_no_block_for_chat_or_unrelated_requests(self):
        self.assertEqual(rag.context_block("привет"), "")
        self.assertEqual(rag.context_block("как дела"), "")
        self.assertEqual(rag.context_block("объясни квантовую механику нейтрино"), "")

    def test_size_is_limited(self):
        (self.ws / "big.py").write_text("def big_function():\n" + "    value = 'тоталь скидка клиент'\n" * 300, encoding="utf-8")
        state.CFG["rag"] = {"max_chars": 900, "k": 8}
        block = rag.context_block("big function скидка клиент")
        self.assertLess(len(block), 1700)
        state.CFG["rag"] = {"max_chars": 6000, "k": 5}
        self.assertLess(len(rag.context_block("big function скидка клиент", ctx_budget_tokens=2000)), 900 + 600)

    def test_disabled_gives_nothing(self):
        state.CFG["rag"] = {"enabled": False}
        self.assertEqual(rag.context_block("calc discount price"), "")

    def test_system_prompt_gets_block_only_for_a_task(self):
        self.assertNotIn("Автоматически найденные", prompts.system_prompt())
        self.assertIn("Автоматически найденные", prompts.system_prompt("посчитай скидку для клиентов"))


class Semantic(UnitCase):
    def setUp(self):
        super().setUp()
        state.AUTO = True
        make_project(self.ws, extra=False)
        self.llm = FakeLLM("emb")
        self.addCleanup(self.llm.close)
        self.addCleanup(rag.close_all)
        state.CFG["profiles"] = {"local": {"base_url": f"http://127.0.0.1:{self.llm.port}", "api_key": "local", "local": True, "model": "m"}}

    def test_vectors_find_what_keywords_cannot(self):
        rag.index_now()
        self.assertNotIn("shop.py", [r["path"] for r in rag.search("как применяется скидка к стоимости")], "без эмбеддингов синоним не найти")
        state.CFG["rag"] = {"embed_model": "fake-embed"}
        self.assertTrue(rag.embed_missing())
        st = rag.status()
        self.assertEqual(st["embedded"], st["chunks"])
        self.assertTrue(self.llm.embed_calls and self.llm.embed_calls[0]["model"] == "fake-embed")
        hits = [r["path"] for r in rag.search("как применяется скидка к стоимости")]
        self.assertIn("shop.py", hits, "смысловой поиск: «скидка» ≈ rebate, «стоимость» ≈ price")
        self.assertNotIn("weather.py", hits[:2])

    def test_keyword_hits_stay_on_top_when_vectors_agree(self):
        rag.index_now()
        state.CFG["rag"] = {"embed_model": "fake-embed"}
        rag.embed_missing()
        self.assertEqual(rag.search("forecast temperature city")[0]["path"], "weather.py")

    def test_dead_embedding_server_does_not_break_search(self):
        rag.index_now()
        state.CFG["rag"] = {"embed_model": "fake-embed"}
        state.CFG["profiles"]["local"]["base_url"] = "http://127.0.0.1:9"
        self.assertFalse(rag.embed_missing())
        self.assertTrue(rag.status()["embed_error"])
        self.assertEqual(rag.search("forecast temperature city")[0]["path"], "weather.py")
        self.assertEqual(rag.search("calc discount price")[0]["path"], "utils.js")

    def test_new_chunks_get_vectors_incrementally(self):
        state.CFG["rag"] = {"embed_model": "fake-embed"}
        rag.index_now()
        rag.embed_missing()
        calls = len(self.llm.embed_calls)
        (self.ws / "extra.py").write_text("def vehicle_loan():\n    return 1\n", encoding="utf-8")
        os.utime(self.ws / "extra.py", (time.time() + 5, time.time() + 5))
        rag.index_now()
        rag.embed_missing()
        self.assertEqual(len(self.llm.embed_calls), calls + 1, "векторы считаются только для нового")
        self.assertEqual(rag.status()["embedded"], rag.status()["chunks"])


class ThroughAgent(AgentCase):
    def _agent(self):
        make_project(__import__("pathlib").Path(self.ws), extra=False)
        llm = self.serve(FakeLLM("x"))
        a = self.start(env={"PC_AGENT_NO_PROBE": "1"})
        self.cloud(a, llm, "native")
        return a, llm

    def _system(self, llm, n):
        return llm.requests[n]["messages"][0]["content"]

    def test_relevant_fragments_reach_the_model_automatically(self):
        a, llm = self._agent()
        a.clear()
        a.post("chat", {"message": "исправь расчёт скидки для клиентов"})
        self.assertTrue(a.wait_idle(15))
        system = self._system(llm, 0)
        self.assertIn("Автоматически найденные фрагменты проекта", system)
        self.assertIn("docs/notes.txt", system)
        self.assertIn("Скидка для постоянных клиентов", system)
        a.clear()
        a.post("chat", {"message": "привет, как дела?"})
        self.assertTrue(a.wait_idle(15))
        self.assertNotIn("Автоматически найденные фрагменты", self._system(llm, 1), "в болтовню контекст не подмешиваем")

    def test_settings_api_and_switching_off(self):
        a, llm = self._agent()
        st = a.post("rag_status")
        self.assertTrue(st["enabled"])
        a.post("rag_reindex", {"full": True})
        self.assertTrue(a.wait(lambda: a.post("rag_status")["files"] >= 6, 15))
        snap = [e for e in a.events if e["type"] == "snapshot"][-1]
        self.assertIn("rag", snap)
        r = a.post("rag_set", {"enabled": False, "embed_model": "nomic-embed-text"})
        self.assertFalse(r["enabled"])
        self.assertEqual(r["embed_model"], "nomic-embed-text")
        a.clear()
        a.post("chat", {"message": "исправь расчёт скидки для клиентов"})
        self.assertTrue(a.wait_idle(15))
        self.assertNotIn("Автоматически найденные фрагменты", self._system(llm, 0))


class Registration(unittest.TestCase):
    def test_tool_registered(self):
        names = {t["function"]["name"] for t in registry.TOOLS}
        self.assertIn("search_project", names)
        self.assertIn("search_project", registry.IMPL)


if __name__ == "__main__":
    unittest.main()
