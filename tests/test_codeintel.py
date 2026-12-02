# -*- coding: utf-8 -*-
"""Понимание кода по структуре: символы, определения, ссылки, диагностика, правка и переименование."""
import json
import pathlib
import shutil
import unittest
from unittest import mock

from pcagent import codeintel, fileops, registry, state
from tests.unit_base import UnitCase

PY = '''"""Модуль для проверки."""
import os
import sys
from json import dumps as to_json

LIMIT = 10
name = "x"


def helper(a, b=2, *, c):
    """Складывает значения."""
    return a + b + c


class Shape(Base):
    """Фигура."""
    sides = 4

    def __init__(self, size):
        self.size = size

    @property
    def area(self):
        return self.size ** 2

    async def load(self, path: str) -> bytes:
        def inner():
            return path
        return inner()

    @staticmethod
    def make():
        return Shape(1)


if True:
    def conditional():
        pass
'''

JS = '''// комментарий с function fake() {
const LIMIT = 5;
let counter = 0;
const text = "function inString() { }";
const tpl = `шаблон ${ {a: 1}.a } с function inTemplate() {}`;
const re = /function\\s+inRegex\\(\\) {/g;

function add(a, b) {
  return a + b;
}

async function fetchData(url) {
  const r = await fetch(`${url}/x`);
  return r.json();
}

export default function* gen() { yield 1; }

const arrow = (x, y) => {
  return x * y;
};
const short = z => z + 1;
export const asyncArrow = async (q) => { await q; };

class Animal extends Base {
  static count = 0;
  constructor(name) { super(); this.name = name; }
  speak() { return `${this.name} шумит`; }
  static async create() { return new Animal("x"); }
  get label() { return this.name; }
}

interface User { id: number; name: string }
type Id = string | number;
enum Color { Red, Green }
'''


def by_name(syms):
    return {(s["parent"] + "." if s["parent"] else "") + s["name"]: s for s in syms}


class PythonSymbols(UnitCase):
    def test_structure_ranges_and_signatures(self):
        syms = by_name(codeintel.py_symbols(PY))
        self.assertEqual(syms["helper"]["sig"], "def helper(a, b=2, *, c)")
        self.assertEqual(syms["helper"]["doc"], "Складывает значения.")
        self.assertEqual((syms["helper"]["line"], syms["helper"]["end"]), (10, 12))
        self.assertEqual(syms["Shape"]["kind"], "class")
        self.assertEqual(syms["Shape"]["sig"], "class Shape(Base)")
        self.assertEqual(syms["Shape.__init__"]["kind"], "method")
        self.assertEqual(syms["Shape.area"]["line"], 22, "в диапазон метода входит декоратор")
        self.assertEqual(syms["Shape.area"]["def_line"], 23)
        self.assertEqual(syms["Shape.load"]["sig"], "async def load(self, path: str) -> bytes")
        self.assertEqual(syms["Shape.load.inner"]["kind"], "function")
        self.assertEqual(syms["LIMIT"]["kind"], "constant")
        self.assertEqual(syms["name"]["kind"], "variable")
        self.assertIn("conditional", syms, "определения внутри if тоже находятся")

    def test_syntax_error_is_reported_not_raised_by_index(self):
        (self.ws / "bad.py").write_text("def f(:\n  pass\n")
        syms, err = codeintel.file_symbols(self.ws / "bad.py")
        self.assertEqual(syms, [])
        self.assertIn("строка 1", err)


