# -*- coding: utf-8 -*-
"""Файловые инструменты агента: чтение, запись, правка, перемещение, удаление, откат."""
import os
import pathlib
import re
import shutil
import threading
import time
from datetime import datetime
import difflib

from . import codeintel, diffing, docs, events, rag, state, util


def backup(path):
    if path.exists() and path.is_file():
        d = state.WS / ".agent_backup"
        d.mkdir(exist_ok=True)
        dst = d / f"{path.name}.{datetime.now():%Y%m%d-%H%M%S-%f}.bak"
        shutil.copy2(path, dst)
        return dst
    return None


def set_undo(rec):
    for k in ("path", "dst", "src", "orig"):
        if k in rec:
            state.CHANGED.add(rec[k])
    task_id = state.TASK.get("id")
    if task_id:
        rec["task_id"] = task_id
    rid = util.uid()
    state.UNDO[rid] = rec
    state.LAST_UNDO[0] = rid


def ensure_dirs(path):
    """Создаёт недостающие папки рабочей области и регистрирует их для отката."""
    directory = pathlib.Path(path).resolve()
    workspace = pathlib.Path(state.WS).resolve()
    if directory != workspace and not directory.is_relative_to(workspace):
        raise ValueError("Папка вне рабочей папки.")
    missing = []
    current = directory
    while current != workspace and not current.exists():
        missing.append(current)
        current = current.parent
    for created in reversed(missing):
        created.mkdir()
        if state.TASK.get("id"):
            set_undo({"kind": "dir", "created_dir": str(created)})


def trash_move(f):
    trash = state.WS / ".agent_trash"
    trash.mkdir(exist_ok=True)
    dst = trash / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{f.name}"
    shutil.move(str(f), str(dst))
    return dst


def confirm(title, detail="", force=False, detail_limit=1500):
    confirm_mode = state.CFG.get("confirm_mode", "danger")
    trusted_folder = bool(state.CFG.get("trusted_folder"))
    if (state.AUTO or confirm_mode == "auto" or (confirm_mode == "danger" and trusted_folder)) and not force:
        return True
    cid = util.uid()
    ev = threading.Event()
    state.PENDING[cid] = {"ev": ev, "ans": "no"}
    events.add_item({"role": "confirm", "id": cid, "title": title,
                     "detail": detail[:max(0, int(detail_limit))], "state": "pending"})
    started = time.time()
    while not ev.wait(0.4):
        if state.CANCEL.is_set():
            state.PENDING.pop(cid, None)
            events.patch_item(cid, {"state": "no"})
            raise state.Cancelled()
        if state.SCHED["active"] and time.time() - started > 600:  # без присмотра: через 10 минут отказ
            state.PENDING[cid]["ans"] = "no"
            break
    ans = state.PENDING.pop(cid)["ans"]
    if ans == "always" and not force:
        state.AUTO = True
        events.emit({"type": "auto", "value": True})
    ok = ans in ("yes", "always")
    events.patch_item(cid, {"state": "yes" if ok else "no"})
    return ok


def review_change(rel, old, new, title):
    """Показывает пользователю, ЧТО именно изменится (по строкам), и применяет только принятое.
    Возвращает (текст_для_записи или None, примечание_для_модели)."""
    if old == new:
        return new, ""
    view = diffing.build_view(old, new)
    if view is None:                                   # слишком большой файл: обычное подтверждение
        return (new, "") if confirm(title, new[:800]) else (None, "")
    did = util.uid()
    item = {"role": "diff", "id": did, "path": rel, "title": title, "view": view, "new_file": old == "", "state": "pending"}
    confirm_mode = state.CFG.get("confirm_mode", "danger")
    trusted_folder = bool(state.CFG.get("trusted_folder"))
    if state.AUTO or confirm_mode == "auto" or (confirm_mode == "danger" and trusted_folder):
        item["state"] = "applied"
        events.add_item(item)
        return new, ""
    state.PENDING[did] = {"ev": threading.Event(), "ans": {"mode": "none"}}
    events.add_item(item)
    started = time.time()
    while not state.PENDING[did]["ev"].wait(0.4):
        if state.CANCEL.is_set():
            state.PENDING.pop(did, None)
            events.patch_item(did, {"state": "no"})
            raise state.Cancelled()
        if state.SCHED["active"] and time.time() - started > 600:
            state.PENDING[did]["ans"] = {"mode": "none"}
            break
    ans = state.PENDING.pop(did)["ans"]
    if isinstance(ans, str):                           # ответ старого вида (кнопки «Разрешить/Всегда/Нет»)
        ans = {"mode": {"yes": "all", "always": "always", "no": "none"}.get(ans, "none")}
    mode = ans.get("mode", "none")
    if mode == "always":
        state.AUTO = True
        events.emit({"type": "auto", "value": True})
        mode = "all"
    if mode == "none":
        events.patch_item(did, {"state": "no"})
        return None, ""
    if mode == "all":
        events.patch_item(did, {"state": "yes"})
        return new, ""
    decisions = {"rm": ans.get("rm") or {}, "ad": ans.get("ad") or {}}
    accepted, total, rejected = diffing.tally(view, decisions)
    result = diffing.apply(old, new, decisions)
    events.patch_item(did, {"state": "partial" if accepted < total else "yes", "decisions": decisions})
    if accepted == 0:
        events.patch_item(did, {"state": "no"})
        return None, ""
    note = ""
    if accepted < total:
        note = (f"\nПользователь принял {accepted} из {total} изменённых строк и отклонил остальные: "
                + "; ".join(rejected[:8]) + (" …" if len(rejected) > 8 else "") + ". Не пытайся внести отклонённое снова без просьбы.")
    return result, note


