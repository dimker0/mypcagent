# -*- coding: utf-8 -*-
"""Конвертация документов (Markdown, HTML, Word) и извлечение текста (PDF, Word) для агента и для RAG.

Внутри всё приводится к одной модели — список блоков:
  ("h", уровень, текст)  заголовок
  ("p", текст)           абзац
  ("li", текст)          пункт списка
  ("table", [[ячейки]])  таблица; первая строка — заголовок
Жирный текст хранится как **текст**. Запись в Word требует python-docx (необязательная библиотека).
"""
import html as htmlmod
import io
import logging
import re
from html.parser import HTMLParser

from . import docs, state, util

log = logging.getLogger(__name__)
SRC_EXT = {".md", ".markdown", ".txt", ".html", ".htm", ".docx"}
DST_EXT = {".md", ".html", ".docx"}
MAX_SOURCE = 2_000_000
NO_DOCX = "Для Word нужна библиотека python-docx: выполни через run_command `pip install python-docx` и повтори."


def _docx_module():
    try:
        import docx  # noqa: F401
        return docx
    except ImportError:
        return None


# ---------- чтение ----------
def parse_markdown(text):
    blocks, para, table = [], [], []

    def flush_para():
        if para:
            blocks.append(("p", " ".join(para)))
            para.clear()

    def flush_table():
        if table:
            blocks.append(("table", list(table)))
            table.clear()

    for raw in text.replace("\r", "").split("\n"):
        line = raw.rstrip()
        st = line.strip()
        if st.startswith("|") and st.endswith("|") and len(st) > 1:
            flush_para()
            cells = [c.strip() for c in st.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                table.append(cells)
            continue
        flush_table()
        m = re.match(r"^(#{1,6})\s+(.*)$", st)
        if m:
            flush_para()
            blocks.append(("h", len(m.group(1)), m.group(2).strip()))
        elif re.match(r"^[-*+]\s+", st):
            flush_para()
            blocks.append(("li", re.sub(r"^[-*+]\s+", "", st)))
        elif re.match(r"^\d+[.)]\s+", st):
            flush_para()
            blocks.append(("li", re.sub(r"^\d+[.)]\s+", "", st)))
        elif not st:
            flush_para()
        else:
            para.append(st)
    flush_para()
    flush_table()
    return blocks


class _HtmlBlocks(HTMLParser):
    HEAD = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.buf, self.kind, self.level = [], [], None, 0
        self.bold = 0
        self.rows, self.row, self.in_table = [], None, 0
        self.skip = 0

    def _end_block(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        if text and self.kind and not self.in_table:
            if self.kind == "h":
                self.blocks.append(("h", self.level, text))
            elif self.kind == "li":
                self.blocks.append(("li", text))
            else:
                self.blocks.append(("p", text))
        self.buf, self.kind = [], None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
            return
        if tag in self.HEAD:
            self._end_block()
            self.kind, self.level = "h", self.HEAD[tag]
        elif tag in ("p", "div", "section", "article", "header", "footer", "blockquote", "pre"):
            self._end_block()
            self.kind = self.kind or "p"
        elif tag == "li":
            self._end_block()
            self.kind = "li"
        elif tag == "table":
            self._end_block()
            self.in_table += 1
            self.rows = []
        elif tag == "tr" and self.in_table:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.buf_cell = []
        elif tag in ("b", "strong"):
            self.bold += 1
            self.buf.append("**")
        elif tag == "br":
            self.buf.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
            return
        if tag in self.HEAD or tag in ("p", "div", "section", "article", "header", "footer", "blockquote", "pre", "li"):
            self._end_block()
        elif tag in ("td", "th") and self.row is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(getattr(self, "buf_cell", []))).strip())
            self.buf_cell = []
        elif tag == "tr" and self.in_table and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.in_table:
            self.in_table -= 1
            if self.rows:
                self.blocks.append(("table", self.rows))
            self.rows = []
        elif tag in ("b", "strong") and self.bold:
            self.bold -= 1
            self.buf.append("**")

    def handle_data(self, data):
        if self.skip:
            return
        if self.row is not None:
            self.buf_cell = getattr(self, "buf_cell", []) + [data]
        else:
            self.buf.append(data)


def parse_html(text):
    p = _HtmlBlocks()
    p.feed(text)
    p.close()
    p._end_block()
    blocks = []
    for b in p.blocks:
        if b[0] in ("h", "p", "li"):
            t = b[-1]
            # слипшиеся жирные метки: **а****б** -> **аб**
            t = re.sub(r"\*\*\s*\*\*", "", t).strip()
            blocks.append(b[:-1] + (t,) if b[0] == "h" else (b[0], t))
        else:
            blocks.append(b)
    return [b for b in blocks if not (b[0] in ("h", "p", "li") and not b[-1])]


