# -*- coding: utf-8 -*-
"""Выполнение команд (в системе или в Docker-песочнице)."""
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import pathlib

from . import events, fileops, sandbox, state, util

log = logging.getLogger(__name__)
BLENDER_SCRIPT_LIMIT = 10_000


def docker_available():
    if time.time() - state._DOCKER["t"] < 30:
        return state._DOCKER["ok"]
    ok = False
    if shutil.which("docker"):
        try:
            ok = subprocess.run(["docker", "info"], capture_output=True, timeout=8).returncode == 0
        except Exception:
            ok = False
    state._DOCKER.update({"t": time.time(), "ok": ok})
    return ok


def docker_on():
    return sandbox.mode() == "docker"


def docker_cmd(command):
    d = state.CFG.get("docker", {})
    cmd = ["docker", "run", "--rm", "-v", f"{state.WS}:/work", "-w", "/work", "--memory", "2g", "--cpus", "2"]
    if not d.get("net", True):
        cmd += ["--network", "none"]
    if os.name != "nt" and hasattr(os, "getuid"):
        cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]
    return cmd + [d.get("image") or "python:3.12-slim", "sh", "-c", command]


# ---------- живой терминал: вывод команды по строкам ----------
MAX_LINES = 5000                 # сколько строк хранить в памяти для одного потока
MAX_OUT = 60000                  # сколько символов вывода вернуть модели
RETAIN = 20                      # сколько завершённых потоков помнить
STREAMS = {}
_STREAMS_LOCK = threading.Lock()


class Stream:
    """Вывод одной команды. Пишет фоновый поток чтения, читают страница (SSE) и инструмент."""

    def __init__(self, sid, command):
        self.id, self.command = sid, command
        self.lines = []                     # (вид: out|err, текст) — последние MAX_LINES строк
        self.total = 0                      # сколько строк было всего (для нумерации при обрезке)
        self.cond = threading.Condition()
        self.done = False
        self.code = None
        self.stopped = False
        self.proc = None
        self.started = time.time()

    def push(self, kind, text):
        with self.cond:
            self.lines.append((kind, text))
            self.total += 1
            if len(self.lines) > MAX_LINES:
                del self.lines[:len(self.lines) - MAX_LINES]
            self.cond.notify_all()

    def since(self, pos):
        """(всего строк, новые строки начиная с позиции pos, завершён ли поток). Позиции абсолютные."""
        with self.cond:
            base = self.total - len(self.lines)
            start = max(pos, base)
            return self.total, list(self.lines[start - base:]), self.done

    def wait_for(self, pos, timeout):
        with self.cond:
            if self.total > pos or self.done:
                return
            self.cond.wait(timeout)

    def finish(self, code):
        with self.cond:
            self.code = code
            self.done = True
            self.cond.notify_all()

    def stop(self):
        self.stopped = True
        _kill_tree(self.proc)


def _kill_tree(proc):
    """Останавливает программу вместе с её потомками (иначе sh/cmd оставит работать дочерний процесс)."""
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=15)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            log.info("пропущена ошибка, работа продолжается", exc_info=True)


def _register(stream):
    with _STREAMS_LOCK:
        STREAMS[stream.id] = stream
        done = [k for k, v in STREAMS.items() if v.done]
        for k in done[:-RETAIN] if len(done) > RETAIN else []:
            STREAMS.pop(k, None)


def get_stream(sid):
    with _STREAMS_LOCK:
        return STREAMS.get(str(sid or ""))


def stop_stream(sid):
    st = get_stream(sid)
    if st is None or st.done:
        return False
    st.stop()
    return True