def t_list_dir(path="."):
    d = util.safe(path)
    if not d.is_dir():
        return "Это не папка: " + path
    out = []
    for e in sorted(d.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))[:300]:
        if e.name in util.SKIP_DIRS:
            continue
        out.append(f"[папка] {e.name}" if e.is_dir() else f"{e.name}  ({e.stat().st_size} байт)")
    return "\n".join(out) or "(пусто)"


def t_read_file(path, start_line=None, end_line=None):
    f = util.safe(path)
    if not f.is_file():
        return "Файл не найден: " + path
    if f.suffix.lower() in docs.DOC_EXT:
        return docs.t_read_document(path)
    text, _ = util.read_text(f)
    if start_line or end_line:
        lines = text.splitlines()
        s, e = (start_line or 1) - 1, end_line or len(lines)
        text = "\n".join(f"{i + 1}: {l}" for i, l in enumerate(lines[s:e], start=s))
    if len(text) > 30000:
        text = text[:30000] + "\n...[обрезано, используй start_line/end_line]"
    return text


def t_write_file(path, content):
    f = util.safe(path)
    old = util.read_text(f)[0] if f.is_file() else ""
    text, note = review_change(path, old, content, f"Записать файл {path} ({len(content)} символов)")
    if text is None:
        return "Пользователь отклонил."
    bak = backup(f)
    ensure_dirs(f.parent)
    f.write_text(text, encoding="utf-8")
    set_undo({"kind": "file", "path": str(f), "bak": str(bak) if bak else None})
    rag.touch(f)
    return f"Записано: {path}" + note + codeintel.quick_check(f)


def t_edit_file(path, old, new):
    f = util.safe(path)
    if not f.is_file():
        return "Файл не найден: " + path
    text, enc = util.read_text(f)
    n = text.count(old)
    if n == 1:
        changed_text = text.replace(old, new)
    elif n == 0:
        old_norm = old.replace("\r\n", "\n").replace("\r", "\n").strip()
        lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines(keepends=True)
        old_lines = old_norm.splitlines()
        found = None
        best_ratio = 0.0
        width = max(len(old_lines), 1)
        for start in range(max(0, len(lines) - width + 1)):
            candidate_lines = lines[start:start + width]
            candidate = "".join(candidate_lines).strip()
            ratio = difflib.SequenceMatcher(None, old_norm, candidate).ratio()
            if ratio > best_ratio:
                best_ratio, found = ratio, (start, start + width)
        if found is None or best_ratio < 0.72:
            return "Ошибка: фрагмент не найден и похожего блока нет. Уточни old."
        start, end = found
        changed_text = "".join(lines[:start]) + new.replace("\r\n", "\n").replace("\r", "\n") + "".join(lines[end:])
    else:
        return f"Ошибка: фрагмент найден {n} раз(а), нужно ровно 1. Уточни old."
    changed, note = review_change(path, text, changed_text, f"Изменить {path}")
    if changed is None:
        return "Пользователь отклонил."
    bak = backup(f)
    f.write_text(changed, encoding=enc)
    set_undo({"kind": "file", "path": str(f), "bak": str(bak) if bak else None})
    rag.touch(f)
    return "Изменено: " + path + note + codeintel.quick_check(f)


def t_make_dir(path):
    ensure_dirs(util.safe(path))
    return "Папка создана: " + path


def t_move_file(src, dst):
    s, d = util.safe(src), util.safe(dst)
    if not confirm(f"Переместить {src} → {dst}"):
        return "Пользователь отклонил."
    ensure_dirs(d.parent)
    shutil.move(str(s), str(d))
    set_undo({"kind": "move", "src": str(s), "dst": str(d)})
    return f"Перемещено: {src} → {dst}"


def t_delete_file(path):
    f = util.safe(path)
    if not f.exists():
        return "Не найдено: " + path
    if not confirm(f"Удалить {path} (уйдёт в .agent_trash)", force=True):
        return "Пользователь отклонил."
    tp = trash_move(f)
    set_undo({"kind": "trash", "orig": str(f), "trash": str(tp)})
    return "Удалено в корзину агента: " + path


