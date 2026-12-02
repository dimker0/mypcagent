# -*- coding: utf-8 -*-
"""Сравнение «до/после» по строкам: описание для интерфейса и применение выбранных пользователем изменений."""
import difflib

MAX_LINES = 4000      # файлы больше этого сравниваются без построчного просмотра (обычное подтверждение)
CONTEXT = 3           # сколько неизменённых строк показывать вокруг изменения


def _lines(text):
    return text.splitlines(keepends=True)


def _plain(line):
    return line.rstrip("\r\n")


def _opcodes(old, new):
    a, b = _lines(old), _lines(new)
    if len(a) > MAX_LINES or len(b) > MAX_LINES:
        return None
    return a, b, difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()


def build_view(old, new):
    """Описание изменений для страницы: блоки «eq» (контекст) и «ch» (изменение с удаляемыми и добавляемыми строками).
    Возвращает None, если файл слишком большой."""
    parsed = _opcodes(old, new)
    if parsed is None:
        return None
    a, b, ops = parsed
    blocks, cid, added, removed = [], 0, 0, 0
    for idx, (tag, i1, i2, j1, j2) in enumerate(ops):
        if tag == "equal":
            n = i2 - i1
            head = [] if idx == 0 else [(i1 + k + 1, _plain(a[i1 + k])) for k in range(min(CONTEXT, n))]
            room = n - len(head)
            tail = [] if idx == len(ops) - 1 else [(i2 - k, _plain(a[i2 - k - 1])) for k in range(min(CONTEXT, room))][::-1]
            blocks.append({"t": "eq", "head": head, "tail": tail, "hidden": n - len(head) - len(tail)})
        else:
            blocks.append({"t": "ch", "id": cid, "a_no": i1 + 1, "b_no": j1 + 1,
                           "rm": [_plain(x) for x in a[i1:i2]], "ad": [_plain(x) for x in b[j1:j2]]})
            cid += 1
            removed += i2 - i1
            added += j2 - j1
    return {"blocks": blocks, "add": added, "del": removed}


def _flags(decisions, key, cid, n):
    if not decisions:
        return [True] * n
    got = (decisions.get(key) or {}).get(str(cid))
    if not isinstance(got, list):
        return [True] * n
    return [bool(x) for x in got[:n]] + [True] * max(0, n - len(got))


def apply(old, new, decisions=None):
    """Результат с учётом решений. decisions = {"rm": {id: [bool, ...]}, "ad": {id: [bool, ...]}}:
    rm[i] = True — удаление строки принято; ad[i] = True — добавление строки принято. None — принять всё."""
    parsed = _opcodes(old, new)
    if parsed is None:
        return new
    a, b, ops = parsed
    out, cid = [], 0
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            out.extend(a[i1:i2])
            continue
        rm, ad = _flags(decisions, "rm", cid, i2 - i1), _flags(decisions, "ad", cid, j2 - j1)
        out.extend(line for line, acc in zip(a[i1:i2], rm) if not acc)          # отклонённое удаление: строка остаётся
        out.extend(line for line, acc in zip(b[j1:j2], ad) if acc)              # принятое добавление
        cid += 1
    eol = "\r\n" if ("\r\n" in old or "\r\n" in new) else "\n"
    for i in range(len(out) - 1):                                               # строка без перевода в середине файла
        if not out[i].endswith(("\n", "\r")):
            out[i] += eol
    return "".join(out)


def tally(view, decisions):
    """(принято, всего) изменённых строк и краткий пересказ отклонённого — для ответа модели."""
    accepted = total = 0
    rejected = []
    for blk in view["blocks"]:
        if blk["t"] != "ch":
            continue
        rm, ad = _flags(decisions, "rm", blk["id"], len(blk["rm"])), _flags(decisions, "ad", blk["id"], len(blk["ad"]))
        for text, ok in zip(blk["rm"], rm):
            total += 1
            accepted += ok
            if not ok:
                rejected.append(f"оставить строку {blk['a_no']}: {text.strip()[:80]}")
        for text, ok in zip(blk["ad"], ad):
            total += 1
            accepted += ok
            if not ok:
                rejected.append(f"не добавлять: {text.strip()[:80]}")
    return accepted, total, rejected


def view_text(view, limit=1500):
    """Короткое текстовое представление (для Telegram): строки с «+» и «-»."""
    out = []
    for blk in view["blocks"]:
        if blk["t"] == "eq":
            if blk["head"]:
                out += ["  " + t for _, t in blk["head"]]
            if blk["hidden"]:
                out.append(f"  ··· {blk['hidden']} строк без изменений ···")
            out += ["  " + t for _, t in blk["tail"]]
        else:
            out += ["- " + t for t in blk["rm"]] + ["+ " + t for t in blk["ad"]]
    text = "\n".join(out)
    return text if len(text) <= limit else text[:limit] + "\n…"
