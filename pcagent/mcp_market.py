# -*- coding: utf-8 -*-
"""Поиск и установка MCP-серверов из официального каталога и mcp.so."""
import json
import re
import urllib.parse
import urllib.request

CATALOG = [
    {"name": "memory", "description": "Постоянная память MCP", "command": "npx",
     "args": ["-y", "@modelcontextprotocol/server-memory"], "source": "official"},
    {"name": "filesystem", "description": "Доступ MCP к рабочим файлам", "command": "npx",
     "args": ["-y", "@modelcontextprotocol/server-filesystem"], "source": "official"},
    {"name": "git", "description": "Операции с Git репозиторием", "command": "uvx",
     "args": ["mcp-server-git"], "source": "official"},
    {"name": "sqlite", "description": "MCP-сервер SQLite", "command": "uvx",
     "args": ["mcp-server-sqlite"], "source": "mcp.so"},
]


def _http_json(url, timeout=8):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "PC-Agent"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def search(query="", limit=20):
    query = str(query or "").strip()
    out = list(CATALOG)
    if query:
        needle = query.lower()
        out = [x for x in out if needle in (x["name"] + " " + x["description"]).lower()]
    if not query:
        out = list(CATALOG)

    try:
        url = "https://registry.modelcontextprotocol.io/v0/servers?" + urllib.parse.urlencode({"search": query})
        data = _http_json(url)
        items = data.get("servers", data.get("items", [])) if isinstance(data, dict) else data
        for item in items or []:
            if not isinstance(item, dict):
                continue
            meta = item.get("server", item)
            name = str(meta.get("name") or meta.get("id") or "").strip("/")
            name = re.sub(r"[^a-zA-Z0-9_-]+", "-", name).strip("-").lower()
            if not name:
                continue
            description = str(meta.get("description") or "MCP-сервер из official registry")[:300]
            packages = meta.get("packages") or []
            command, args = "", []
            if packages:
                package = packages[0]
                command = str(package.get("command") or package.get("runtimeHint") or "")
                raw_args = package.get("args") or []
                args = [str(x) for x in raw_args]
            remote = meta.get("remotes") or []
            if remote and isinstance(remote[0], dict) and remote[0].get("url"):
                entry = {"name": name, "description": description, "url": remote[0]["url"], "source": "official"}
            elif command:
                entry = {"name": name, "description": description, "command": command, "args": args,
                         "source": "official"}
            else:
                continue
            if entry not in out:
                out.append(entry)
    except Exception:
        pass
    return out[:max(1, int(limit))]


def install(entry, confirmed=False):
    from . import mcp
    if not confirmed:
        raise mcp.McpError("Установка MCP-сервера требует подтверждения запуска команды.")
    if not isinstance(entry, dict):
        raise mcp.McpError("Неверная запись MCP-marketplace.")
    name = str(entry.get("name") or "").strip()
    if not name:
        raise mcp.McpError("У сервера нет имени.")
    if entry.get("url"):
        parsed = mcp.parse_input(str(entry["url"]), name)
    elif entry.get("command"):
        line = " ".join([str(entry["command"])] + [str(a) for a in entry.get("args", [])])
        parsed = mcp.parse_input(line, name)
    else:
        raise mcp.McpError("Для сервера нет command или URL.")
    return mcp.add(parsed)