def t_search(pattern, path="."):
    rx = re.compile(pattern, re.I)
    out = []
    for root, dirs, files in os.walk(util.safe(path)):
        dirs[:] = [d for d in dirs if d not in util.SKIP_DIRS]
        for name in files:
            p = pathlib.Path(root) / name
            try:
                if p.stat().st_size > 1_000_000:
                    continue
                text, _ = util.read_text(p)
                if "\0" in text:
                    continue
            except Exception:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    out.append(f"{p.relative_to(state.WS)}:{i}: {line.strip()[:200]}")
                    if len(out) >= 100:
                        return "\n".join(out) + "\n...[первые 100 совпадений]"
    return "\n".join(out) or "Ничего не найдено."


def do_undo(rid):
    rec = state.UNDO.get(rid)
    if not rec:
        return "Нечего отменять."
    for key in ("path", "src", "dst", "orig", "created_dir"):
        if key in rec:
            pp = pathlib.Path(rec[key]).resolve()
            if not (pp == state.WS or pp.is_relative_to(state.WS)):
                return "Файл вне рабочей папки."
    k = rec["kind"]
    if k == "file":
        f = pathlib.Path(rec["path"])
        if rec["bak"]:
            shutil.copy2(rec["bak"], f)
        elif f.exists():
            trash_move(f)
    elif k == "move":
        a, b_ = pathlib.Path(rec["src"]), pathlib.Path(rec["dst"])
        if not b_.exists() or a.exists():
            return "Не получилось: исходное место занято или файл уже перемещён."
        a.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(b_), str(a))
    elif k == "trash":
        o, t = pathlib.Path(rec["orig"]), pathlib.Path(rec["trash"])
        if not t.exists() or o.exists():
            return "Не получилось: файл уже восстановлен или место занято."
        o.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(t), str(o))
    elif k == "dir":
        directory = pathlib.Path(rec["created_dir"])
        if directory.exists():
            if not directory.is_dir():
                return "Не получилось: созданный путь больше не является папкой."
            try:
                directory.rmdir()
            except OSError:
                return "Не получилось удалить папку: она не пуста."
    state.UNDO.pop(rid, None)
    if rec.get("item"):
        events.patch_item(rec["item"], {"undo": None, "undone": True})
    task_id = rec.get("task_id")
    if task_id and not any(item.get("task_id") == task_id for item in state.UNDO.values()):
        for item in state.TRANSCRIPT:
            if item.get("role") == "summary" and item.get("undo_task") == task_id:
                events.patch_item(item["id"], {"undo_task": None, "undone": True})
                break
    events.emit({"type": "tree", "items": util.tree()})
    return None


def do_undo_task(task_id):
    """Отменяет все записанные файловые операции одного задания."""
    records = [(rid, rec) for rid, rec in state.UNDO.items() if rec.get("task_id") == task_id]
    if not records:
        return "Для этой задачи нечего отменять."

    workspace = pathlib.Path(state.WS).resolve()
    simulated = {}

    def safe_path(value):
        path = pathlib.Path(value).resolve()
        if path != workspace and not path.is_relative_to(workspace):
            return None
        return path

    def exists(path):
        if path not in simulated:
            simulated[path] = path.exists()
        return simulated[path]

    # Сначала проверяем всю последовательность, чтобы избежать частичного отката.
    for _, rec in reversed(records):
        kind = rec.get("kind")
        for key in ("path", "src", "dst", "orig", "trash", "created_dir"):
            if key in rec and safe_path(rec[key]) is None:
                return "Откат задачи остановлен: файл вне рабочей папки."
        if kind == "file":
            path = pathlib.Path(rec["path"]).resolve()
            backup_path = rec.get("bak")
            if backup_path:
                backup_path = pathlib.Path(backup_path).resolve()
                backup_root = (workspace / ".agent_backup").resolve()
                if not backup_path.is_relative_to(backup_root) or not backup_path.is_file():
                    return "Откат задачи остановлен: резервная копия отсутствует или находится вне папки резервных копий."
                simulated[path] = True
            else:
                simulated[path] = False
        elif kind == "move":
            src, dst = pathlib.Path(rec["src"]).resolve(), pathlib.Path(rec["dst"]).resolve()
            if not exists(dst) or exists(src):
                return "Откат задачи остановлен: исходное место занято или перемещённый файл отсутствует."
            simulated[src], simulated[dst] = True, False
        elif kind == "trash":
            orig, trash = pathlib.Path(rec["orig"]).resolve(), pathlib.Path(rec["trash"]).resolve()
            if not exists(trash) or exists(orig):
                return "Откат задачи остановлен: файл уже восстановлен или исходное место занято."
            simulated[orig], simulated[trash] = True, False
        elif kind == "dir":
            directory = pathlib.Path(rec["created_dir"]).resolve()
            if exists(directory):
                if not directory.is_dir():
                    return "Откат задачи остановлен: созданный путь больше не является папкой."
                if any(exists(child.resolve()) for child in directory.iterdir()):
                    return "Откат задачи остановлен: созданная папка не пуста."
                simulated[directory] = False
        else:
            return "Откат задачи остановлен: неизвестный тип операции."

    undone = 0
    for rid, _ in reversed(records):
        error = do_undo(rid)
        if error:
            return f"Откат выполнен частично ({undone} из {len(records)} операций): {error}"
        undone += 1

    return None