class JavaScriptSymbols(UnitCase):
    def test_declarations_ranges_and_traps(self):
        syms = by_name(codeintel.js_symbols(JS))
        names = set(syms)
        for expected in ("add", "fetchData", "gen", "arrow", "short", "asyncArrow", "Animal", "Animal.constructor", "Animal.speak",
                         "Animal.create", "Animal.label", "LIMIT", "User", "Id", "Color"):
            self.assertIn(expected, names)
        for fake in ("fake", "inString", "inTemplate", "inRegex"):
            self.assertNotIn(fake, names, f"«{fake}» только в строке, шаблоне, комментарии или регулярке")
        self.assertEqual((syms["add"]["line"], syms["add"]["end"]), (8, 10))
        self.assertEqual(syms["Animal"]["kind"], "class")
        self.assertEqual(syms["Animal.create"]["kind"], "method")
        self.assertTrue(syms["Animal.create"]["sig"].startswith("static async create"))
        self.assertEqual(syms["arrow"]["kind"], "function")
        self.assertEqual(syms["arrow"]["end"] - syms["arrow"]["line"], 2)
        self.assertEqual(syms["LIMIT"]["kind"], "constant")
        self.assertEqual(syms["User"]["kind"], "interface")
        self.assertEqual(syms["gen"]["end"], syms["gen"]["line"], "однострочная функция")

    def test_tokenizer_handles_nested_templates_and_division(self):
        src = "const a = b / c / d;\nconst t = `x ${ `y ${z}` } w`;\nfunction f() { return 1; }\n"
        names = by_name(codeintel.js_symbols(src))
        self.assertIn("f", names)
        self.assertEqual(codeintel.js_balance_errors(src), [])

    def test_this_project_web_script_is_parsed(self):
        src = (pathlib.Path(__file__).resolve().parent.parent / "pcagent" / "web" / "app.js").read_text(encoding="utf-8")
        syms = by_name(codeintel.js_symbols(src))
        for name in ("api", "addItem", "renderTree", "onEvent", "fillPlan"):
            self.assertIn(name, syms)
        self.assertEqual(codeintel.js_balance_errors(src), [])


class SearchTools(UnitCase):
    def setUp(self):
        super().setUp()
        (self.ws / "mod.py").write_text(PY, encoding="utf-8")
        (self.ws / "app.js").write_text(JS, encoding="utf-8")

    def test_list_symbols(self):
        out = codeintel.t_list_symbols("mod.py")
        self.assertIn("class Shape(Base)", out)
        self.assertIn("def helper(a, b=2, *, c)  L10-12  — Складывает значения.", out)
        self.assertIn("Фигура.", out)
        self.assertIn("class Animal", codeintel.t_list_symbols())
        (self.ws / "notes.md").write_text("x")
        self.assertIn("не разбираю", codeintel.t_list_symbols("notes.md"))

    def test_find_symbol_ranks_and_shows_code(self):
        out = codeintel.t_find_symbol("helper")
        self.assertIn("mod.py:10-12  function  def helper(a, b=2, *, c)", out)
        self.assertIn("return a + b + c", out)
        out = codeintel.t_find_symbol("Shape.area")
        self.assertIn("Shape.area", out)
        self.assertIn("mod.py:22-24", out)
        self.assertIn("app.js", codeintel.t_find_symbol("Animal.speak"))
        self.assertIn("не найден", codeintel.t_find_symbol("нет_такого"))
        self.assertIn("Shape", codeintel.t_find_symbol("shape", kind="class"))

    def test_references_ignore_strings_and_comments(self):
        (self.ws / "use.py").write_text("from mod import helper\n# helper в комментарии\ntext = 'helper внутри строки'\nx = helper(1, c=2)\nobj.helper()\n", encoding="utf-8")
        out = codeintel.t_find_references("helper")
        self.assertIn("use.py:1:", out)
        self.assertIn("use.py:4:", out)
        self.assertIn("use.py:5:", out)                       # вызов метода с тем же именем считается по имени
        self.assertNotIn("use.py:2:", out)
        self.assertNotIn("use.py:3:", out)
        self.assertIn("[определение]", out)
        js = codeintel.t_find_references("add")
        self.assertIn("app.js:8", js)
        self.assertEqual(codeintel.find_refs("fake", {"app.js"}), [], "имя только в комментарии")
        self.assertEqual(codeintel.find_refs("inString", {"app.js"}), [])

    def test_index_follows_file_changes(self):
        self.assertIn("helper", codeintel.t_find_symbol("helper"))
        (self.ws / "mod.py").write_text("def other():\n    pass\n", encoding="utf-8")
        import os, time
        os.utime(self.ws / "mod.py", (time.time() + 5, time.time() + 5))
        self.assertIn("не найден", codeintel.t_find_symbol("helper"))
        self.assertIn("other", codeintel.t_find_symbol("other"))


