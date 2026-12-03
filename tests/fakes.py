# -*- coding: utf-8 -*-
"""Подставные серверы для тестов: «модель» (OpenAI-совместимая) и Telegram. Реальные ключи и интернет не нужны."""
import io
import io
import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GAME_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Игра</title><style>canvas{width:min(92vw,480px)}@media(max-width:600px){button{min-height:44px}}</style></head>
<body><main><h1>Змейка</h1><section id="start-screen"><button id="start">Начать</button></section>
<canvas id="game"></canvas><button id="pause">Пауза</button><script src="game.js"></script></main></body></html>"""
GAME_JS = """const startScreen=document.querySelector("#start-screen");
const startButton=document.querySelector("#start");
const pauseButton=document.querySelector("#pause");
let paused=true;
let score=Number(localStorage.getItem("game-score")||0);
startButton.addEventListener("click",()=>{paused=false;startScreen.hidden=true;});
pauseButton.addEventListener("click",()=>{paused=!paused;pauseButton.textContent=paused?"Продолжить":"Пауза";localStorage.setItem("game-score",String(score));});
document.querySelector("#game").addEventListener("touchstart",event=>event.preventDefault(),{passive:false});
"""
BROKEN_PAGE_HTML = "<html><head><title>Игра</title></head><body><canvas id=c></canvas><script src='game.js'></script></body></html>"
MODELS = ["native", "dumb", "game", "game-ask", "script", "trunc", "video", "video-long", "burn", "burn-nousage",
          "loop", "stopper", "asker", "silent", "editor", "mcp", "rulesmaker", "shell"]


CONCEPTS = [("автомобил", "машин", "car", "vehicle", "авто"), ("скидк", "discount", "rebate", "акци"), ("погод", "weather", "forecast", "temperature"),
            ("клиент", "customer", "client"), ("цен", "price", "стоимост", "cost")]


def fake_embedding(text):
    """Понятный «смысловой» вектор: слова-синонимы попадают в один измерение (скидка ≈ discount ≈ rebate)."""
    import hashlib
    words = [w for w in "".join(c if c.isalnum() else " " for c in text.lower()).split() if w]
    vec = [0.0] * (len(CONCEPTS) + 8)
    for w in words:
        hit = False
        for i, group in enumerate(CONCEPTS):
            if any(w.startswith(g) for g in group):
                vec[i] += 3.0
                hit = True
        if not hit:
            vec[len(CONCEPTS) + int(hashlib.md5(w.encode()).hexdigest(), 16) % 8] += 0.3
    return vec


def n_all_tools(msgs):
    return sum(1 for m in msgs if m["role"] == "tool")


class FakePopen:
    """Подставная программа для тестов терминала: отдаёт заранее заданный вывод, ничего не запускает."""

    def __init__(self, args, out="", err="", code=0, **kw):
        self.args, self.kw = args, kw
        self.stdout = io.StringIO(out)
        self.stderr = io.StringIO(err)
        self.returncode = code
        self.pid = 0

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        pass


def fake_popen(out="", err="", code=0):
    def make(args, **kw):
        return FakePopen(args, out=out, err=err, code=code, **kw)
    return make


class _Server:
    def __init__(self, handler_cls):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class FakeLLM(_Server):
    """Поведение выбирается по имени модели: native, dumb, game, game-ask, script, trunc."""

    def __init__(self, tag=None):
        self.requests = []
        self.embed_calls = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                d = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(d)))
                self.end_headers()
                self.wfile.write(d)

            def do_GET(self):
                if self.path.endswith("/models"):
                    return self._json({"data": [{"id": m} for m in MODELS]})
                self._json({"error": "not found"}, 404)

            def do_POST(self):
                if self.path.endswith("/embeddings"):
                    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    outer.embed_calls.append(body)
                    inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
                    return self._json({"data": [{"index": i, "embedding": fake_embedding(t)} for i, t in enumerate(inputs)]})
                if not self.path.endswith("/chat/completions"):
                    return self._json({"error": "not found"}, 404)
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                outer.handle(self, body)

        super().__init__(H)
        self.tag = tag or self.port

    # --- ответы ---
    def handle(self, h, body):
        model, msgs = body["model"], body["messages"]
        sysmsg = msgs[0]["content"] if msgs and msgs[0]["role"] == "system" else ""
        if not body.get("stream"):
            if sysmsg.startswith("Ты сжимаешь историю"):
                return h._json({"choices": [{"message": {"content": "ЦЕЛЬ: сделать игру змейка. СДЕЛАНО: index.html. ОСТАЛОСЬ: звук."}}]})
            if model == "dumb":
                return h._json({"choices": [{"message": {"role": "assistant", "content": "вот команда list_dir"}}]})
            call = {"id": "p1", "type": "function", "function": {"name": "list_dir", "arguments": "{\"path\": \".\"}"}}
            return h._json({"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [call]}}]})
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.end_headers()
        send = lambda d: (h.wfile.write(("data: " + json.dumps(d) + "\n\n").encode()), h.wfile.flush())
        say = lambda t: send({"choices": [{"delta": {"content": t}}]})
        last_user = max(i for i, m in enumerate(msgs) if m["role"] == "user")
        lu = msgs[last_user]["content"] if isinstance(msgs[last_user]["content"], str) else ""
        n_tools = sum(1 for m in msgs[last_user:] if m["role"] == "tool")
        names = [t["function"]["name"] for t in body.get("tools", [])]

        def call(name, args):
            send({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"c{n_tools}",
                                                        "function": {"name": name, "arguments": json.dumps(args)}}]}}]})

        pt = 4090 if model == "trunc" else 1000
        if model == "dumb":
            last = msgs[-1]
            if "tools" in body:
                say("Откройте терминал и введите:\n```bash\nmkdir site\n```\nСохраните файл index.html.")
            elif last["role"] == "user" and last["content"].startswith("[результат инструмента]"):
                say("Готово, файл создан.")
            else:
                say("Создаю файл.\n```tool\n{\"name\":\"write_file\",\"args\":{\"path\":\"notes.txt\",\"content\":\"привет\"}}\n```")
        elif model.startswith("game"):
            if lu.startswith("Создай браузерную игру"):
                if n_tools == 0:
                    call("write_file", {"path": "game/index.html", "content": GAME_HTML})
                else:
                    say("Игра создана. Хотите, чтобы я добавил музыку?" if model == "game-ask" else "Игра создана.")
            elif lu.startswith("[АВТОПИЛОТ]"):
                if n_tools == 0:
                    call("write_file", {"path": "game/game.js", "content": GAME_JS})
                else:
                    say("Готово: добавил game.js.")
            else:
                say("не знаю")
        elif model in ("burn", "burn-nousage"):               # каждый раз новый вызов (не зацикливание), но токены горят
            n_calls = sum(1 for m in msgs if m["role"] == "assistant")
            call("list_dir", {"path": f"папка{n_calls}"})
        elif model == "loop":                                 # три одинаковых вызова подряд, пока не придёт «СТОП»
            stopped = any(isinstance(m.get("content"), str) and "СТОП, смени подход" in m["content"] for m in msgs)
            wrote_b = any(m["role"] == "tool" and "b.txt" in str(m.get("content")) for m in msgs)
            if stopped and not wrote_b:
                call("write_file", {"path": "b.txt", "content": "другой путь"})
            elif stopped:
                say("Готово: сменил подход.")
            else:
                call("write_file", {"path": "a.txt", "content": "одно и то же"})
        elif model == "stopper":                              # остановился, не сказав «готово» → нужен толчок
            nudged = any(m["role"] == "user" and isinstance(m.get("content"), str) and m["content"].startswith("Ты остановился") for m in msgs)
            n_all = sum(1 for m in msgs if m["role"] == "tool")
            if n_all == 0:
                call("write_file", {"path": "a.txt", "content": "1"})
            elif not nudged:
                say("Я создал первый файл, остальное продолжу позже.")
            elif n_all == 1:
                call("write_file", {"path": "b.txt", "content": "2"})
            else:
                say("Готово: оба файла созданы.")
        elif model == "editor":                               # переписывает list.txt: два отдельных изменения
            if n_tools == 0:
                call("write_file", {"path": "list.txt", "content": "a\nB\nc\nd\ne\nf\nG\nh\n"})
            else:
                say("Готово: файл изменён.")
        elif model == "mcp":
            if n_all_tools(msgs) == 0 and any(t["function"]["name"].endswith("__add") for t in body.get("tools", [])) and "посчитай" in lu:
                call("mcp__fake_mcp_server__add", {"a": 2, "b": 3})
            elif "посчитай" in lu:
                say("Готово: результат получен.")
            else:
                say("Ответ. Готово.")
        elif model == "rulesmaker":                           # создаёт файл правил в ходе работы (как бы агент сам записал AGENTS.md)
            if "правила" in lu and n_tools == 0:
                call("write_file", {"path": "AGENTS.md", "content": "ПРАВИЛО_ОТ_АГЕНТА: всегда пиши тесты к новому коду\n"})
            else:
                say("Готово: правила записаны.")
        elif model == "shell":                                # запускает долгую команду с выводом по строкам
            if n_tools == 0 and "медлен" in lu:
                call("run_command", {"command": "python slow.py"})
            elif n_tools == 0 and "бесконечн" in lu:
                call("run_command", {"command": "python forever.py"})
            else:
                say("Готово: команда выполнена.")
        elif model == "asker":
            say("Какой цвет файла предпочитаете?")
        elif model == "silent":
            say("Хорошо.")
        elif model == "video-long":
            if n_tools == 0:
                call("make_video", {"output": "long.mp4", "quality": "hd", "format": "landscape",
                                    "scenes": [{"file": "a.jpg", "duration": 4, "effect": "zoom"}] * 6})
            else:
                say("Готово: ролик собран.")
        elif model == "video":
            if lu.startswith("[ПРОВЕРКА]"):
                say("Проверка пройдена.")
            elif n_tools == 0:
                call("list_media", {})
            elif n_tools == 1:
                call("make_video", {"output": "result.mp4", "quality": "draft", "format": "auto", "scenes": [
                    {"title": "Мой ролик", "duration": 2},
                    {"file": "a.jpg", "duration": 2, "text": "Первая сцена"},
                    {"file": "b.jpg", "duration": 2, "text": "Вторая сцена"}]})
            elif n_tools == 2:
                call("check_video", {"path": "result.mp4"})
            else:
                say("Видео готово: result.mp4")
        elif model == "script":
            if n_tools == 0:
                call("write_file", {"path": "index.html", "content": BROKEN_PAGE_HTML})
            elif n_tools == 1:
                call("open_preview", {})
            else:
                say("Готово.")
        elif lu.startswith("[ПРОВЕРКА]"):
            say(f"Готово: проверка пройдена, замечаний нет (порт {self.tag}).")
        elif "заметку" in lu:
            plan = "propose_plan" in names
            if plan and n_tools == 0:
                call("propose_plan", {"steps": "1. создать notes.txt"})
            elif n_tools == (1 if plan else 0):
                call("write_file", {"path": "notes.txt", "content": "привет"})
            else:
                say(f"Заметка готова (порт {self.tag}, сообщений в истории: {len(msgs)}).")
        else:
            say(f"Ответ с порта {self.tag}, сообщений в истории: {len(msgs)}. Готово.")
        if model != "burn-nousage":
            send({"choices": [], "usage": {"prompt_tokens": 120000 if model == "burn" else pt, "completion_tokens": 50}})
        h.wfile.write(b"data: [DONE]\n\n")


class FakeTelegram(_Server):
    def __init__(self):
        self.updates = queue.Queue()
        self.sent = []
        self.docs = []
        self._n = 100
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                method = self.path.split("/")[-1]
                res = {"ok": True, "result": True}
                if method == "getMe":
                    res = {"ok": True, "result": {"username": "testbot"}}
                elif method == "getUpdates":
                    try:
                        res = {"ok": True, "result": [outer.updates.get(timeout=1)]}
                    except queue.Empty:
                        res = {"ok": True, "result": []}
                elif method == "sendMessage":
                    outer.sent.append(json.loads(raw))
                elif method == "sendDocument":
                    outer.docs.append(raw[:600])
                d = json.dumps(res).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(d)))
                self.end_headers()
                try:
                    self.wfile.write(d)
                except BrokenPipeError:
                    return

        super().__init__(H)

    def message(self, chat, text):
        self._n += 1
        self.updates.put({"update_id": self._n, "message": {"chat": {"id": chat}, "text": text}})

    def callback(self, chat, data):
        self._n += 1
        self.updates.put({"update_id": self._n, "callback_query": {"id": f"q{self._n}", "data": data,
                                                                    "message": {"chat": {"id": chat}}}})

    def texts(self):
        return [s["text"] for s in self.sent]
