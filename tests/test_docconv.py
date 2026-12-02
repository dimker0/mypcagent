# -*- coding: utf-8 -*-
"""Конвертация документов (md, html, docx) и извлечение текста (PDF, Word, текст) для агента и для RAG."""
import importlib.util
import unittest
from unittest import mock

from pcagent import docconv, fileops, rag, registry, state
from tests.unit_base import UnitCase

HAS_DOCX = importlib.util.find_spec("docx") is not None
HAS_PYPDF = importlib.util.find_spec("pypdf") is not None or importlib.util.find_spec("PyPDF2") is not None
MD = ("# Отчёт\n\nПривет, **мир**!\n\n## Список\n- пункт один\n- пункт **два**\n\n"
      "| Имя | Цена |\n|---|---|\n| Эвакуатор | 5000 |\n| Самосвал | 7000 |\n\nКонец.\n")


def make_pdf(path, pages):
    """Минимальный PDF с текстом (латиница, шрифт Helvetica). pages — список строк; пустая строка = страница без текста."""
    objs = {}
    n = 3 + 2 * len(pages)
    objs[1] = "<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objs[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>"
    objs[3] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    for i, text in enumerate(pages):
        page_id, content_id = 4 + 2 * i, 5 + 2 * i
        objs[page_id] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] "
                         f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>")
        stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET" if text else ""
        objs[content_id] = f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"
    out = b"%PDF-1.4\n"
    offsets = {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n{objs[num]}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {n + 1}\n0000000000 65535 f \n".encode()
    for num in range(1, n + 1):
        out += f"{offsets[num]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {n + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)


class Convert(UnitCase):
    def setUp(self):
        super().setUp()
        state.AUTO = True
        self.addCleanup(rag.close_all)

    def put(self, name, text):
        (self.ws / name).write_text(text, encoding="utf-8")

    def read(self, name):
        return (self.ws / name).read_text(encoding="utf-8")

    @unittest.skipUnless(HAS_DOCX, "python-docx не установлен")
    def test_markdown_to_word_keeps_structure(self):
        import docx
        self.put("a.md", MD)
        res = docconv.t_convert_doc("a.md", "a.docx")
        self.assertIn("Сконвертировано в a.docx", res)
        d = docx.Document(str(self.ws / "a.docx"))
        styles = [(p.style.name, p.text) for p in d.paragraphs]
        self.assertIn(("Heading 1", "Отчёт"), styles)
        self.assertIn(("Heading 2", "Список"), styles)
        self.assertIn(("List Bullet", "пункт один"), styles)
        bold_runs = [r.text for p in d.paragraphs for r in p.runs if r.bold]
        self.assertIn("мир", bold_runs)
        self.assertIn("два", bold_runs)
        self.assertEqual([c.text for c in d.tables[0].rows[1].cells], ["Эвакуатор", "5000"])
        self.assertEqual(len(d.tables), 1)

    @unittest.skipUnless(HAS_DOCX, "python-docx не установлен")
    def test_word_back_to_markdown_round_trip(self):
        self.put("a.md", MD)
        docconv.t_convert_doc("a.md", "a.docx")
        docconv.t_convert_doc("a.docx", "back.md")
        back = self.read("back.md")
        for part in ("# Отчёт", "## Список", "- пункт один", "**два**", "| Имя | Цена |", "| Эвакуатор | 5000 |", "Конец."):
            self.assertIn(part, back)

    def test_html_to_markdown_ignores_scripts_and_keeps_lists_and_tables(self):
        self.put("p.html", "<html><head><style>x{}</style></head><body><h1>Заголовок</h1><p>Текст <b>жирный</b> &amp; всё."
                 "</p><p>Видно<script>bad()</script>и это</p><ul><li>раз</li><li>два</li></ul>"
                 "<table><tr><th>К</th><th>В</th></tr><tr><td>1</td><td>2</td></tr></table></body></html>")
        self.assertIn("Сконвертировано", docconv.t_convert_doc("p.html", "p.md"))
        md = self.read("p.md")
        self.assertIn("# Заголовок", md)
        self.assertIn("Текст **жирный** & всё.", md)
        self.assertIn("- раз", md)
        self.assertIn("- два", md)
        self.assertIn("| К | В |", md)
        self.assertIn("| 1 | 2 |", md)
        self.assertNotIn("bad()", md, "код внутри скрипта не должен попасть в абзац")
        self.assertIn("Видно", md)
        self.assertNotIn("x{}", md)

    def test_markdown_to_html_escapes_text(self):
        self.put("e.md", "# Тест\n\n<script>alert(1)</script> и **жирный**\n\n| a | b |\n|---|---|\n| <i>x</i> | 2 |\n")
        docconv.t_convert_doc("e.md", "e.html")
        html = self.read("e.html")
        self.assertIn("<h1>Тест</h1>", html)
        self.assertIn("<b>жирный</b>", html)
        self.assertIn("<table>", html)
        self.assertNotIn("<script>alert", html, "текст из документа должен экранироваться")
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&lt;i&gt;x&lt;/i&gt;", html)

    @unittest.skipUnless(HAS_DOCX, "python-docx не установлен")
    def test_html_to_word_and_word_to_html(self):
        import docx
        self.put("p.html", "<h2>Раздел</h2><p>Абзац <b>важно</b></p><table><tr><td>x</td><td>y</td></tr></table>")
        docconv.t_convert_doc("p.html", "p.docx")
        d = docx.Document(str(self.ws / "p.docx"))
        self.assertIn(("Heading 2", "Раздел"), [(p.style.name, p.text) for p in d.paragraphs])
        self.assertTrue(any(r.bold and r.text == "важно" for p in d.paragraphs for r in p.runs))
        docconv.t_convert_doc("p.docx", "p2.html")
        self.assertIn("<h2>Раздел</h2>", self.read("p2.html"))
        self.assertIn("<b>важно</b>", self.read("p2.html"))

    def test_unsupported_and_invalid_arguments(self):
        self.put("a.md", MD)
        (self.ws / "x.pdf").write_bytes(b"%PDF")
        self.assertIn("Не умею читать .pdf", docconv.t_convert_doc("x.pdf", "y.md"))
        self.assertIn("Не умею записать в .pdf", docconv.t_convert_doc("a.md", "y.pdf"))
        self.assertIn("нечего", docconv.t_convert_doc("a.md", "b.md"))
        self.assertIn("не найден", docconv.t_convert_doc("ghost.md", "b.html"))
        self.assertTrue(docconv.t_convert_doc("../evil.md", "b.html").startswith("Ошибка"))
        self.put("empty.md", "   \n")
        self.assertIn("не нашлось текста", docconv.t_convert_doc("empty.md", "e.html"))
        self.assertFalse((self.ws / "y.pdf").exists())

    def test_declined_writes_nothing_and_undo_removes_the_file(self):
        self.put("a.md", MD)
        with mock.patch.object(fileops, "confirm", return_value=False):
            self.assertIn("отклонил", docconv.t_convert_doc("a.md", "no.html"))
        self.assertFalse((self.ws / "no.html").exists())
        state.AUTO = True
        docconv.t_convert_doc("a.md", "yes.html")
        self.assertTrue((self.ws / "yes.html").exists())
        self.assertIsNone(fileops.do_undo(list(state.UNDO)[-1]))
        self.assertFalse((self.ws / "yes.html").exists())

    def test_without_python_docx_markdown_still_converts_and_word_gets_a_hint(self):
        self.put("a.md", MD)
        with mock.patch.object(docconv, "_docx_module", return_value=None):
            self.assertIn("python-docx", docconv.t_convert_doc("a.md", "a.docx"))
            self.assertIn("Сконвертировано", docconv.t_convert_doc("a.md", "a.html"))
            (self.ws / "word.docx").write_bytes(b"PK-not-really-a-docx")
            self.assertIn("python-docx", docconv.t_convert_doc("word.docx", "word.md"))
            self.assertIn("python-docx", docconv.t_extract_text("word.docx"))

    def test_registered_as_tools(self):
        names = {t["function"]["name"] for t in registry.TOOLS}
        self.assertIn("convert_doc", names)
        self.assertIn("extract_text", names)
        self.assertIn("convert_doc", registry.IMPL)
        self.assertIn("extract_text", registry.IMPL)


class Extract(UnitCase):
    def setUp(self):
        super().setUp()
        state.AUTO = True
        self.addCleanup(rag.close_all)

    @unittest.skipUnless(HAS_DOCX, "python-docx не установлен")
    def test_word_text_with_headings_and_tables(self):
        (self.ws / "a.md").write_text(MD, encoding="utf-8")
        docconv.t_convert_doc("a.md", "a.docx")
        text = docconv.t_extract_text("a.docx")
        self.assertIn("Отчёт", text)
        self.assertIn("Эвакуатор | 5000", text)

    @unittest.skipUnless(HAS_PYPDF, "pypdf не установлен")
    def test_pdf_text_with_page_numbers(self):
        make_pdf(self.ws / "doc.pdf", ["First page words", "Second page words"])
        text = docconv.t_extract_text("doc.pdf")
        self.assertIn("[стр. 1]", text)
        self.assertIn("[стр. 2]", text)
        self.assertIn("First page words", text)
        self.assertLess(text.index("First page"), text.index("Second page"))

    @unittest.skipUnless(HAS_PYPDF, "pypdf не установлен")
    def test_scanned_pdf_is_reported_honestly(self):
        make_pdf(self.ws / "scan.pdf", [""])
        self.assertIn("скан", docconv.t_extract_text("scan.pdf"))

    def test_plain_text_and_limits(self):
        (self.ws / "n.txt").write_text("а" * 500, encoding="utf-8")
        out = docconv.t_extract_text("n.txt", max_chars=100)
        self.assertLess(len(out), 200)
        self.assertIn("обрезано", out)
        self.assertIn("не найден", docconv.t_extract_text("none.pdf"))

    def test_bad_pdf_gives_an_error_not_a_crash(self):
        (self.ws / "broken.pdf").write_bytes(b"not a pdf at all")
        out = docconv.t_extract_text("broken.pdf")
        self.assertTrue(out.startswith("Не удалось") or out.startswith("Не могу") or "скан" in out, out)

    @unittest.skipUnless(HAS_DOCX and HAS_PYPDF, "нужны python-docx и pypdf")
    def test_rag_finds_text_inside_pdf_and_word(self):
        (self.ws / "a.md").write_text("# Договор\n\nУникальнаяфраза: зелёный кит", encoding="utf-8")
        docconv.t_convert_doc("a.md", "contract.docx")
        (self.ws / "a.md").unlink()                             # та же фраза не должна жить и в исходнике
        make_pdf(self.ws / "report.pdf", ["quarterly zebra migration figures"])
        rag.index_now()
        self.assertEqual(rag.search("зелёный кит")[0]["path"], "contract.docx")
        self.assertEqual(rag.search("zebra migration")[0]["path"], "report.pdf")


if __name__ == "__main__":
    unittest.main()
