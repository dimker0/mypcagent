# -*- coding: utf-8 -*-
"""Политика выполнения команд: что можно запускать без вопросов, что требует подтверждения, что запрещено всегда.

Режимы (state.CFG["sandbox_mode"]):
  guard  — по умолчанию. Запрещённое блокируется всегда (даже в режиме «всё разрешено»). Безобидные команды
           из белого списка выполняются без вопросов. Всё остальное — с подтверждением.
  docker — то же, но команды выполняются внутри Docker-контейнера с рабочей папкой и без доступа к системе.
  off    — без белого списка: каждая команда требует подтверждения. Запрещённое всё равно блокируется.
Опасные команды (удаление, сеть, права, завершение процессов, выход за рабочую папку) всегда спрашивают,
даже если включён режим «всё разрешено».
"""
import logging
import json
import pathlib
import re
import time

from . import state, util

log = logging.getLogger(__name__)

MODES = ("guard", "docker", "off")

# Всегда запрещено, без вопросов и в любом режиме.
BLOCK = [
    (r"(^|[\s;&|])rm\s+(-\w+\s+)*(/|~|\$HOME|/\*|\*)(\s|$)", "удаление корня системы или домашней папки"),
    (r"chmod\s+(-\w+\s+)*-?R?\s*777\s+/", "снятие защиты с корня системы"),
    (r":\(\)\s*\{", "fork bomb"),
    (r"\bmkfs(\.\w+)?\b", "форматирование диска"),
    (r"\bdd\s+.*\bof=/dev/", "запись напрямую на диск"),
    (r">\s*/dev/(sd|hd|nvme|disk)", "запись напрямую на диск"),
    (r"\b(format|diskpart|bcdedit|cipher\s+/w)\b", "низкоуровневая работа с дисками и загрузкой"),
    (r"\b(shutdown|reboot|halt|poweroff)\b|\binit\s+[06]\b", "выключение или перезагрузка компьютера"),
    (r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+)?(sh|bash|zsh|python\d?|perl)\b", "скачивание и немедленный запуск кода из интернета"),
    (r"\b(Invoke-WebRequest|iwr|Invoke-RestMethod|irm|DownloadString)\b[^|;]*\|\s*(iex|Invoke-Expression)", "скачивание и запуск кода из интернета"),
    (r"powershell[^\n]*\s-(e|enc|encodedcommand)\s", "запуск закодированной команды PowerShell"),
    (r"certutil[^\n]*-urlcache", "скачивание файла через certutil"),
    (r"\bbase64\b[^|\n]*-d[^|\n]*\|\s*(sh|bash)\b", "запуск декодированной команды"),
    (r"/dev/tcp/|\bnc\s+(-\w*e|-\w*c)\b|\bncat\b[^\n]*-e\b", "обратная оболочка (удалённый доступ)"),
    (r"\b(env|printenv|set|export)\b[^|\n]*\|[^\n]*\b(curl|wget|nc|ncat|Invoke-WebRequest|iwr)\b", "отправка переменных окружения в сеть"),
    (r"\.pc_agent", "доступ к настройкам агента (там ключи)"),
    (r"\breg\s+(delete|add)\s+HK(LM|CR)", "изменение системного реестра"),
]

# Опасное: спрашиваем всегда, даже в режиме «всё разрешено».
DANGER = [
    (r"\b(rm|rmdir|del|erase|Remove-Item|ri)\b", "удаление файлов"),
    (r"\bkill\b|\btaskkill\b|\bpkill\b|\bStop-Process\b", "завершение процессов"),
    (r"\b(sudo|runas|doas)\b", "повышение привилегий"),
    (r"\bgit\s+(push\b.*--force|push\b.*-f\b|reset\s+--hard|clean\b.*-\w*f)", "необратимые действия в git"),
    (r"\b(curl|wget|Invoke-WebRequest|iwr|Invoke-RestMethod|irm)\b", "загрузка из интернета"),
    (r"\b(chmod|chown|icacls|takeown|attrib)\b", "смена прав доступа"),
    (r"\b(sc|net)\s+(stop|delete|user|localgroup)\b", "системные службы и учётные записи"),
    (r"\bDROP\s+(TABLE|DATABASE)\b", "удаление таблиц базы данных"),
    (r"\bscp\b|\bssh\b|\bsftp\b|\bftp\b", "соединение с другими компьютерами"),
]

