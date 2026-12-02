# -*- coding: utf-8 -*-
"""Cloudflare Quick Tunnel для временного удалённого доступа."""
import atexit
import logging
import re
import secrets
import shutil
import subprocess
import threading

from . import config, state

log = logging.getLogger(__name__)

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.I)
_LOCK = threading.RLock()
_PROCESS = None
_URL = ""
_READER = None


def find_cloudflared():
    return shutil.which("cloudflared")


def parse_url(text):
    match = URL_RE.search(text or "")
    return match.group(0) if match else ""


def _save(url):
    state.CFG["tunnel_url"] = url
    state.CFG["tunnel_enabled"] = bool(url)
    config.save_cfg()


def _ensure_pin():
    state.LAN = True
    if not state.PIN:
        state.PIN = "".join(secrets.choice("0123456789") for _ in range(6))


def _reader(proc):
    global _URL
    stream = getattr(proc, "stderr", None) or getattr(proc, "stdout", None)
    if stream is None:
        return
    try:
        for raw in iter(stream.readline, ""):
            if not raw:
                break
            text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
            url = parse_url(text)
            if url:
                with _LOCK:
                    _URL = url
                    _save(url)
                log.info("туннель запущен: %s", url)
                print("Удалённый адрес: " + url)
    except (OSError, ValueError):
        log.info("чтение вывода cloudflared завершено", exc_info=True)


def start(port=None):
    """Запускает cloudflared. Возвращает статус и текст ошибки."""
    global _PROCESS, _URL
    if status()["running"]:
        return status(), ""
    exe = find_cloudflared()
    if not exe:
        return status(), "cloudflared не найден. Установи Cloudflare Tunnel и повтори запуск."
    port = int(port or state.PORT or 8765)
    _ensure_pin()
    try:
        proc = subprocess.Popen(
            [exe, "tunnel", "--url", f"http://127.0.0.1:{port}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
            bufsize=0,
        )
    except OSError as exc:
        return status(), "Не удалось запустить cloudflared: " + str(exc)
    with _LOCK:
        _PROCESS = proc
        _URL = ""
    state.CFG["tunnel_enabled"] = True
    config.save_cfg()
    threading.Thread(target=_reader, args=(proc,), daemon=True).start()
    log.info("запуск cloudflared на порт %s", port)
    return status(), ""


def stop():
    global _PROCESS, _URL
    with _LOCK:
        proc = _PROCESS
        _PROCESS = None
        url = _URL
        _URL = ""
        state.CFG["tunnel_enabled"] = False
        state.CFG["tunnel_url"] = ""
        try:
            config.save_cfg()
        except OSError:
            log.info("не удалось сохранить состояние туннеля при остановке", exc_info=True)
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            try:
                proc.kill()
                proc.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                pass
    for stream_name in ("stdout", "stderr"):
        if proc is not None:
            stream = getattr(proc, stream_name, None)
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
    if url:
        log.info("туннель остановлен: %s", url)
    return status()


def status():
    global _PROCESS
    with _LOCK:
        proc = _PROCESS
        running = proc is not None and getattr(proc, "poll", lambda: 1)() is None
        if proc is not None and not running:
            _PROCESS = None
        url = _URL or (state.CFG.get("tunnel_url", "") if running else "")
    return {
        "enabled": bool(state.CFG.get("tunnel_enabled")),
        "running": running,
        "url": url,
        "pin_required": bool(state.PIN),
    }


def set_enabled(enabled, port=None):
    if enabled:
        st, err = start(port)
        return ({"error": err}, 400) if err else (st, 200)
    return stop(), 200


atexit.register(stop)