def read_docx_blocks(path):
    docx = _docx_module()
    if docx is None:
        raise RuntimeError(NO_DOCX)
    from docx.oxml.ns import qn
    d = docx.Document(str(path))
    blocks = []
    for el in d.element.body:
        if el.tag == qn("w:p"):
            para = docx.text.paragraph.Paragraph(el, d)
            text = _runs_to_md(para)
            if not text.strip():
                continue
            style = (para.style.name if para.style is not None else "") or ""
            m = re.search(r"(?:heading|заголовок)\s*(\d)", style, re.I)
            if m:
                blocks.append(("h", int(m.group(1)), text.strip()))
            elif "list" in style.lower() or "список" in style.lower():
                blocks.append(("li", text.strip()))
            else:
                blocks.append(("p", text.strip()))
        elif el.tag == qn("w:tbl"):
            table = docx.table.Table(el, d)
            rows = [[c.text.strip() for c in r.cells] for r in table.rows]
            if rows:
                blocks.append(("table", rows))
    return blocks


def _runs_to_md(para):
    out = []
    for r in para.runs:
        t = r.text
        if not t:
            continue
        out.append("**" + t + "**" if r.bold and t.strip() else t)
    return re.sub(r"\*\*\*\*", "", "".join(out))


def read_source(path):
    ext = path.suffix.lower()
    if path.stat().st_size > MAX_SOURCE and ext != ".docx":
        raise ValueError(f"файл больше {MAX_SOURCE // 1_000_000} МБ")
    if ext == ".docx":
        return read_docx_blocks(path)
    text = util.read_text(path)[0]
    if ext in (".html", ".htm"):
        return parse_html(text)
    return parse_markdown(text)


# ---------- запись ----------
def _bold_runs(text):
    parts = re.split(r"(\*\*[^*]+\*\*)", text)
    return [(p[2:-2], True) if p.startswith("**") and p.endswith("**") and len(p) > 4 else (p, False) for p in parts if p]


