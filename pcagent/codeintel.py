# -*- coding: utf-8 -*-
"""Понимание кода по структуре, а не по тексту.

Python разбирается настоящим AST (модуль ast + symtable): точные границы функций и классов, ссылки без ложных
срабатываний на строки и комментарии, диагностика (синтаксис, неопределённые имена, неверное число аргументов).
JavaScript/TypeScript разбирает собственный сканер, который понимает строки, комментарии, шаблоны и регулярные
выражения и считает скобки; это не полноценный парсер грамматики, но границы функций, классов и методов находит надёжно.
Подключить tree-sitter для других языков можно через словарь SYMBOL_PARSERS (см. внизу).
"""
import ast
import builtins
import difflib
import json
import os
import pathlib
import re
import shutil
import subprocess
import symtable
import textwrap
import warnings
from html.parser import HTMLParser

from . import fileops, rag, state, util

PY_EXT = {".py"}
JS_EXT = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"}
CHECK_EXT = PY_EXT | JS_EXT | {".json", ".html", ".htm", ".css"}
MAX_FILE = 1_000_000
JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "with", "function", "return", "typeof", "new", "super", "constructor_"}
_INDEX = {}          # рабочая папка -> {относительный путь: {"mtime", "size", "syms", "error"}}


# ---------- Python ----------
def _py_signature(node):
    if isinstance(node, ast.ClassDef):
        bases = ", ".join(ast.unparse(b) for b in node.bases)
        return f"class {node.name}" + (f"({bases})" if bases else "")
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return ("async " if isinstance(node, ast.AsyncFunctionDef) else "") + f"def {node.name}({ast.unparse(node.args)}){ret}"


def py_symbols(src):
    """Список символов Python. SyntaxError пробрасывается — вызывающий решает, что с ним делать."""
    tree = ast.parse(src)
    syms = []

    def walk(body, parent, in_class):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                start = min([n.lineno] + [d.lineno for d in n.decorator_list])
                kind = "class" if isinstance(n, ast.ClassDef) else ("method" if in_class else "function")
                doc = (ast.get_docstring(n) or "").strip().splitlines()
                syms.append({"name": n.name, "kind": kind, "line": start, "def_line": n.lineno, "end": n.end_lineno,
                             "parent": parent, "sig": _py_signature(n), "doc": doc[0][:120] if doc else ""})
                walk(n.body, (parent + "." if parent else "") + n.name, isinstance(n, ast.ClassDef))
            elif isinstance(n, (ast.Assign, ast.AnnAssign)) and (in_class or not parent):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        syms.append({"name": t.id, "kind": "constant" if t.id.isupper() else "variable", "line": n.lineno,
                                     "def_line": n.lineno, "end": n.end_lineno, "parent": parent, "sig": "", "doc": ""})
            elif isinstance(n, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for part in ("body", "orelse", "finalbody"):
                    walk(getattr(n, part, []) or [], parent, in_class)
                for h in getattr(n, "handlers", []):
                    walk(h.body, parent, in_class)

    walk(tree.body, "", False)
    return syms


# ---------- JavaScript / TypeScript: сканер ----------
_REGEX_PREV = {"(", ",", "=", ":", "[", "!", "&", "|", "?", "{", "}", ";", "=>", "+", "-", "*", "%", "<", ">", "~", "^"}
_REGEX_AFTER_KW = {"return", "typeof", "case", "do", "else", "in", "of", "delete", "void", "throw", "new", "yield", "await"}


def _skip_template(src, i):
    """i указывает на ` — возвращает индекс после закрывающего `."""
    n, i = len(src), i + 1
    while i < n:
        c = src[i]
        if c == "\\":
            i += 2
        elif c == "`":
            return i + 1
        elif c == "$" and src[i:i + 2] == "${":
            depth, i = 1, i + 2
            while i < n and depth:
                d = src[i]
                if d in "'\"":
                    q, i = d, i + 1
                    while i < n and src[i] != q:
                        i += 2 if src[i] == "\\" else 1
                    i += 1
                elif d == "`":
                    i = _skip_template(src, i)
                elif d == "{":
                    depth, i = depth + 1, i + 1
                elif d == "}":
                    depth, i = depth - 1, i + 1
                else:
                    i += 1
        else:
            i += 1
    return n


def js_tokens(src):
    """Токены (вид, текст, начало, конец, строка). Виды: id, num, str, tpl, re, p (знак). Комментарии пропускаются.
    Незавершённая строка или комментарий дают токен вида 'err'."""
    toks, i, n, line = [], 0, len(src), 1

    def prev_allows_regex():
        if not toks:
            return True
        k, v = toks[-1][0], toks[-1][1]
        return (k == "p" and v in _REGEX_PREV) or (k == "id" and v in _REGEX_AFTER_KW)

    while i < n:
        c = src[i]
        if c == "\n":
            line, i = line + 1, i + 1
        elif c in " \t\r\ufeff":
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                toks.append(("err", "незакрытый комментарий /*", i, n, line))
                i = n
            else:
                line += src.count("\n", i, j)
                i = j + 2
        elif c in "'\"":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            if j >= n or src[j] == "\n":
                toks.append(("err", "незакрытая строка", i, min(j, n), line))
                i = min(j, n)
            else:
                toks.append(("str", src[i:j + 1], i, j + 1, line))
                i = j + 1
        elif c == "`":
            j = _skip_template(src, i)
            if j >= n and not src.endswith("`"):
                toks.append(("err", "незакрытый шаблон `", i, n, line))
            else:
                toks.append(("tpl", src[i:j], i, j, line))
            line += src.count("\n", i, j)
            i = j
        elif c == "/" and prev_allows_regex():
            j, cls = i + 1, False
            while j < n and src[j] != "\n" and (src[j] != "/" or cls):
                if src[j] == "\\":
                    j += 1
                elif src[j] == "[":
                    cls = True
                elif src[j] == "]":
                    cls = False
                j += 1
            if j < n and src[j] == "/":
                j += 1
                while j < n and (src[j].isalpha()):
                    j += 1
                toks.append(("re", src[i:j], i, j, line))
                i = j
            else:
                toks.append(("p", "/", i, i + 1, line))
                i += 1
        elif c.isalpha() or c in "_$#" or ord(c) > 127:
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] in "_$" or ord(src[j]) > 127):
                j += 1
            toks.append(("id", src[i:j], i, j, line))
            i = j
        elif c.isdigit():
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] in "._"):
                j += 1
            toks.append(("num", src[i:j], i, j, line))
            i = j
        elif src.startswith("=>", i):
            toks.append(("p", "=>", i, i + 2, line))
            i += 2
        else:
            toks.append(("p", c, i, i + 1, line))
            i += 1
    return toks