# Безобидные программы: без вопросов, если команда целиком из них (через && ; | — каждая часть проверяется).
SAFE = {"python", "python3", "py", "node", "git", "ls", "dir", "cat", "type", "echo", "pwd", "cd", "mkdir", "head", "tail",
        "grep", "findstr", "find", "where", "sort", "wc", "tree", "ffmpeg", "ffprobe", "rg", "diff", "touch", "date",
        "true", "false", "which", "whoami"}


def mode():
    m = state.CFG.get("sandbox_mode")
    if m in MODES:
        return m
    return "docker" if (state.CFG.get("docker") or {}).get("on") else "guard"


def segments(command):
    return [s.strip() for s in re.split(r"&&|\|\||;|\||&", command) if s.strip()]


def _program(seg):
    tok = seg.split()[0] if seg.split() else ""
    tok = tok.strip("\"'")
    return re.split(r"[\\/]", tok)[-1].lower().removesuffix(".exe")


def _outside(tok):
    t = tok.strip("\"'")
    if t in ("/dev/null", "NUL", "nul"):
        return False
    if re.match(r"^(~|\$HOME\b|\$\{HOME\})", t) or re.search(r"%[A-Za-z_][\w]*%", t):
        return True
    if re.match(r"^[A-Za-z]:[\\/]", t):                             # диск Windows — всегда за пределами проекта
        return True
    if t.startswith(("/", "\\")) and (len(t) > 2 and (t[1:2].isalpha() and t[2:3] not in ("", " ") or "/" in t[1:] or "\\" in t[1:])):
        # /etc/x, /home, C:... — путь; однобуквенные ключи Windows вроде /s, /q не считаем путём
        try:
            return not pathlib.Path(t).resolve().is_relative_to(state.WS)
        except Exception:
            return True
    return ".." in re.split(r"[\\/]", t)


def outside_paths(command):
    out = []
    for tok in re.split(r"\s+", command):
        tok = tok.split("=", 1)[-1] if re.match(r"^-{0,2}\w[\w-]*=", tok) else tok
        if tok and not tok.startswith("-") and _outside(tok):
            out.append(tok.strip("\"'")[:60])
    return out


def verdict(command):
    """{'action': 'block'|'allow'|'confirm', 'reasons': [...], 'force': bool}"""
    cmd = (command or "").strip()
    if not cmd:
        return {"action": "block", "reasons": ["пустая команда"], "force": False}
    for rx, why in BLOCK:
        if re.search(rx, cmd, re.I):
            return {"action": "block", "reasons": [why], "force": False}
    danger = [why for rx, why in DANGER if re.search(rx, cmd, re.I)]
    outside = outside_paths(cmd)
    if outside:
        danger.append("обращение за пределы рабочей папки: " + ", ".join(outside[:3]))
    force = bool(danger)
    confirm_mode = state.CFG.get("confirm_mode", "danger")
    trusted_folder = bool(state.CFG.get("trusted_folder"))
    if confirm_mode == "auto":
        segs = segments(cmd)
        if segs and all(_program(s) in SAFE for s in segs):
            return {"action": "allow", "reasons": [], "force": False}
        if not danger:
            return {"action": "allow", "reasons": [], "force": False}
        # Даже в автоопасные и системные команды остаются подтверждаемыми.
        return {"action": "confirm", "reasons": danger, "force": True}
    if mode() == "off":
        return {"action": "confirm", "reasons": danger, "force": force}
    segs = segments(cmd)
    whitelisted = bool(segs) and all(_program(s) in SAFE for s in segs)
    if not force and whitelisted:
        return {"action": "allow", "reasons": [], "force": False}
    if confirm_mode == "all":
        reasons = danger or ["режим «спрашивать всё»"]
        return {"action": "confirm", "reasons": reasons, "force": force}
    if confirm_mode == "danger" and not danger and whitelisted:
        return {"action": "allow", "reasons": [], "force": False}
    reasons = danger or ["команда не из белого списка"]
    return {"action": "confirm", "reasons": reasons, "force": force}


def log(command, d):
    try:
        state.CONF_DIR.mkdir(parents=True, exist_ok=True)
        with open(state.CONF_DIR / "sandbox.log", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "mode": mode(), "action": d["action"],
                                "reasons": d["reasons"], "command": command[:300]}, ensure_ascii=False) + "\n")
    except OSError:
        log.info("пропущена ошибка, работа продолжается", exc_info=True)


def blocked_text(d):
    return ("Команда заблокирована политикой безопасности: " + d["reasons"][0] + ". "
            "Используй встроенные инструменты (write_file, edit_file, search, list_dir…) или попроси пользователя выполнить её вручную.")
