# -*- coding: utf-8 -*-
"""Журнал работы: файл agent.log с ротацией (5 МБ × 3 копии). Ошибки, которые раньше молча пропускались, попадают сюда.

Расположение: <домашняя папка>/.pc_agent/logs/agent.log. Уровень INFO: видны пропущенные ошибки и важные события.
"""
import logging
import logging.handlers

from . import state

LOG_NAME = "pcagent"
MAX_BYTES = 5 * 1024 * 1024
BACKUPS = 3
_DONE = {"ok": False}


def log_path():
    return state.CONF_DIR / "logs" / "agent.log"


def setup():
    """Подключает файл к логгеру pcagent. Повторный вызов ничего не дублирует."""
    if _DONE["ok"]:
        return log_path()
    root = logging.getLogger(LOG_NAME)
    root.setLevel(logging.INFO)
    root.propagate = False
    path = log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(h)
    except OSError:
        root.addHandler(logging.NullHandler())            # нет прав на папку — агент работает и без журнала
    _DONE["ok"] = True
    return path


def reset():
    """Для тестов: снимает обработчики и позволяет настроить журнал заново."""
    root = logging.getLogger(LOG_NAME)
    for h in list(root.handlers):
        root.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
    _DONE["ok"] = False