def _match_table(toks):
    """Парные скобки: индекс открывающей -> индекс закрывающей (и наоборот), плюс список ошибок баланса."""
    pairs, errors, stack = {}, [], []
    close_of = {")": "(", "]": "[", "}": "{"}
    for idx, t in enumerate(toks):
        if t[0] == "err":
            errors.append((t[4], t[1]))
        elif t[0] == "p" and t[1] in "([{":
            stack.append(idx)
        elif t[0] == "p" and t[1] in ")]}":
            if stack and toks[stack[-1]][1] == close_of[t[1]]:
                o = stack.pop()
                pairs[o], pairs[idx] = idx, o
            else:
                errors.append((t[4], f"лишняя или несогласованная скобка «{t[1]}»"))
    for o in stack:
        errors.append((toks[o][4], f"не закрыта скобка «{toks[o][1]}»"))
    return pairs, sorted(errors)


def js_balance_errors(src):
    return _match_table(js_tokens(src))[1]


def js_symbols(src):
    toks = js_tokens(src)
    pairs, _ = _match_table(toks)
    n = len(toks)
    syms = []
    depth, depth_at = 0, []
    for t in toks:
        if t[0] == "p" and t[1] == "}":
            depth -= 1
        depth_at.append(depth)
        if t[0] == "p" and t[1] == "{":
            depth += 1

    def text(a, b):
        return re.sub(r"\s+", " ", src[toks[a][2]:toks[b][2]]).strip()[:160]

    def body_after(i):
        """Первая { после индекса i на уровне скобок i (пропуская параметры и аннотации типов)."""
        j, lvl = i, 0
        while j < n:
            t = toks[j]
            if t[0] == "p" and t[1] in "([":
                j = pairs.get(j, j) + 1
                continue
            if t[0] == "p" and t[1] == "{":
                return j
            if t[0] == "p" and t[1] in ";" and lvl == 0:
                return None
            j += 1
        return None

    def add(name, kind, start_i, end_line, sig, parent="", mods=""):
        syms.append({"name": name, "kind": kind, "line": toks[start_i][4], "def_line": toks[start_i][4], "end": end_line,
                     "parent": parent, "sig": (mods + sig).strip(), "doc": ""})

    class_stack = []        # (индекс закрывающей }, глубина тела, имя)
    i = 0
    while i < n:
        t = toks[i]
        while class_stack and i > class_stack[-1][0]:
            class_stack.pop()
        if t[0] != "id":
            i += 1
            continue
        v = t[1]
        in_class_body = bool(class_stack) and depth_at[i] == class_stack[-1][1]
        prev = toks[i - 1][1] if i else ""
        if in_class_body and v not in JS_KEYWORDS and prev != "." and i + 1 < n:
            # метод класса: [static|async|get|set|*] имя ( ... ) [: тип] {
            j = i + 1
            if toks[j][1] == "(" and toks[j][0] == "p" and j in pairs:
                b = body_after(pairs[j] + 1)
                if b is not None and b in pairs:
                    k = i
                    mods = []
                    while k > 0 and toks[k - 1][0] == "id" and toks[k - 1][1] in ("static", "async", "get", "set", "public", "private", "protected", "readonly"):
                        mods.insert(0, toks[k - 1][1])
                        k -= 1
                    add(v, "method", k, toks[pairs[b]][4], text(i, b), class_stack[-1][2], " ".join(mods) + " " if mods else "")
                    i = b + 1                      # тело метода пропускаем: вложенные функции нам не нужны как символы класса
                    continue
        if v == "function":
            k = i + 1
            if k < n and toks[k][1] == "*":
                k += 1
            if k < n and toks[k][0] == "id":
                b = body_after(k + 1)
                if b is not None and b in pairs:
                    start = i - 1 if i and toks[i - 1][1] == "async" else i
                    add(toks[k][1], "function", start, toks[pairs[b]][4], text(start, b))
        elif v == "class" and i + 1 < n and toks[i + 1][0] == "id" and toks[i + 1][1] not in ("extends", "implements"):
            b = body_after(i + 2)
            if b is not None and b in pairs:
                start = i - 1 if i and toks[i - 1][1] == "export" else i
                add(toks[i + 1][1], "class", start, toks[pairs[b]][4], text(i, b))
                class_stack.append((pairs[b], depth_at[b] + 1, toks[i + 1][1]))
        elif v in ("interface", "enum") and i + 1 < n and toks[i + 1][0] == "id":
            b = body_after(i + 2)
            if b is not None and b in pairs:
                add(toks[i + 1][1], v, i, toks[pairs[b]][4], text(i, b))
        elif v == "type" and i + 2 < n and toks[i + 1][0] == "id" and toks[i + 2][1] in ("=", "<"):
            end = i
            while end + 1 < n and toks[end + 1][1] != ";" and toks[end + 1][4] == toks[i][4]:
                end += 1
            add(toks[i + 1][1], "type", i, toks[end][4], text(i, end) if end > i else v)
        elif v in ("const", "let", "var") and i + 2 < n and toks[i + 1][0] == "id" and toks[i + 2][1] in ("=", ":"):
            name = toks[i + 1][1]
            k = i + 2
            while k < n and toks[k][1] != "=" and toks[k][1] not in (";",):      # аннотация типа: const x: T = ...
                k += 1
            kind, end_line = None, toks[i][4]
            if k < n and toks[k][1] == "=":
                k += 1
                if k < n and toks[k][1] == "async":
                    k += 1
                if k < n and toks[k][1] == "function":
                    b = body_after(k)
                    if b is not None and b in pairs:
                        kind, end_line = "function", toks[pairs[b]][4]
                elif k < n and toks[k][1] == "class":
                    b = body_after(k)
                    if b is not None and b in pairs:
                        kind, end_line = "class", toks[pairs[b]][4]
                elif k < n and ((toks[k][0] == "id" and k + 1 < n and toks[k + 1][1] == "=>") or (toks[k][1] == "(" and k in pairs and pairs[k] + 1 < n and toks[pairs[k] + 1][1] in ("=>", ":"))):
                    arrow = k
                    while arrow < n and toks[arrow][1] != "=>":
                        arrow += 1
                    if arrow + 1 < n and toks[arrow + 1][1] == "{" and arrow + 1 in pairs:
                        kind, end_line = "function", toks[pairs[arrow + 1]][4]
                    else:                                                            # выражение-стрелка: до ; или до новой строки на том же уровне
                        e = arrow + 1
                        while e < n and toks[e][1] != ";":
                            if toks[e][1] in "([{" and toks[e][0] == "p" and e in pairs:
                                e = pairs[e]
                            elif e > arrow + 1 and toks[e][4] > toks[e - 1][4] and toks[e][1] in ("const", "let", "var", "function", "class", "export", "return"):
                                break
                            e += 1
                        kind, end_line = "function", toks[min(e, n - 1) - (1 if e < n and toks[e][1] != ";" else 0)][4] if e > arrow else toks[arrow][4]
            if kind is None and depth_at[i] == 0 and not class_stack:
                kind = "constant" if (v == "const" and name.isupper()) else "variable"
            if kind:
                start = i - 1 if i and toks[i - 1][1] == "export" else i
                add(name, kind, start, end_line, f"{v} {name}" + (" (функция)" if kind == "function" else ""))
        i += 1
    return syms


