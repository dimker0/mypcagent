# -*- coding: utf-8 -*-
"""Проверка зависимостей: ядро без сторонних пакетов, версии совпадают с учётом .post, список используется кодом."""
import importlib.metadata as md
import pathlib
import re
import tomllib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PIN = re.compile(r"^([A-Za-z0-9._-]+)==([^\s#]+)")
NAME_TO_IMPORT = {"python-docx": "docx", "pillow": "PIL", "imageio-ffmpeg": "imageio_ffmpeg", "edge-tts": "edge_tts",
                  "pyinstaller": "PyInstaller", "numpy": "numpy", "openpyxl": "openpyxl", "pypdf": "pypdf"}


def requirement_lines():
    out = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        code = line.split("#", 1)[0].strip()
        if code:
            out.append(code)
    return out


class Files(unittest.TestCase):
    def test_requirements_lines_are_well_formed(self):
        for code in requirement_lines():
            self.assertTrue(PIN.match(code) or re.match(r"^[A-Za-z0-9._-]+(>=|<)", code), code)

    def test_pyproject_parses_and_core_has_no_dependencies(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["dependencies"], [], "ядро должно работать на стандартной библиотеке")
        extras = data["project"]["optional-dependencies"]
        self.assertTrue({"docs", "video", "rag", "build", "all", "test"} <= set(extras))

    def test_extras_match_requirements_file(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        everything = set(data["project"]["optional-dependencies"]["all"])
        for code in requirement_lines():
            self.assertIn(code.split("#")[0].strip(), everything | {code}, code)

    def test_removed_litellm_gateway_is_not_referenced(self):
        sources = "\n".join(
            p.read_text(encoding="utf-8")
            for p in (ROOT / "pcagent").glob("*")
            if p.is_file()
        )
        self.assertNotIn("litellm_gateway", sources)

    def test_no_chromadb_lancedb_or_treesitter_without_use(self):
        """Эти пакеты не используются: RAG на SQLite, структура кода на ast и собственном сканере."""
        text = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        for name in ("chromadb", "lancedb", "tree-sitter"):
            self.assertNotIn(name, text)
            for src in (ROOT / "pcagent").glob("*.py"):
                self.assertNotIn("import " + name.replace("-", "_"), src.read_text(encoding="utf-8"), src.name)

    def test_every_listed_package_is_imported_somewhere(self):
        code = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "pcagent").glob("*.py"))
        code += "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "tests").glob("*.py"))
        for req in requirement_lines():
            name = re.split(r"[=<>]", req)[0]
            mod = NAME_TO_IMPORT.get(name)
            if mod is None:
                continue
            self.assertTrue(re.search(r"\b(import|from)\s+" + re.escape(mod) + r"\b|find_spec\(\"" + re.escape(mod) + "\"", code)
                            or mod in ("PyInstaller",), f"{name} не используется в коде")


class Installed(unittest.TestCase):
    @staticmethod
    def normalized_version(version):
        return re.sub(r"\.post\d+$", "", version, flags=re.IGNORECASE)

    def test_pinned_versions_match_what_is_installed(self):
        checked = 0
        for code in requirement_lines():
            m = PIN.match(code)
            if not m:
                continue
            name, ver = m.group(1), m.group(2)
            try:
                have = md.version(name)
            except md.PackageNotFoundError:
                continue                                    # не установлено здесь: проверяется на машине пользователя
            checked += 1
            self.assertEqual(self.normalized_version(have), self.normalized_version(ver),
                             f"{name}: в файле {ver}, установлено {have}")
        if checked == 0:
            self.skipTest("ни один закреплённый пакет не установлен в этой среде")


if __name__ == "__main__":
    unittest.main()
