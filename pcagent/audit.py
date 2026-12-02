# -*- coding: utf-8 -*-
"""Аудит-лог: по одной строке JSON на каждый вызов инструмента.

Файл: <домашняя папка>/.pc_agent/logs/audit.jsonl, ротация 5 МБ × 3.
Поля: ts (время), tool (имя), args (сводка аргументов), result (ok|error|blocked|declined|skipped),
sandbox (вердикт песочницы для команд: allow|confirm|block, для остальных инструментов пусто), ms (длительность).
Содержимое файлов и секреты не пишутся: длинные поля заменяются размером, ключи-секреты — звёздочками.
"""
import json
import logging
import logging.handlers
import re
import time

from . import state

log = logging.getLogger(__name__)
MAX_BYTES = 5 * 1024 * 1024
BACKUPS = 3
BIG_FIELDS = {"content", "old", "new", "new_code", "sheets", "scenes", "text", "message", "config"}
SECRET_KEY = re.compile(r"(key|token|secret|password|passwd|auth|cookie|session)", re.I)
_LOGGER = {"l": None}


def path():
    return state.CONF_DIR / "logs" / "audit.jsonl"


def _writer():
    if _LOGGER["l"] is None:
        lg = logging.getLogger("pcagent.audit")
        lg.setLevel(logging.INFO)
        lg.propagate = False
        try:
            path().parent.mkdir(parents=True, exist_ok=True)
            h = logging.handlers.RotatingFileHandler(path(), maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(message)s"))
            lg.addHandler(h)
        except OSError:
            lg.addHandler(logging.NullHandler())
        _LOGGER["l"] = lg
    return _LOGGER["l"]


def reset():
    lg = logging.getLogger("pcagent.audit")
    for h in list(lg.handlers):
        lg.removeHandler(h)
        try:
            h.close()
        except Exception:
            log.info("пропущена ошибка, работа продолжается", exc_info=True)
    _LOGGER["l"] = None


def summarize_args(args):
    if not isinstance(args, dict):
        return {"raw": str(args)[:120]}
    out = {}
    for k, v in args.items():
        if SECRET_KEY.search(k):
            out[k] = "***"
        elif k in BIG_FIELDS or isinstance(v, (list, dict)):
            out[k] = f"<{len(json.dumps(v, ensure_ascii=False)) if not isinstance(v, str) else len(v)} симв.>"
        else:
            out[k] = str(v)[:160]
    return out


def result_status(result):
    r = str(result or "")
    if r.startswith(("Ошибка", "Неверные аргументы", "Неизвестный инструмент")):
        return "error"
    if "заблокирована политикой" in r:
        return "blocked"
    if r.startswith("Пользователь отклонил"):
        return "declined"
    if r.startswith("Не выполнено"):
        return "skipped"
    return "ok"


def sandbox_verdict(tool, args):
    if tool != "run_command" or not isinstance(args, dict):
        return ""
    from . import sandbox
    return sandbox.verdict(str(args.get("command", "")))["action"]


def record(tool, args, result, started):
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "tool": tool, "args": summarize_args(args),
           "result": result_status(result), "sandbox": sandbox_verdict(tool, args),
           "ms": int((time.time() - started) * 1000)}
    try:
        _writer().info(json.dumps(row, ensure_ascii=False))
    except Exception:
        log.info("не удалось записать аудит", exc_info=True)