SYMBOL_PARSERS = {".py": py_symbols, ".js": js_symbols, ".mjs": js_symbols, ".cjs": js_symbols, ".jsx": js_symbols,
                  ".ts": js_symbols, ".tsx": js_symbols}


# ---------- индекс символов ----------
def iter_code_files(limit=3000):
    n = 0
    for root, dirs, files in os.walk(state.WS):
        dirs[:] = sorted(d for d in dirs if d not in util.SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            p = pathlib.Path(root) / name
            if p.suffix.lower() in SYMBOL_PARSERS:
                try:
                    if p.stat().st_size <= MAX_FILE:
                        yield p
                        n += 1
                except OSError:
                    continue
                if n >= limit:
                    return


def file_symbols(path):
    """Символы файла (с кэшем по времени изменения). Возвращает (список, ошибка_разбора или None)."""
    p = pathlib.Path(path)
    rel = p.relative_to(state.WS).as_posix()
    cache = _INDEX.setdefault(str(state.WS), {})
    try:
        st = p.stat()
    except OSError:
        cache.pop(rel, None)
        return [], "файл недоступен"
    hit = cache.get(rel)
    if hit and hit["mtime"] == st.st_mtime and hit["size"] == st.st_size:
        return hit["syms"], hit["error"]
    text = util.read_text(p)[0]
    syms, err = [], None
    try:
        syms = SYMBOL_PARSERS[p.suffix.lower()](text)
    except SyntaxError as e:
        err = f"строка {e.lineno}: {e.msg}"
    except Exception as e:                                           # сканер не должен ронять агента на странном файле
        err = f"не удалось разобрать: {e}"
    for s in syms:
        s["path"] = rel
    cache[rel] = {"mtime": st.st_mtime, "size": st.st_size, "syms": syms, "error": err}
    return syms, err


def all_symbols():
    out = []
    for p in iter_code_files():
        out.extend(file_symbols(p)[0])
    return out


def repo_map(limit_files=80, limit_chars=12000):
    """Компактная карта репозитория: imports + классы/функции по файлам."""
    lines = []
    for p in iter_code_files(limit_files):
        rel = p.relative_to(state.WS).as_posix()
        text, _ = util.read_text(p)
        imports = []
        symbols = []
        if p.suffix.lower() == ".py":
            try:
                tree = ast.parse(text)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imports.extend(a.name for a in node.names)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        imports.append(node.module)
                top = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]
                symbols = [("class " + n.name) if isinstance(n, ast.ClassDef)
                           else ("async def " + n.name if isinstance(n, ast.AsyncFunctionDef) else "def " + n.name)
                           for n in top]
            except SyntaxError:
                symbols = ["<syntax error>"]
        else:
            syms, _ = file_symbols(p)
            symbols = [s["sig"] or s["name"] for s in syms if s["kind"] in ("class", "function", "method")]
        unique_imports = list(dict.fromkeys(imports))[:12]
        line = rel
        if unique_imports:
            line += " imports=[" + ", ".join(unique_imports) + "]"
        if symbols:
            line += " symbols=[" + ", ".join(symbols[:25]) + "]"
        lines.append(line)
        if sum(len(x) for x in lines) > limit_chars:
            break
    result = "\n".join(lines)
    if len(result) > limit_chars:
        result = result[:limit_chars] + "\n…[repo-map обрезана]"
    return result