class Diagnostics(UnitCase):
    def check(self, src, name="t.py"):
        (self.ws / name).write_text(src, encoding="utf-8")
        return codeintel.diagnostics_for(self.ws / name)

    def msgs(self, src, name="t.py"):
        return [(d["line"], d["sev"], d["msg"]) for d in self.check(src, name)]

    def test_syntax_error_has_line(self):
        r = self.msgs("x = 1\ndef f(:\n    pass\n")
        self.assertEqual(r[0][0], 2)
        self.assertEqual(r[0][1], "error")
        self.assertIn("синтаксиса", r[0][2])

    def test_undefined_name_found_with_line(self):
        r = self.msgs("import os\n\n\ndef f():\n    return os.getcwd() + undefined_thing\n")
        self.assertIn((5, "error", "имя «undefined_thing» не определено"), r)

    def test_no_false_positives_on_tricky_valid_code(self):
        src = '''
from __future__ import annotations
import os, re
try:
    import fancy
except ImportError:
    fancy = None

CONST = 3


def gen(items, key=lambda x: x):
    total = [y * 2 for y in items if y]
    pairs = {k: v for k, v in zip(items, items)}
    squares = (n for n in range(3))
    if (m := len(total)) > 1:
        print(m, pairs, list(squares), key)
    with open(os.devnull) as fh:
        fh.read()
    try:
        raise ValueError("x")
    except ValueError as err:
        print(err)
    global LATE
    LATE = 5
    return re.sub("a", "b", "c") + str(fancy) + str(CONST)


class K:
    attr = CONST
    items = [i for i in range(attr)]

    def method(self):
        return __class__, self.attr, __file__, __name__

    def later(self):
        return helper_defined_below()


def helper_defined_below():
    return LATE


def uses_star(*args, **kwargs):
    return args, kwargs, print


@staticmethod
def deco(fn):
    return fn


match_value = 1
'''
        self.assertEqual([m for m in self.msgs(src) if m[1] == "error"], [])

    def test_star_import_disables_name_check(self):
        self.assertEqual([m for m in self.msgs("from os.path import *\nprint(join('a'))\n") if m[1] == "error"], [])

    def test_wrong_calls_to_local_functions(self):
        src = "def f(a, b, *, c=1):\n    return a\n\n\nf(1)\nf(1, 2, 3)\nf(1, 2, d=4)\nf(1, 2)\nf(*[1, 2])\n"
        r = self.msgs(src)
        self.assertIn((5, "error", "f(): не передан обязательный аргумент «b»"), r)
        self.assertTrue(any(l == 6 and "не больше 2" in m for l, _, m in r))
        self.assertTrue(any(l == 7 and "«d»" in m for l, _, m in r))
        self.assertFalse(any(l in (8, 9) for l, _, _ in r), "правильные вызовы не ругаем")

    def test_unused_import_and_duplicate_function(self):
        r = self.msgs("import os\nimport sys\n\n\ndef f():\n    return sys\n\n\ndef f():\n    return 2\n")
        self.assertIn((1, "warning", "импорт «os» не используется"), r)
        self.assertTrue(any(l == 9 and "определена повторно" in m for l, _, m in r))

    def test_js_balance_and_node(self):
        r = self.msgs("function f() {\n  if (x) {\n    return 1;\n}\n", "a.js")
        self.assertTrue(r and r[0][1] == "error" and "не закрыта" in r[0][2])
        self.assertEqual(self.msgs("function f() { return `a${1}`; }\n", "ok.js"), [])
        r = self.msgs("let s = 'abc;\nlet t = 1;\n", "str.js")
        self.assertTrue(any("незакрытая строка" in m for _, _, m in r))

    @unittest.skipUnless(shutil.which("node"), "node не установлен")
    def test_node_catches_what_brackets_do_not(self):
        r = self.msgs("let a = ;\n", "n.js")
        self.assertTrue(r and r[0][1] == "error" and r[0][0] == 1)

    def test_json_html_css(self):
        r = self.msgs('{"a": 1,}\n', "d.json")
        self.assertTrue(r and "JSON" in r[0][2])
        r = self.msgs("<html><body><div><p>text</div></body></html>", "p.html")
        self.assertEqual(r, [], "p не отслеживается — это нормально для необязательных закрывающих тегов")
        r = self.msgs("<html><body><div><span>text</div></body></html>", "q.html")
        self.assertTrue(any("<span> не закрыт" in m for _, _, m in r))
        r = self.msgs("<script>function f() {</script>", "s.html")
        self.assertTrue(any("<script>" in m for _, _, m in r))
        self.assertTrue(self.msgs("a { color: red;\n", "s.css"))
        self.assertEqual(self.msgs("a { color: red; } /* c */\n", "ok.css"), [])

    def test_whole_project_report(self):
        (self.ws / "good.py").write_text("x = 1\n")
        (self.ws / "bad.py").write_text("def f(:\n")
        out = codeintel.t_diagnostics()
        self.assertIn("ошибок 1", out)
        self.assertIn("bad.py:1", out)
        self.assertIn("Проблем не найдено", codeintel.t_diagnostics("good.py"))

    def test_this_project_has_no_diagnostic_errors(self):
        """Самопроверка: на настоящем коде (40 файлов) диагностика не должна выдавать ложных ошибок."""
        state.WS = pathlib.Path(__file__).resolve().parent.parent
        out = codeintel.t_diagnostics("pcagent")
        self.assertRegex(out, r"ошибок 0\b|Проблем не найдено", out)


