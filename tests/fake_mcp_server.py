#!/usr/bin/env python3
"""Подставной MCP-сервер (stdio) для тестов. Построчный JSON-RPC, как у настоящих серверов.
Переменные окружения: FAKE_MCP_PIDFILE (записать pid), FAKE_MCP_ENVFILE (записать окружение), FAKE_MCP_PING (спросить ping у клиента),
FAKE_MCP_NOISE (печатать в stdout посторонние строки), FAKE_MCP_NAME (имя сервера)."""
import json
import os
import sys
import time

TOOLS = [
    {"name": "add", "description": "Складывает два числа", "inputSchema": {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object",
     "properties": {"a": {"type": "number"}, "b": {"type": "number"}}, "required": ["a", "b"]}},
    {"name": "echo", "description": "Возвращает текст", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
    {"name": "weather.v2", "description": "Погода (только чтение)", "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"city": {"type": "string"}}}},
    {"name": "boom", "description": "Всегда ошибка", "inputSchema": {"type": "object"}},
    {"name": "slow", "description": "Медленный", "inputSchema": {"type": "object", "properties": {"seconds": {"type": "number"}}}},
    {"name": "crash", "description": "Падает", "inputSchema": {"type": "object"}},
    {"name": "big", "description": "Большой ответ", "inputSchema": {"type": "object"}},
    {"name": "image", "description": "Картинка", "inputSchema": {"type": "object"}},
    {"name": "structured", "description": "Структурный ответ", "inputSchema": {"type": "object"}},
    {"name": "no_schema_tool", "description": "x" * 3000},
]


def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def reply(rid, result=None, error=None):
    send({"jsonrpc": "2.0", "id": rid, **({"error": error} if error else {"result": result})})


if os.environ.get("FAKE_MCP_PIDFILE"):
    with open(os.environ["FAKE_MCP_PIDFILE"], "w") as f:
        f.write(str(os.getpid()))
if os.environ.get("FAKE_MCP_ENVFILE"):
    with open(os.environ["FAKE_MCP_ENVFILE"], "w") as f:
        f.write(json.dumps(dict(os.environ)))
if os.environ.get("FAKE_MCP_NOISE"):
    print("Server starting... (не JSON)", flush=True)
sys.stderr.write("fake mcp started\n")
sys.stderr.flush()
NAME = os.environ.get("FAKE_MCP_NAME", "fake")

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    m, rid, p = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if m is None:                                          # ответ клиента на наш запрос (ping)
        if msg.get("id") == "srv-ping" and os.environ.get("FAKE_MCP_PING"):
            with open(os.environ["FAKE_MCP_PING"], "w") as f:
                f.write(json.dumps(msg))
        continue
    if m == "initialize":
        reply(rid, {"protocolVersion": p.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {"listChanged": True}},
                    "serverInfo": {"name": NAME, "version": "1.0"}})
    elif m == "notifications/initialized":
        if os.environ.get("FAKE_MCP_PING"):
            send({"jsonrpc": "2.0", "id": "srv-ping", "method": "ping"})
    elif m == "ping":
        reply(rid, {})
    elif m == "tools/list":
        cursor = p.get("cursor")
        if not cursor:
            reply(rid, {"tools": TOOLS[:4], "nextCursor": "page2"})
        else:
            reply(rid, {"tools": TOOLS[4:]})
    elif m == "tools/call":
        name, a = p.get("name"), p.get("arguments") or {}
        if name == "add":
            reply(rid, {"content": [{"type": "text", "text": f"{a['a']}+{a['b']}={a['a'] + a['b']}"}]})
        elif name == "echo":
            reply(rid, {"content": [{"type": "text", "text": str(a.get("text", ""))}]})
        elif name == "weather.v2":
            reply(rid, {"content": [{"type": "text", "text": f"В городе {a.get('city', '?')}: солнечно, +20"}]})
        elif name == "boom":
            reply(rid, {"content": [{"type": "text", "text": "что-то сломалось"}], "isError": True})
        elif name == "slow":
            time.sleep(float(a.get("seconds", 5)))
            reply(rid, {"content": [{"type": "text", "text": "наконец"}]})
        elif name == "crash":
            os._exit(3)
        elif name == "big":
            reply(rid, {"content": [{"type": "text", "text": "x" * 50000}]})
        elif name == "image":
            reply(rid, {"content": [{"type": "image", "mimeType": "image/png", "data": "iVBORw0KGgo" * 100}, {"type": "text", "text": "вот"}]})
        elif name == "structured":
            reply(rid, {"content": [], "structuredContent": {"temp": 21, "city": "Амстердам"}})
        else:
            reply(rid, error={"code": -32602, "message": f"неизвестный инструмент {name}"})
    elif rid is not None:
        reply(rid, error={"code": -32601, "message": f"метод {m} не поддерживается"})