def _qualified(s):
    return (s["parent"] + "." if s["parent"] else "") + s["name"]


def _snippet(rel, start, end, max_lines=14):
    lines = util.read_text(state.WS / rel)[0].splitlines()
    chunk = lines[start - 1:min(end, start - 1 + max_lines)]
    more = "\n    ..." if end - start + 1 > max_lines else ""
    return "\n".join(f"    {start + i:>4}| {l}" for i, l in enumerate(chunk)) + more


# ---------- инструменты: список и поиск символов ----------
def t_list_symbols(path=""):
    base = util.safe(path or ".")
    files = [base] if base.is_file() else [p for p in iter_code_files() if p.resolve().is_relative_to(base)]
    if base.is_file() and base.suffix.lower() not in SYMBOL_PARSERS:
        return f"Структуру этого типа файлов ({base.suffix}) я не разбираю: поддерживаются Python (.py) и JavaScript/TypeScript."
    out = []
    for p in files:
        syms, err = file_symbols(p)
        rel = p.relative_to(state.WS).as_posix()
        out.append(f"{rel}" + (f"  ⚠ не разобран ({err})" if err else ""))
        for s in syms:
            if s["kind"] in ("variable",) and len(files) > 1:
                continue
            indent = "  " * (1 + (s["parent"].count(".") + 1 if s["parent"] else 0))
            out.append(f"{indent}{s['sig'] or s['name']}  L{s['line']}-{s['end']}" + (f"  — {s['doc']}" if s["doc"] else ""))
        if len(out) > 400:
            out.append("…(список обрезан)")
            break
    return "\n".join(out) or "Файлов с кодом не найдено."


def t_find_symbol(name, kind=""):
    want = name.strip()
    cands = []
    for s in all_symbols():
        q = _qualified(s)
        if kind and s["kind"] != kind:
            continue
        if want in (s["name"], q):
            rank = 0
        elif want.lower() in (s["name"].lower(), q.lower()):
            rank = 1
        elif s["name"].lower().startswith(want.lower()):
            rank = 2
        elif want.lower() in q.lower():
            rank = 3
        else:
            continue
        cands.append((rank, s))
    if not cands:
        return f"Символ «{name}» не найден в проекте (ищу функции, классы, методы и константы в .py/.js/.ts)."
    cands.sort(key=lambda x: (x[0], x[1]["path"], x[1]["line"]))
    out = []
    for k, (_, s) in enumerate(cands[:8]):
        label = f"{_qualified(s)}  {s['sig']}" if s["parent"] else (s["sig"] or _qualified(s))
        out.append(f"{s['path']}:{s['line']}-{s['end']}  {s['kind']}  {label}" + (f"  — {s['doc']}" if s["doc"] else ""))
        if k < 3 and s["kind"] in ("function", "method", "class"):
            out.append(_snippet(s["path"], s["line"], s["end"]))
    if len(cands) > 8:
        out.append(f"…и ещё {len(cands) - 8}")
    return "\n".join(out)


# ---------- ссылки ----------
def _py_refs(src, name):
    """Позиции (строка, столбец_в_символах, вид) вхождений имени как идентификатора."""
    tree = ast.parse(src)
    lines = src.splitlines()
    out = []

    def col(line_no, byte_col):
        return len(lines[line_no - 1].encode("utf-8")[:byte_col].decode("utf-8", "ignore"))

    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id == name:
            out.append((n.lineno, col(n.lineno, n.col_offset), "def" if isinstance(n.ctx, ast.Store) else "use"))
        elif isinstance(n, ast.Attribute) and n.attr == name:
            out.append((n.end_lineno, col(n.end_lineno, n.end_col_offset) - len(name), "use"))
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == name:
            m = re.search(r"\b(?:def|class)\s+(" + re.escape(name) + r")\b", lines[n.lineno - 1])
            if m:
                out.append((n.lineno, m.start(1), "def"))
        elif isinstance(n, ast.arg) and n.arg == name:
            out.append((n.lineno, col(n.lineno, n.col_offset), "def"))
        elif isinstance(n, ast.keyword) and n.arg == name:
            out.append((n.value.lineno if n.lineno is None else n.lineno, col(n.lineno, n.col_offset), "use"))
        elif isinstance(n, ast.alias) and (n.name == name or n.asname == name) and hasattr(n, "lineno"):
            m = re.search(r"\b" + re.escape(name) + r"\b", lines[n.lineno - 1][col(n.lineno, n.col_offset):])
            if m:
                out.append((n.lineno, col(n.lineno, n.col_offset) + m.start(), "use"))
        elif isinstance(n, (ast.Global, ast.Nonlocal)) and name in n.names:
            m = re.search(r"\b" + re.escape(name) + r"\b", lines[n.lineno - 1])
            if m:
                out.append((n.lineno, m.start(), "use"))
        elif isinstance(n, ast.ExceptHandler) and n.name == name:
            m = re.search(r"\bas\s+(" + re.escape(name) + r")\b", lines[n.lineno - 1])
            if m:
                out.append((n.lineno, m.start(1), "def"))
    return sorted(set(out))