def run_stream(args, shell_flag, env, timeout, stream):
    """Запускает программу, читает вывод по строкам в stream. Возвращает (код, вывод, ошибки, остановлено, по_таймауту)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    kw = {} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(args, shell=shell_flag, cwd=str(state.WS), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=flags, **kw)
    stream.proc = proc
    out, err = [], []
    sizes = {"out": 0, "err": 0}

    def pump(pipe, bucket, kind):
        try:
            for line in pipe:
                line = line.rstrip("\r\n")
                if sizes[kind] < MAX_OUT:
                    bucket.append(line + "\n")
                    sizes[kind] += len(line) + 1
                stream.push(kind, line)
        except (OSError, ValueError):
            log.info("пропущена ошибка, работа продолжается", exc_info=True)

    readers = [threading.Thread(target=pump, args=(proc.stdout, out, "out"), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, err, "err"), daemon=True)]
    for t in readers:
        t.start()
    end = time.time() + timeout
    timed_out = False
    while True:
        try:
            proc.wait(timeout=0.2)
            break
        except subprocess.TimeoutExpired:
            pass
        if state.CANCEL.is_set() or stream.stopped:
            stream.stopped = True
            _kill_tree(proc)
            proc.wait()
            break
        if time.time() > end:
            timed_out = True
            _kill_tree(proc)
            proc.wait()
            break
    for t in readers:
        t.join(3)
    for pipe in (proc.stdout, proc.stderr):
        try:
            pipe.close()
        except (OSError, ValueError):
            log.info("пропущена ошибка, работа продолжается", exc_info=True)
    if timed_out:
        stream.push("err", f"[прервано по таймауту: {timeout} с]")
    stream.finish(proc.returncode)
    return proc.returncode, "".join(out), "".join(err), stream.stopped, timed_out


def t_run_command(command):
    d = sandbox.verdict(command)
    sandbox.log(command, d)
    if d["action"] == "block":
        events.add_item({"role": "note", "id": util.uid(), "text": "🛡 Команда заблокирована: " + d["reasons"][0] + " — " + command[:120]})
        return sandbox.blocked_text(d)
    boxed = docker_on()
    if d["action"] == "confirm":
        detail = "\n".join("⚠ " + r for r in d["reasons"])
        if not fileops.confirm("Выполнить команду" + (" (в Docker)" if boxed else "") + ": " + command, detail, force=d["force"]):
            return "Пользователь отклонил."
    if boxed and not docker_available():
        return "Docker сейчас недоступен (не запущен?). Попроси пользователя запустить Docker Desktop."
    sid = util.uid()
    stream = Stream(sid, command)
    _register(stream)
    events.emit({"type": "stream", "id": sid, "command": command[:200], "docker": boxed})
    if boxed:
        args, shell_flag, env, timeout = docker_cmd(command), False, None, 300
    else:
        args, shell_flag, env, timeout = command, True, clean_env(), 180
    try:
        code, out, err, stopped, timed_out = run_stream(args, shell_flag, env, timeout, stream)
    except OSError as e:
        stream.finish(-1)
        return f"[поток {sid}] Не удалось запустить команду: {e}"
    if timed_out:
        return f"[поток {sid}] Команда прервана по таймауту ({timeout} с)."
    if stopped:
        return f"[поток {sid}] Команда остановлена пользователем (код {code}). Вывод до остановки:\n{out[-4000:]}"
    body = out + (("\n[stderr]\n" + err) if err else "")
    return f"[поток {sid}] [код {code}]\n{body[-8000:]}"


def t_run_blender(script_code):
    """Запускает подтверждённый Blender Python-скрипт из рабочей папки."""
    if not isinstance(script_code, str) or not script_code.strip():
        return "Нужен непустой Python-скрипт для Blender."
    if len(script_code) > BLENDER_SCRIPT_LIMIT:
        return f"Скрипт Blender слишком большой для безопасной проверки (максимум {BLENDER_SCRIPT_LIMIT} символов)."
    blender = shutil.which("blender")
    if not blender:
        return ("Blender не найден в PATH. Установи Blender с https://www.blender.org/download/ "
                "и перезапусти ПК-агент.")
    detail = (
        "Важно: Blender запускается без изоляции ОС. Рабочая папка и util.safe() ограничивают только путь "
        "временного скрипта, но не права самого Python-кода. Скрипт может читать и менять доступные пользователю "
        "файлы и обращаться к сети. Переменные окружения с именами секретов удалены, но это не песочница. "
        "Проверь весь код перед запуском.\n\n" + script_code
    )
    if not fileops.confirm("Запустить потенциально опасный Python-скрипт Blender", detail, force=True,
                           detail_limit=12_000):
        return "Пользователь отклонил запуск Blender."

    script_path = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".py", prefix=".agent_blender_",
                dir=str(state.WS), delete=False) as script:
            script.write(script_code)
            script_path = pathlib.Path(script.name)
        safe_script = util.safe(script_path.relative_to(pathlib.Path(state.WS).resolve()).as_posix())
        result = subprocess.run(
            [blender, "--background", "--python", str(safe_script)],
            cwd=str(state.WS), env=clean_env(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
        )
        log_text = (result.stdout or "") + (("\n[stderr]\n" + result.stderr) if result.stderr else "")
        if result.returncode:
            return f"Blender завершился с кодом {result.returncode}.\n{log_text[-12000:]}"
        return "Blender завершил скрипт успешно.\n" + (log_text[-12000:] if log_text else "(лога нет)")
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or b""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        return "Blender остановлен: превышено ограничение времени (15 минут).\n" + str(output)[-4000:]
    except OSError as exc:
        log.exception("не удалось запустить Blender")
        return f"Не удалось запустить Blender: {exc}"
    finally:
        if script_path is not None:
            try:
                script_path.unlink(missing_ok=True)
            except OSError:
                log.warning("не удалось удалить временный Blender-скрипт: %s", script_path, exc_info=True)


_SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|COOKIE|SESSION)", re.I)
_SECRET_PREFIX = ("PC_AGENT", "DEEPSEEK", "OPENAI", "ANTHROPIC", "OPENROUTER", "TELEGRAM", "AWS_", "AZURE_", "GITHUB_", "GITLAB_", "HF_")


def clean_env(extra=None):
    """Окружение для запускаемых программ без ключей и паролей (чтобы команда или чужой сервер не увидели секреты агента)."""
    env = {k: v for k, v in os.environ.items() if not _SECRET_NAME.search(k) and not k.upper().startswith(_SECRET_PREFIX)}
    env.update(extra or {})
    return env