def to_markdown(blocks):
    out = []
    for b in blocks:
        if b[0] == "h":
            out.append("#" * b[1] + " " + b[2])
        elif b[0] == "p":
            out.append(b[1])
        elif b[0] == "li":
            out.append("- " + b[1])
        elif b[0] == "table":
            rows = b[1]
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            out.append("| " + " | ".join(c.replace("|", "\\|") for c in rows[0]) + " |")
            out.append("|" + "---|" * width)
            for r in rows[1:]:
                out.append("| " + " | ".join(c.replace("|", "\\|") for c in r) + " |")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def to_html(blocks, title="Документ"):
    e = htmlmod.escape

    def inline(t):
        return "".join(f"<b>{e(x)}</b>" if bold else e(x) for x, bold in _bold_runs(t))

    body, in_list = [], False
    for b in blocks:
        if b[0] != "li" and in_list:
            body.append("</ul>")
            in_list = False
        if b[0] == "h":
            body.append(f"<h{b[1]}>{inline(b[2])}</h{b[1]}>")
        elif b[0] == "p":
            body.append(f"<p>{inline(b[1])}</p>")
        elif b[0] == "li":
            if not in_list:
                body.append("<ul>")
                in_list = True
            body.append(f"<li>{inline(b[1])}</li>")
        elif b[0] == "table":
            rows = b[1]
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            t = ["<table>", "<tr>" + "".join(f"<th>{inline(c)}</th>" for c in rows[0]) + "</tr>"]
            t += ["<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:]]
            body.append("".join(t) + "</table>")
    if in_list:
        body.append("</ul>")
    return ("<!doctype html>\n<html lang=\"ru\"><head><meta charset=\"utf-8\"><title>" + e(title) +
            "</title><style>body{font:16px/1.5 system-ui,sans-serif;max-width:820px;margin:2em auto;padding:0 1em}"
            "table{border-collapse:collapse}td,th{border:1px solid #999;padding:4px 8px}</style></head><body>\n" +
            "\n".join(body) + "\n</body></html>\n")


def to_docx_bytes(blocks):
    docx = _docx_module()
    if docx is None:
        raise RuntimeError(NO_DOCX)
    d = docx.Document()
    for b in blocks:
        if b[0] == "h":
            d.add_heading(_clean(b[2]), level=min(max(b[1], 1), 9))
        elif b[0] in ("p", "li"):
            style = "List Bullet" if b[0] == "li" else None
            para = d.add_paragraph(style=style)
            for text, bold in _bold_runs(b[1]):
                run = para.add_run(text)
                run.bold = bold
        elif b[0] == "table":
            rows = b[1]
            width = max(len(r) for r in rows)
            t = d.add_table(rows=len(rows), cols=width)
            try:
                t.style = "Table Grid"
            except Exception:
                log.info("пропущена ошибка, работа продолжается", exc_info=True)
            for i, r in enumerate(rows):
                for j, c in enumerate(r):
                    cell = t.cell(i, j)
                    run = cell.paragraphs[0].add_run(_clean(c))
                    run.bold = i == 0
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _clean(text):
    return "".join(t for t, _ in _bold_runs(text))


# ---------- инструменты ----------
def t_convert_doc(src, dst):
    try:
        s = util.safe(src)
        d = util.safe(dst)
    except ValueError as e:
        return "Ошибка: " + str(e)
    if not s.is_file():
        return "Файл не найден: " + src
    if s.suffix.lower() not in SRC_EXT:
        return "Не умею читать " + s.suffix + ". Читаю: " + ", ".join(sorted(SRC_EXT))
    if d.suffix.lower() not in DST_EXT:
        return "Не умею записать в " + d.suffix + ". Пишу: " + ", ".join(sorted(DST_EXT))
    if d.suffix.lower() == s.suffix.lower() or (s.suffix.lower() in (".md", ".txt") and d.suffix.lower() == ".md"):
        return "Источник и результат одного типа — конвертировать нечего."
    try:
        blocks = read_source(s)
    except RuntimeError as e:
        return str(e)
    except Exception as e:
        return f"Не удалось прочитать {src}: {e}"
    if not blocks:
        return f"В {src} не нашлось текста для конвертации."
    try:
        if d.suffix.lower() == ".md":
            data = to_markdown(blocks).encode("utf-8")
        elif d.suffix.lower() == ".html":
            data = to_html(blocks, s.stem).encode("utf-8")
        else:
            data = to_docx_bytes(blocks)
    except RuntimeError as e:
        return str(e)
    res = docs._write_doc(dst, data, d.suffix.lower(), f"Конвертация {src} → {dst} ({len(blocks)} блоков)")
    if res.startswith("Создан: "):
        from . import rag
        out = util.safe(dst).with_suffix(d.suffix.lower())
        rag.touch(out)
        return f"Сконвертировано в {out.relative_to(state.WS).as_posix()} ({len(blocks)} блоков)"
    return res


def pdf_pages(path):
    """Текст PDF по страницам. Возвращает (список_текстов, причина_ошибки_или_None)."""
    try:
        import pypdf
        reader = pypdf.PdfReader(str(path))
    except ImportError:
        try:
            import PyPDF2 as pypdf
            reader = pypdf.PdfReader(str(path))
        except ImportError:
            return [], "нужна библиотека pypdf: выполни `pip install pypdf` и повтори"
    pages = []
    for pg in reader.pages:
        try:
            pages.append((pg.extract_text() or "").strip())
        except Exception:
            log.info("пропущена ошибка, работа продолжается", exc_info=True)
            pages.append("")
    return pages, None


def extract_text(path, max_chars=60000):
    """Текст файла для поиска и чтения: PDF с номерами страниц, Word, plain-текст. Пустая строка — текста нет."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        pages, err = pdf_pages(path)
        if err:
            raise RuntimeError(err)
        if not any(pages):
            return ""
        out = "\n\n".join(f"[стр. {i}]\n{t}" for i, t in enumerate(pages, 1) if t)
    elif ext == ".docx":
        out = "\n".join(_clean(b[-1]) if b[0] != "table" else "\n".join(" | ".join(r) for r in b[1])
                        for b in read_docx_blocks(path))
    else:
        out = util.read_text(path)[0]
    return out[:max_chars] + ("\n…[обрезано]" if len(out) > max_chars else "")


def t_extract_text(path, max_chars=20000):
    try:
        f = util.safe(path)
    except ValueError as e:
        return "Ошибка: " + str(e)
    if not f.is_file():
        return "Файл не найден: " + path
    try:
        text = extract_text(f, int(max_chars))
    except RuntimeError as e:
        return "Не могу извлечь текст: " + str(e)
    except Exception as e:
        return f"Не удалось извлечь текст из {path}: {e}"
    if not text.strip():
        if f.suffix.lower() == ".pdf":
            return "В PDF нет текстового слоя: похоже на скан. Текст можно получить только через распознавание (OCR), которого здесь нет."
        return "Текста в файле не найдено."
    return text