def _js_refs(src, name):
    toks = js_tokens(src)
    out = []
    line_starts = [0]
    for m in re.finditer("\n", src):
        line_starts.append(m.end())
    for i, t in enumerate(toks):
        if t[0] == "id" and t[1] == name:
            prev = toks[i - 1][1] if i else ""
            out.append((t[4], t[2] - line_starts[t[4] - 1], "def" if prev in ("function", "class", "const", "let", "var") else "use"))
    return out


def find_refs(name, rels=None):
    hits = []
    for p in iter_code_files():
        rel = p.relative_to(state.WS).as_posix()
        if rels is not None and rel not in rels:
            continue
        text = util.read_text(p)[0]
        if not re.search(r"\b" + re.escape(name) + r"\b", text):
            continue
        try:
            refs = _py_refs(text, name) if p.suffix.lower() == ".py" else _js_refs(text, name)
        except SyntaxError:
            continue
        hits += [(rel, ln, c, k) for ln, c, k in refs]
    return hits


def t_find_references(name):
    if not re.fullmatch(r"[\w$]+", name or ""):
        return "Укажи имя (идентификатор) без пробелов и точек."
    hits = find_refs(name)
    if not hits:
        return f"Ссылок на «{name}» не найдено (строки и комментарии не считаются)."
    cache, out = {}, []
    for rel, ln, c, kind in hits[:60]:
        lines = cache.setdefault(rel, util.read_text(state.WS / rel)[0].splitlines())
        out.append(f"{rel}:{ln}:{c + 1}: {'[определение] ' if kind == 'def' else ''}{lines[ln - 1].strip()[:140]}")
    if len(hits) > 60:
        out.append(f"…и ещё {len(hits) - 60}")
    return f"«{name}»: {len(hits)} вхождений (по имени; разные области видимости не различаются)\n" + "\n".join(out)


# ---------- диагностика ----------
def _diag(rel, line, col, sev, msg):
    return {"path": rel, "line": line or 1, "col": col or 1, "sev": sev, "msg": msg}


def _arity_errors(tree, rel):
    """Неверное число аргументов при вызове функций, определённых в этом же файле (без *args/**kwargs в вызове)."""
    funcs, dup = {}, set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if n.name in funcs:
                dup.add(n.name)
            funcs[n.name] = n
    methods = {id(f) for c in ast.walk(tree) if isinstance(c, ast.ClassDef) for f in c.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
    out = []
    for call in ast.walk(tree):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)):
            continue
        f = funcs.get(call.func.id)
        if f is None or f.name in dup or id(f) in methods or f.decorator_list:
            continue
        if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
            continue
        a = f.args
        pos = [x.arg for x in a.posonlyargs + a.args]
        required = pos[:len(pos) - len(a.defaults)]
        kwonly = [x.arg for x, d in zip(a.kwonlyargs, a.kw_defaults) if d is None]
        names = pos + [x.arg for x in a.kwonlyargs]
        given_kw = [k.arg for k in call.keywords]
        if len(call.args) > len(pos) and not a.vararg:
            out.append(_diag(rel, call.lineno, call.col_offset + 1, "error", f"{f.name}() принимает не больше {len(pos)} позиционных аргументов, передано {len(call.args)}"))
            continue
        bad = [k for k in given_kw if k not in names and not a.kwarg]
        if bad:
            out.append(_diag(rel, call.lineno, call.col_offset + 1, "error", f"{f.name}() не принимает аргумент «{bad[0]}»"))
            continue
        filled = set(pos[:len(call.args)]) | set(given_kw)
        missing = [r for r in required + kwonly if r not in filled]
        if missing:
            out.append(_diag(rel, call.lineno, call.col_offset + 1, "error", f"{f.name}(): не передан обязательный аргумент «{missing[0]}»"))
    return out


def _undefined_names(src, tree, rel):
    if any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(tree)):
        return []                                         # import * — определённость имён проверить нельзя
    try:
        top = symtable.symtable(src, rel, "exec")
    except (SyntaxError, ValueError, TypeError):
        return []                                         # синтаксические и нестандартные конструкции не роняют диагностику
    module_names = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    module_names |= {n for node in ast.walk(tree) if isinstance(node, ast.Global) for n in node.names}
    ok = module_names | set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__package__", "__spec__", "__path__",
                                               "__builtins__", "__loader__", "__debug__", "__class__", "__annotations__"}
    bad = {}

    def walk(table):
        for s in table.get_symbols():
            nm = s.get_name()
            if table.get_type() == "module":
                if s.is_referenced() and not (s.is_assigned() or s.is_imported() or s.is_namespace()) and nm not in ok:
                    bad.setdefault(nm, None)
            elif s.is_referenced() and s.is_global() and not s.is_assigned() and nm not in ok:
                bad.setdefault(nm, table.get_lineno())
        for c in table.get_children():
            walk(c)

    walk(top)
    out = []
    for nm, lineno in bad.items():
        for n in ast.walk(tree):
            if isinstance(n, ast.Name) and n.id == nm and isinstance(n.ctx, ast.Load) and (lineno is None or n.lineno >= lineno):
                out.append(_diag(rel, n.lineno, n.col_offset + 1, "error", f"имя «{nm}» не определено"))
                break
    return out