class Editing(UnitCase):
    def setUp(self):
        super().setUp()
        state.AUTO = True
        (self.ws / "mod.py").write_text(PY, encoding="utf-8")

    def test_repo_map_and_multi_file_exact_edit(self):
        (self.ws / "a.py").write_text("import os\n\ndef alpha():\n    return os.getcwd()\n", encoding="utf-8")
        (self.ws / "b.py").write_text("class Beta:\n    def run(self):\n        return 1\n", encoding="utf-8")
        state.WS = self.ws
        repo = codeintel.repo_map()
        self.assertIn("a.py imports=[os] symbols=[def alpha]", repo)
        self.assertIn("b.py symbols=[class Beta]", repo)
        res = codeintel.t_replace_across_files([
            {"path": "a.py", "old": "return os.getcwd()", "new": "return '/tmp'"},
            {"path": "b.py", "old": "return 1", "new": "return 2"},
        ])
        self.assertIn("Правки применены", res)
        self.assertIn("'/tmp'", (self.ws / "a.py").read_text(encoding="utf-8"))
        self.assertIn("return 2", (self.ws / "b.py").read_text(encoding="utf-8"))

    def test_multi_file_fuzzy_edit_and_undo(self):
        (self.ws / "a.py").write_text("def alpha():\n    value = 1\n    return value\n", encoding="utf-8")
        res = codeintel.t_replace_across_files([
            {"path": "a.py", "old": "def alpha():\n  value = 1\n  retun value",
             "new": "def alpha():\n    value = 3\n    return value\n"},
        ])
        self.assertIn("fuzzy", res)
        self.assertIn("value = 3", (self.ws / "a.py").read_text(encoding="utf-8"))
        rid = list(state.UNDO)[-1]
        self.assertIsNone(fileops.do_undo(rid))
        self.assertIn("value = 1", (self.ws / "a.py").read_text(encoding="utf-8"))

    def test_replace_method_keeps_decorator_scope_and_indent(self):
        res = codeintel.t_edit_symbol("mod.py", "Shape.area", "@property\ndef area(self):\n    return self.size * self.size\n")
        self.assertIn("Заменён method Shape.area", res)
        text = (self.ws / "mod.py").read_text(encoding="utf-8")
        self.assertIn("    @property\n    def area(self):\n        return self.size * self.size\n", text)
        self.assertIn("    async def load", text)                     # соседние методы на месте
        self.assertNotIn("** 2", text)
        compile(text, "mod.py", "exec")

    def test_replace_top_level_function_and_undo(self):
        codeintel.t_edit_symbol("mod.py", "helper", "def helper(a, b=2, *, c):\n    return a * b * c\n")
        self.assertIn("a * b * c", (self.ws / "mod.py").read_text(encoding="utf-8"))
        self.assertIsNone(fileops.do_undo(list(state.UNDO)[-1]))
        self.assertEqual((self.ws / "mod.py").read_text(encoding="utf-8"), PY)

    def test_edit_that_breaks_syntax_is_refused(self):
        res = codeintel.t_edit_symbol("mod.py", "helper", "def helper(a, b=2, *, c):\nreturn a\n")        # потерян отступ
        self.assertIn("Правка не применена", res)
        self.assertEqual((self.ws / "mod.py").read_text(encoding="utf-8"), PY, "файл не должен меняться")

    def test_ambiguous_and_missing_symbols(self):
        (self.ws / "two.py").write_text("class A:\n    def run(self):\n        pass\n\n\nclass B:\n    def run(self):\n        pass\n")
        self.assertIn("несколько", codeintel.t_edit_symbol("two.py", "run", "def run(self):\n    return 1\n"))
        self.assertIn("Заменён", codeintel.t_edit_symbol("two.py", "B.run", "def run(self):\n    return 1\n"))
        text = (self.ws / "two.py").read_text()
        self.assertEqual(text.count("return 1"), 1)
        self.assertIn("не найден", codeintel.t_edit_symbol("two.py", "C.run", "def run(self): pass"))

    def test_js_function_replacement(self):
        (self.ws / "a.js").write_text(JS, encoding="utf-8")
        codeintel.t_edit_symbol("a.js", "add", "function add(a, b) {\n  return a + b + 1;\n}\n")
        text = (self.ws / "a.js").read_text(encoding="utf-8")
        self.assertIn("a + b + 1", text)
        self.assertIn("async function fetchData", text)
        bad = codeintel.t_edit_symbol("a.js", "add", "function add(a, b) {\n  return a + b;\n")
        self.assertIn("Правка не применена", bad)

    def test_goes_through_review_when_not_auto(self):
        state.AUTO = False
        shown = []
        with mock.patch.object(fileops, "review_change", side_effect=lambda rel, old, new, title: (shown.append(title) or (None, ""))):
            res = codeintel.t_edit_symbol("mod.py", "helper", "def helper(a, b=2, *, c):\n    return 0\n")
        self.assertIn("отклонил", res)
        self.assertIn("Заменить function helper", shown[0])
        self.assertEqual((self.ws / "mod.py").read_text(encoding="utf-8"), PY)