def py_diagnostics(src, rel):
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            tree = ast.parse(src)
            compile(src, rel, "exec")
    except SyntaxError as e:
        return [_diag(rel, e.lineno, e.offset, "error", f"ошибка синтаксиса: {e.msg}")]
    out = [_diag(rel, w.lineno, 1, "warning", str(w.message)) for w in caught if issubclass(w.category, (SyntaxWarning, DeprecationWarning))]
    out += _undefined_names(src, tree, rel)
    out += _arity_errors(tree, rel)
    # повторное определение функции в одной области видимости
    for scope in [tree] + [n for n in ast.walk(tree) if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]:
        seen = {}
        for n in scope.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.decorator_list:
                if n.name in seen:
                    out.append(_diag(rel, n.lineno, n.col_offset + 1, "warning", f"функция «{n.name}» определена повторно (первая — строка {seen[n.name]})"))
                seen[n.name] = n.lineno
    # неиспользуемые импорты верхнего уровня
    if not rel.endswith("__init__.py"):
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
        exported = set()
        for n in tree.body:
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in n.targets) and isinstance(n.value, (ast.List, ast.Tuple)):
                exported = {e.value for e in n.value.elts if isinstance(e, ast.Constant)}
        for n in tree.body:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    bound = (a.asname or a.name).split(".")[0]
                    if a.name != "*" and bound not in used and bound not in exported and not (isinstance(n, ast.ImportFrom) and n.module == "__future__"):
                        out.append(_diag(rel, n.lineno, n.col_offset + 1, "warning", f"импорт «{bound}» не используется"))
    return out


def js_diagnostics(src, rel, path=None):
    out = [_diag(rel, ln, 1, "error", msg) for ln, msg in js_balance_errors(src)[:3]]
    if not out and path is not None and path.suffix.lower() in (".js", ".mjs", ".cjs") and shutil.which("node"):
        r = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            m = re.search(r":(\d+)\n", r.stderr) or re.search(r":(\d+)", r.stderr)
            msg = next((l for l in r.stderr.splitlines() if "Error" in l), "ошибка синтаксиса")
            out.append(_diag(rel, int(m.group(1)) if m else 1, 1, "error", "ошибка синтаксиса: " + msg.strip()[:200]))
    return out


class _TagChecker(HTMLParser):
    TRACK = {"div", "span", "section", "article", "header", "footer", "main", "nav", "aside", "ul", "ol", "table", "form",
             "button", "a", "h1", "h2", "h3", "h4", "h5", "h6", "script", "style", "body", "html", "head", "canvas", "select", "label"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.errors, self.scripts = [], [], []
        self._in_script = None

    def handle_starttag(self, tag, attrs):
        if tag in self.TRACK:
            self.stack.append((tag, self.getpos()[0]))
        if tag == "script" and not dict(attrs).get("src"):
            self._in_script = [self.getpos()[0], []]

    def handle_endtag(self, tag):
        if tag == "script" and self._in_script:
            self.scripts.append((self._in_script[0], "".join(self._in_script[1])))
            self._in_script = None
        if tag not in self.TRACK:
            return
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
        elif any(t == tag for t, _ in self.stack):
            while self.stack and self.stack[-1][0] != tag:
                t, ln = self.stack.pop()
                self.errors.append((ln, f"тег <{t}> не закрыт"))
            self.stack.pop()
        else:
            self.errors.append((self.getpos()[0], f"лишний закрывающий тег </{tag}>"))

    def handle_data(self, data):
        if self._in_script:
            self._in_script[1].append(data)


def html_diagnostics(src, rel):
    p = _TagChecker()
    try:
        p.feed(src)
        p.close()
    except Exception as e:
        return [_diag(rel, 1, 1, "error", f"не удалось разобрать HTML: {e}")]
    out = [_diag(rel, ln, 1, "error", msg) for ln, msg in p.errors]
    out += [_diag(rel, ln, 1, "error", f"тег <{t}> не закрыт") for t, ln in p.stack]
    for line, code in p.scripts:
        for ln, msg in js_balance_errors(code)[:2]:
            out.append(_diag(rel, line + ln - 1, 1, "error", "в <script>: " + msg))
    return out


def css_diagnostics(src, rel):
    depth, errors = 0, []
    cleaned = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), src, flags=re.S)
    if "/*" in cleaned:
        errors.append(_diag(rel, cleaned[:cleaned.index("/*")].count("\n") + 1, 1, "error", "незакрытый комментарий /*"))
    for ln, line in enumerate(cleaned.splitlines(), 1):
        for ch in re.sub(r"(\"[^\"]*\"|'[^']*')", "", line):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    errors.append(_diag(rel, ln, 1, "error", "лишняя }"))
                    depth = 0
    if depth > 0:
        errors.append(_diag(rel, len(cleaned.splitlines()), 1, "error", "не закрыта {"))
    return errors


def diagnostics_for(path):
    p = pathlib.Path(path)
    rel = p.relative_to(state.WS).as_posix()
    ext = p.suffix.lower()
    if ext not in CHECK_EXT or not p.is_file() or p.stat().st_size > MAX_FILE:
        return []
    src = util.read_text(p)[0]
    if ext == ".py":
        return py_diagnostics(src, rel)
    if ext in JS_EXT:
        return js_diagnostics(src, rel, p)
    if ext == ".json":
        try:
            json.loads(src)
            return []
        except json.JSONDecodeError as e:
            return [_diag(rel, e.lineno, e.colno, "error", f"ошибка JSON: {e.msg}")]
    if ext in (".html", ".htm"):
        return html_diagnostics(src, rel)
    return css_diagnostics(src, rel)


def _fmt(d):
    return f"{d['path']}:{d['line']}:{d['col']}: {'ошибка' if d['sev'] == 'error' else 'предупреждение'}: {d['msg']}"


def t_diagnostics(path=""):
    base = util.safe(path or ".")
    files = [base] if base.is_file() else [p for p in sorted(base.rglob("*")) if p.is_file() and p.suffix.lower() in CHECK_EXT
                                           and not any(part in util.SKIP_DIRS or part.startswith(".") for part in p.relative_to(base).parts)][:300]
    diags = []
    for p in files:
        try:
            diags += diagnostics_for(p)
        except Exception as e:
            diags.append(_diag(p.relative_to(state.WS).as_posix(), 1, 1, "warning", f"проверка не удалась: {e}"))
    if not diags:
        return f"Проблем не найдено (проверено файлов: {len(files)})."
    diags.sort(key=lambda d: (d["sev"] != "error", d["path"], d["line"]))
    errors = sum(1 for d in diags if d["sev"] == "error")
    return f"Найдено: ошибок {errors}, предупреждений {len(diags) - errors} (файлов: {len(files)})\n" + "\n".join(_fmt(d) for d in diags[:60])


def quick_check(path):
    """Короткая проверка файла после записи — только ошибки. Пустая строка, если всё в порядке или это не код."""
    try:
        errs = [d for d in diagnostics_for(path) if d["sev"] == "error"]
    except Exception:
        return ""
    if not errs:
        return ""
    return "\n⚠ Проверка кода нашла ошибки (исправь их):\n" + "\n".join(_fmt(d) for d in errs[:5])


# ---------- правка по символу ----------
def _find_in_file(p, symbol):
    syms, err = file_symbols(p)
    if err:
        return None, f"файл не разобран ({err}) — сначала исправь синтаксис"
    matches = [s for s in syms if symbol in (s["name"], _qualified(s)) and s["kind"] in ("function", "method", "class", "interface", "enum", "type")]
    exact = [s for s in matches if _qualified(s) == symbol]
    matches = exact or matches
    if not matches:
        return None, f"символ «{symbol}» не найден в файле (используй list_symbols, имя метода — Класс.метод)"
    if len(matches) > 1:
        return None, "под имя подходит несколько символов: " + ", ".join(f"{_qualified(s)} (строка {s['line']})" for s in matches) + " — укажи Класс.метод"
    return matches[0], None


def _balanced_or_valid(text, p):
    if p.suffix.lower() == ".py":
        try:
            ast.parse(text)
            return None
        except SyntaxError as e:
            return f"строка {e.lineno}: {e.msg}"
    errs = js_balance_errors(text)
    return f"строка {errs[0][0]}: {errs[0][1]}" if errs else None


def _replace_exact_or_fuzzy(text, old, new):
    if text.count(old) == 1:
        return text.replace(old, new), "exact"
    if text.count(old) > 1:
        return None, f"фрагмент найден {text.count(old)} раз"
    normalized = old.replace("\r\n", "\n").replace("\r", "\n").strip()
    normalized_text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized_text.splitlines(keepends=True)
    old_lines = normalized.splitlines()
    width = max(len(old_lines), 1)
    best = (0.0, None)
    for start in range(max(0, len(lines) - width + 1)):
        candidate = "".join(lines[start:start + width]).strip()
        ratio = difflib.SequenceMatcher(None, normalized, candidate).ratio()
        if ratio > best[0]:
            best = (ratio, (start, start + width))
    ratio, span = best
    if span is None or ratio < 0.72:
        return None, "точного и похожего фрагмента нет"
    start, end = span
    replacement = new.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(lines[:start]) + replacement + "".join(lines[end:]), "fuzzy"


def t_replace_across_files(replacements):
    """Заменяет точные или похожие фрагменты в нескольких файлах с backup/undo."""
    if not isinstance(replacements, list) or not replacements:
        return "Нужен непустой список replacements."
    done, refused = [], []
    for item in replacements:
        if not isinstance(item, dict):
            refused.append("неверная запись")
            continue
        rel = str(item.get("path") or "").strip()
        old = item.get("old")
        new = item.get("new")
        if not rel or not isinstance(old, str) or not isinstance(new, str):
            refused.append(rel or "не указан путь")
            continue
        p = util.safe(rel)
        if not p.is_file():
            refused.append(rel + ": файл не найден")
            continue
        text, enc = util.read_text(p)
        changed_text, mode = _replace_exact_or_fuzzy(text, old, new)
        if changed_text is None:
            refused.append(rel + ": " + mode)
            continue
        err = _balanced_or_valid(changed_text, p)
        if err:
            refused.append(rel + ": некорректный код после замены (" + err + ")")
            continue
        changed, note = fileops.review_change(rel, text, changed_text, f"Точная правка в {rel}")
        if changed is None:
            refused.append(rel + ": отклонено пользователем")
            continue
        bak = fileops.backup(p)
        p.write_text(changed, encoding=enc)
        fileops.set_undo({"kind": "file", "path": str(p), "bak": str(bak) if bak else None})
        rag.touch(p)
        done.append(rel + " (" + mode + ")")
    result = "Правки применены: " + ", ".join(done) if done else "Правки не применены"
    if refused:
        result += "\nНе применено: " + "; ".join(refused)
    if done:
        result += "\n" + "".join(quick_check(state.WS / rel.split(" ")[0]) for rel in done)
    return result