class Renaming(UnitCase):
    def setUp(self):
        super().setUp()
        state.AUTO = True
        (self.ws / "lib.py").write_text('def total(items, *, scale=1):\n    """total считает сумму"""\n    return sum(items) * scale\n\n\nMSG = "total здесь строка"\n# total в комментарии\n', encoding="utf-8")
        (self.ws / "main.py").write_text('from lib import total\nimport lib\n\nres = total([1, 2], scale=3)\nalso = lib.total([3])\nпривет = "мир"; r2 = total([4])\n', encoding="utf-8")

    def test_python_rename_is_exact(self):
        res = codeintel.t_rename_symbol("total", "summa")
        self.assertIn("Переименовано total → summa", res)
        lib = (self.ws / "lib.py").read_text(encoding="utf-8")
        main = (self.ws / "main.py").read_text(encoding="utf-8")
        self.assertIn("def summa(items", lib)
        self.assertIn('MSG = "total здесь строка"', lib, "строки не трогаем")
        self.assertIn("# total в комментарии", lib, "комментарии не трогаем")
        self.assertIn('"""total считает сумму"""', lib)
        self.assertIn("from lib import summa", main)
        self.assertIn("res = summa([1, 2], scale=3)", main)
        self.assertIn("lib.summa([3])", main)
        self.assertIn('привет = "мир"; r2 = summa([4])', main, "смещения верны, даже если выше по строке есть не-ASCII текст")
        compile(main, "main.py", "exec")

    def test_keyword_argument_rename(self):
        codeintel.t_rename_symbol("scale", "factor")
        lib = (self.ws / "lib.py").read_text(encoding="utf-8")
        main = (self.ws / "main.py").read_text(encoding="utf-8")
        self.assertIn("*, factor=1", lib)
        self.assertIn("* factor", lib)
        self.assertIn("factor=3", main)

    def test_clash_is_refused_unless_forced(self):
        (self.ws / "main.py").write_text("summa = 1\nfrom lib import total\nprint(total, summa)\n", encoding="utf-8")
        res = codeintel.t_rename_symbol("total", "summa")
        self.assertIn("уже встречается", res)
        self.assertIn("def total", (self.ws / "lib.py").read_text(encoding="utf-8"))
        self.assertIn("Переименовано", codeintel.t_rename_symbol("total", "summa", force=True))

    def test_validation_and_scope(self):
        self.assertIn("идентификатор", codeintel.t_rename_symbol("total", "not valid"))
        self.assertIn("не найдено", codeintel.t_rename_symbol("нетТакого", "x"))
        codeintel.t_rename_symbol("total", "summa", path="lib.py")
        self.assertIn("def summa", (self.ws / "lib.py").read_text(encoding="utf-8"))
        self.assertIn("from lib import total", (self.ws / "main.py").read_text(encoding="utf-8"), "вне указанного файла не трогаем")

    def test_js_rename_skips_strings(self):
        (self.ws / "a.js").write_text("function go() { return 1; }\nconst s = 'go';\n// go\ngo();\n", encoding="utf-8")
        codeintel.t_rename_symbol("go", "run")
        self.assertEqual((self.ws / "a.js").read_text(encoding="utf-8"), "function run() { return 1; }\nconst s = 'go';\n// go\nrun();\n")

    def test_each_file_goes_through_review(self):
        state.AUTO = False
        titles = []
        with mock.patch.object(fileops, "review_change", side_effect=lambda rel, old, new, title: (titles.append(title) or (new, ""))):
            codeintel.t_rename_symbol("total", "summa")
        self.assertEqual(len(titles), 2)
        self.assertTrue(all("Переименовать total → summa" in t for t in titles))