def t_edit_symbol(path, symbol, new_code):
    p = util.safe(path)
    if not p.is_file() or p.suffix.lower() not in SYMBOL_PARSERS:
        return "Нужен существующий файл .py/.js/.ts: " + path
    sym, err = _find_in_file(p, symbol)
    if err:
        return "Ошибка: " + err
    text, enc = util.read_text(p)
    lines = text.splitlines(keepends=True)
    start = max(0, sym["line"] - 1)
    end = min(len(lines), sym["end"])
    first = lines[start]
    indent = first[:len(first) - len(first.lstrip())]
    body = textwrap.dedent(new_code.strip("\r\n")).rstrip()
    newline = "\r\n" if "\r\n" in text else "\n"
    body_lines = body.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    new_lines = [(indent + l if l.strip() else l) + newline for l in body_lines]
    old_block = "".join(lines[start:end])
    new_block = "".join(new_lines)
    # Для декорированных функций/методов AST держит начало на декораторе.
    # Если индекс уже устарел или строка начала смещена, fuzzy-fallback ищет сигнатуру символа.
    if old_block.strip():
        new_text = "".join(lines[:start]) + new_block + "".join(lines[end:])
    else:
        sig = re.escape(sym["sig"].split(":")[0].strip())
        candidates = [i for i, line in enumerate(lines) if re.search(sig, line)]
        if not candidates:
            return f"Ошибка: границы символа «{symbol}» устарели или не найдены."
        start = candidates[0]
        end = min(len(lines), start + 1)
        while end < len(lines) and len(lines[end]) - len(lines[end].lstrip()) > len(indent):
            end += 1
        new_text = "".join(lines[:start]) + new_block + "".join(lines[end:])
    before_err = _balanced_or_valid(text, p)
    after_err = _balanced_or_valid(new_text, p)
    if after_err and not before_err:
        return f"Правка не применена: после неё код стал бы некорректным ({after_err}). Файл не изменён; проверь отступы и скобки в новом коде."
    changed, note = fileops.review_change(path, text, new_text, f"Заменить {sym['kind']} {_qualified(sym)} в {path}")
    if changed is None:
        return "Пользователь отклонил."
    bak = fileops.backup(p)
    p.write_text(changed, encoding=enc)
    fileops.set_undo({"kind": "file", "path": str(p), "bak": str(bak) if bak else None})
    rag.touch(p)
    return f"Заменён {sym['kind']} {_qualified(sym)} ({path}, строки {sym['line']}-{sym['end']})" + note + quick_check(p)


def _apply_edits(text, edits, name_len):
    lines = text.splitlines(keepends=True)
    for ln, col, new in sorted(set(edits), reverse=True):
        line = lines[ln - 1]
        lines[ln - 1] = line[:col] + new + line[col + name_len:]
    return "".join(lines)


def t_rename_symbol(old, new, path="", force=False):
    if not (re.fullmatch(r"[^\W\d][\w$]*", old or "") and re.fullmatch(r"[^\W\d][\w$]*", new or "")):
        return "Ошибка: имена должны быть обычными идентификаторами."
    if old == new:
        return "Имена совпадают."
    scope = None
    if path:
        base = util.safe(path)
        scope = {base.relative_to(state.WS).as_posix()} if base.is_file() else {p.relative_to(state.WS).as_posix() for p in iter_code_files() if p.resolve().is_relative_to(base)}
    hits = find_refs(old, scope)
    if not hits:
        return f"«{old}» не найдено."
    by_file = {}
    for rel, ln, col, _ in hits:
        by_file.setdefault(rel, []).append((ln, col, new))
    if not force:
        clash = [rel for rel in by_file if re.search(r"\b" + re.escape(new) + r"\b", util.read_text(state.WS / rel)[0])]
        if clash:
            return (f"Имя «{new}» уже встречается в: {', '.join(clash[:5])}. Переименование может смешать разные сущности; "
                    "выбери другое имя или повтори с force=true, если уверен.")
    done, notes = [], []
    for rel, edits in by_file.items():
        p = state.WS / rel
        text, enc = util.read_text(p)
        new_text = _apply_edits(text, edits, len(old))
        if _balanced_or_valid(new_text, p) and not _balanced_or_valid(text, p):
            return f"Переименование отменено: в {rel} получился бы некорректный код."
        changed, note = fileops.review_change(rel, text, new_text, f"Переименовать {old} → {new} в {rel} ({len(edits)} мест)")
        if changed is None:
            notes.append(f"{rel}: отклонено пользователем")
            continue
        bak = fileops.backup(p)
        p.write_text(changed, encoding=enc)
        fileops.set_undo({"kind": "file", "path": str(p), "bak": str(bak) if bak else None})
        rag.touch(p)
        done.append(f"{rel} ({len(edits)})")
        notes.append(note.strip()) if note else None
    problems = "".join(quick_check(state.WS / rel.split(" (")[0]) for rel in done)
    return f"Переименовано {old} → {new}: " + (", ".join(done) or "ничего") + ("\n" + "\n".join(n for n in notes if n) if notes else "") + problems