class AfterWriteCheck(UnitCase):
    def test_write_file_reports_code_errors_right_away(self):
        state.AUTO = True
        res = fileops.t_write_file("broken.py", "def f(:\n    pass\n")
        self.assertIn("Записано: broken.py", res)
        self.assertIn("Проверка кода нашла ошибки", res)
        self.assertIn("broken.py:1", res)
        ok = fileops.t_write_file("fine.py", "x = 1\n")
        self.assertNotIn("Проверка кода", ok)
        notes = fileops.t_write_file("notes.txt", "def f(:\n")
        self.assertNotIn("Проверка кода", notes, "не код — не проверяем")

    def test_edit_file_reports_too(self):
        state.AUTO = True
        (self.ws / "a.py").write_text("x = 1\n")
        res = fileops.t_edit_file("a.py", "x = 1", "x = (1")
        self.assertIn("Проверка кода нашла ошибки", res)


class Registration(unittest.TestCase):
    def test_tools_are_registered(self):
        names = {t["function"]["name"]: t["function"] for t in registry.TOOLS}
        for n in ("list_symbols", "find_symbol", "find_references", "diagnostics", "edit_symbol", "rename_symbol"):
            self.assertIn(n, names)
            self.assertIn(n, registry.IMPL)
            self.assertGreater(len(names[n]["description"]), 40)
        from pcagent import prompts
        self.assertIn("list_symbols", prompts.system_prompt())


if __name__ == "__main__":
    unittest.main()
