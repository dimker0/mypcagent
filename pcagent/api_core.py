# -*- coding: utf-8 -*-
"""Основные команды интерфейса (чат, настройки, подключение ИИ, папки)."""
import logging
import hashlib
import os
import pathlib
import re
import subprocess
import sys
import threading

from . import agent, autopilot, config, context, events, fileops, gamedev, mcp, mcp_market, pagepreview, persist, providers, rag, sandbox, shell, skills_sync, state, textmode, tunnel, util

log = logging.getLogger(__name__)
EDITOR_MAX_BYTES = 1_000_000


def _editor_read_bytes(path):
    with path.open("rb") as source:
        raw = source.read(EDITOR_MAX_BYTES + 1)
    return raw if len(raw) <= EDITOR_MAX_BYTES else None


def api_chat(b):
    if not config.profiles():
        return {"error": "Сначала подключи ИИ (облако или локальный)."}, 400
    text = (b.get("message") or "").strip()
    if not text:
        return {"error": "Пустое сообщение."}, 400
    with state.LOCK:
        if state.BUSY:
            return {"error": "Агент ещё работает. Дождись ответа или нажми «Стоп»."}, 409
        state.BUSY = True
    state.CANCEL.clear()
    threading.Thread(target=agent.run_task, args=(text,), daemon=True).start()
    return {"ok": True}, 200


def api_stop(b):
    state.CANCEL.set()
    return {"ok": True}, 200


def api_confirm(b):
    p = state.PENDING.get(b.get("id"))
    if p:
        p["ans"] = b.get("answer", "no")
        p["ev"].set()
    return {"ok": True}, 200


def api_diff_answer(b):
    """Ответ на просмотр изменений: mode = all | none | always | partial (тогда rm/ad — решения по строкам)."""
    p = state.PENDING.get(b.get("id"))
    if p:
        mode = b.get("mode", "none")
        p["ans"] = {"mode": mode if mode in ("all", "none", "always", "partial") else "none",
                    "rm": b.get("rm") if isinstance(b.get("rm"), dict) else {},
                    "ad": b.get("ad") if isinstance(b.get("ad"), dict) else {}}
        p["ev"].set()
    return {"ok": True}, 200


def api_rag_status(b):
    return rag.status(), 200


def api_rag_reindex(b):
    return {"ok": rag.reindex(bool(b.get("full")))}, 200


def api_skills_sync(b):
    try:
        repositories = skills_sync.sync_skills()
    except skills_sync.SkillsSyncError as exc:
        log.warning("Не удалось обновить upstream skills: %s", exc)
        return {"error": str(exc)}, 502
    return {"ok": True, "repositories": repositories}, 200


def api_assets_list(b):
    try:
        assets = util.safe("assets")
    except ValueError as exc:
        return {"error": str(exc)}, 400
    if not assets.exists():
        return {"assets": []}, 200
    if not assets.is_dir():
        return {"error": "Путь assets существует, но это не папка."}, 400
    root = assets.resolve()
    images = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif"}
    textures = {".tga", ".bmp", ".hdr", ".exr"}
    models = {".glb", ".gltf", ".obj", ".fbx"}
    audio = {".wav", ".ogg", ".mp3", ".flac", ".m4a"}
    extensions = images | textures | models | audio
    resolution = None
    found = []
    for current, dirs, files in os.walk(root, followlinks=False):
        current_path = pathlib.Path(current)
        dirs[:] = sorted(name for name in dirs
                         if not name.startswith(".") and not (current_path / name).is_symlink())
        for name in sorted(files, key=str.lower):
            path = current_path / name
            suffix = path.suffix.lower()
            if path.is_symlink() or suffix not in extensions:
                continue
            try:
                resolved = util.safe(path.relative_to(state.WS).as_posix())
                if not resolved.is_relative_to(root):
                    continue
                size = resolved.stat().st_size
            except (OSError, ValueError):
                continue
            max_size = 100 * 1024 * 1024 if suffix in models else 25 * 1024 * 1024
            if size > max_size:
                continue
            kind = "model" if suffix in models else ("texture" if suffix in textures else
                                                    ("audio" if suffix in audio else "image"))
            resolution = None
            if kind in ("image", "texture") and suffix in (".png", ".jpg", ".jpeg", ".bmp"):
                try:
                    import struct
                    with resolved.open("rb") as source:
                        header = source.read(64)
                    if suffix == ".png" and header.startswith(b"\x89PNG") and len(header) >= 24:
                        width, height = struct.unpack(">II", header[16:24])
                        resolution = f"{width}x{height}"
                    elif suffix in (".jpg", ".jpeg"):
                        # Lightweight JPEG dimensions via SOF markers.
                        width = height = None
                        data = resolved.read_bytes()[:2 * 1024 * 1024]
                        pos = 2
                        while pos + 9 < len(data) and data[pos] == 0xff:
                            marker = data[pos + 1]
                            pos += 2
                            if marker in (0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7,
                                          0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf):
                                height = int.from_bytes(data[pos + 3:pos + 5], "big")
                                width = int.from_bytes(data[pos + 5:pos + 7], "big")
                                break
                            length = int.from_bytes(data[pos:pos + 2], "big")
                            pos += length
                        if width and height:
                            resolution = f"{width}x{height}"
                    elif suffix == ".bmp" and len(header) >= 26:
                        width = int.from_bytes(header[18:22], "little")
                        height = int.from_bytes(header[22:26], "little")
                        resolution = f"{width}x{height}"
                except (OSError, ValueError, struct.error):
                    resolution = None
            found.append({"path": resolved.relative_to(state.WS).as_posix(),
                          "kind": kind, "size": size, "format": suffix.lstrip(".").upper(),
                          "resolution": resolution})
            if len(found) >= 300:
                return {"assets": found, "truncated": True}, 200
    return {"assets": found, "truncated": False}, 200


def api_creative_3d(b):
    settings = state.CFG.get("creative_3d")
    if not isinstance(settings, dict):
        settings = {}
    provider = None
    if "provider" in b:
        provider = str(b.get("provider") or "").lower()
        if provider not in ("meshy", "replicate"):
            return {"error": "Выбери Meshy или Replicate."}, 400
    credentials = {}
    for field in ("meshy_api_key", "replicate_api_key"):
        if field in b:
            value = str(b.get(field) or "").strip()
            if len(value) > 500:
                return {"error": "API-ключ слишком длинный."}, 400
            credentials[field] = value
    model = None
    if "replicate_model" in b:
        model = str(b.get("replicate_model") or "").strip()
        if model and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", model):
            return {"error": "Модель Replicate должна иметь формат владелец/модель."}, 400
    state.CFG["creative_3d"] = settings
    if provider is not None:
        settings["provider"] = provider
    for field, value in credentials.items():
        if value:
            settings[field] = value
    if b.get("clear_meshy_key") is True:
        settings.pop("meshy_api_key", None)
    if b.get("clear_replicate_key") is True:
        settings.pop("replicate_api_key", None)
    if model is not None:
        if model:
            settings["replicate_model"] = model
        else:
            settings.pop("replicate_model", None)
    if any(key in b for key in ("provider", "meshy_api_key", "replicate_api_key",
                                "clear_meshy_key", "clear_replicate_key", "replicate_model")):
        config.save_cfg()
    return {
        "ok": True,
        "provider": settings.get("provider", "meshy"),
        "meshy_configured": bool(settings.get("meshy_api_key") or os.environ.get("MESHY_API_KEY")),
        "replicate_configured": bool(settings.get("replicate_api_key") or os.environ.get("REPLICATE_API_TOKEN")),
        "replicate_model": settings.get("replicate_model", ""),
    }, 200


def api_rag_set(b):
    c = dict(state.CFG.get("rag") or {})
    if "enabled" in b:
        c["enabled"] = bool(b["enabled"])
    if "embed_model" in b:
        c["embed_model"] = str(b["embed_model"] or "").strip()[:100]
    if str(b.get("k", "")).isdigit():
        c["k"] = max(1, min(10, int(b["k"])))
    state.CFG["rag"] = c
    config.save_cfg()
    if c.get("enabled", True):
        rag.reindex()
    return rag.status(), 200


def api_mcp_list(b):
    return {"servers": mcp.status_list()}, 200


def api_mcp_add(b):
    try:
        parsed = mcp.parse_input(b.get("line") or b.get("json") or "", str(b.get("name") or "").strip())
    except mcp.McpError as e:
        return {"error": str(e)}, 400
    return {"added": mcp.add(parsed), "servers": mcp.status_list()}, 200


def api_mcp_remove(b):
    mcp.remove(str(b.get("name") or ""))
    return {"servers": mcp.status_list()}, 200


def api_mcp_restart(b):
    mcp._start_async(str(b.get("name") or ""))
    return {"servers": mcp.status_list()}, 200


def api_mcp_trust(b):
    mcp.set_trust(str(b.get("name") or ""), bool(b.get("value")))
    return {"servers": mcp.status_list()}, 200


def api_mcp_market_search(b):
    return {"servers": mcp_market.search(str(b.get("query") or ""), int(b.get("limit") or 20))}, 200


def api_mcp_market_install(b):
    try:
        entry = b.get("entry")
        if not isinstance(entry, dict):
            entry = next((x for x in mcp_market.search(str(b.get("name") or ""), 20)
                          if x["name"] == str(b.get("name") or "")), None)
        if entry is None:
            return {"error": "Сервер не найден в marketplace."}, 404
        if b.get("confirmed") is not True:
            confirmation = {
                "confirmation_required": True,
                "name": str(entry.get("name") or ""),
            }
            if entry.get("url"):
                confirmation["url"] = str(entry["url"])
            else:
                confirmation["command"] = str(entry.get("command") or "")
                confirmation["args"] = [str(arg) for arg in entry.get("args", [])]
            return confirmation, 409
        names = mcp_market.install(entry, confirmed=True)
        return {"added": names, "servers": mcp.status_list()}, 200
    except mcp.McpError as e:
        return {"error": str(e)}, 400


def api_auto(b):
    state.AUTO = bool(b.get("value"))
    events.emit({"type": "auto", "value": state.AUTO})
    return {"ok": True}, 200


def api_confirm_mode(b):
    mode = str(b.get("mode") or "danger").strip()
    if mode not in ("auto", "danger", "all"):
        return {"error": "Режим подтверждений: auto, danger или all."}, 400
    state.CFG["confirm_mode"] = mode
    if mode == "auto":
        state.AUTO = True
    else:
        state.AUTO = False
    config.save_cfg()
    events.emit({"type": "confirm_mode", "mode": mode})
    events.emit({"type": "auto", "value": state.AUTO})
    return {"mode": mode, "auto": state.AUTO}, 200


def api_trusted_folder(b):
    state.CFG["trusted_folder"] = bool(b.get("value"))
    config.save_cfg()
    events.emit({"type": "trusted_folder", "value": bool(state.CFG["trusted_folder"])})
    return {"ok": True, "trusted_folder": bool(state.CFG["trusted_folder"])}, 200


def api_setup(b):
    key = (b.get("api_key") or "").strip()
    if not key:
        return {"error": "Вставь ключ."}, 400
    cfg, err, ids = providers.connect_cloud(key, b.get("base_url") or "", b.get("model") or "")
    if not cfg:
        log.warning("не удалось подключить облачную модель: %s", err or "причина не указана")
        return {"error": err or "Не удалось подключиться."}, 400
    cfg["name"] = "cloud"
    config.profiles()["cloud"] = cfg
    config.fix_mode("cloud")
    config.save_cfg()
    events.emit(events.snapshot())
    events.add_item({"role": "note", "id": util.uid(), "text": f"☁ Подключено: {cfg['provider']} · {cfg['model']}"
              + (f" (доступно моделей: {len(ids)}; сменить можно слева в поле «Модель»)" if len(ids) > 1 else "")})
    textmode.start_probe("cloud")
    return {"ok": True, "models": len(ids)}, 200


def api_local_scan(b):
    found = []
    cands = list(providers.LOCAL_CANDIDATES)
    custom = providers.normalize_base(b.get("base_url"))
    if custom:
        cands.insert(0, ("Свой адрес", custom))
    errors = []
    for name, base in cands:
        try:
            models = providers.list_models(base)
            found.append({"name": name, "base_url": base, "models": models})
        except Exception as e:
            errors.append((name, e))
    if not found:
        detail = next((e for name, e in errors if name == "Свой адрес"), errors[-1][1] if errors else None)
        hint = "Запусти Ollama (ollama serve) или LM Studio (Developer → Start Server), затем повтори поиск."
        if detail:
            hint += f" Причина последней ошибки: {type(detail).__name__}: {detail}"
        log.info("не найден локальный сервер моделей: %s", detail or "адреса недоступны")
        return {"servers": [], "error": hint}, 200
    return {"servers": found}, 200


def api_local_setup(b):
    base = providers.normalize_base(b.get("base_url"))
    if not base:
        return {"error": "Укажи адрес сервера."}, 400
    try:
        models = providers.list_models(base, timeout=8)
    except Exception as e:
        log.exception("не удалось подключиться к локальному серверу моделей")
        return {"error": f"Сервер не отвечает: {base}. Проверь, что он запущен и адрес API верный. "
                         f"Подробность: {type(e).__name__}: {e}"}, 400
    model = (b.get("model") or "").strip() or (models[0] if models else "")
    if not model:
        return {"error": "На сервере нет загруженных моделей. Скачай модель (например: ollama pull qwen2.5:7b)."}, 400
    name = next((n for n, u in providers.LOCAL_CANDIDATES if u == base), "Локальный ИИ")
    config.profiles()["local"] = {"name": "local", "provider": name, "base_url": base, "model": model,
                           "api_key": "local", "local": True}
    config.fix_mode("local")
    config.save_cfg()
    events.emit(events.snapshot())
    textmode.start_probe("local")
    return {"ok": True}, 200


def api_undo(b):
    if state.BUSY:
        return {"error": "Сначала останови агента."}, 409
    task_id = b.get("task_id")
    if task_id:
        err = fileops.do_undo_task(task_id)
        if err:
            return {"error": err}, 400
        persist.save_chat()
        return {"ok": True}, 200
    rid = b.get("id")
    if rid == "last":
        rid = list(state.UNDO)[-1] if state.UNDO else None
    err = fileops.do_undo(rid)
    if not err:
        persist.save_chat()
    return ({"error": err}, 400) if err else ({"ok": True}, 200)


def api_preview(b):
    try:
        url, rel, missing = pagepreview.make_preview(b.get("path") or "")
    except Exception as e:
        return {"error": str(e)}, 400
    return {"url": url, "missing": missing}, 200


def api_gamedev_start(b):
    return {"ok": True, "message": gamedev.t_start_game_project(
        b.get("path") or b.get("project_path") or "", b.get("type") or b.get("target") or "html")}, 200


def api_gamedev_reload(b):
    return {"ok": True, "message": gamedev.t_reload_game_project()}, 200


def api_gamedev_stop(b):
    return {"ok": True, "message": gamedev.t_stop_game_project()}, 200


def api_gamedev_status(b):
    return gamedev.t_gamedev_status(), 200


def api_gamedev_tools(b):
    return {"tools": gamedev.check_gamedev_tools()}, 200


def api_gamedev_playtest(b):
    report = gamedev.t_playtest_game(b.get("path") or b.get("html_path") or "")
    failed = "недоступен" in report or "не завершён" in report or "не найден" in report
    return {"report": report, "ok": not failed}, 200 if not failed else 400


def api_gamedev_checks(b):
    paths = b.get("paths")
    if paths is not None and not isinstance(paths, list):
        return {"error": "paths должен быть массивом путей."}, 400
    report = gamedev.t_gamedev_checks(paths)
    return report, 200


def api_gamedev_save_scene(b):
    result = gamedev.t_save_scene(b.get("asset"), b.get("scene"))
    failed = result.startswith("Ошибка") or result.startswith("Укажи") or result.startswith("Данные") or \
             result.startswith("Список") or result.startswith("Параметры") or result.startswith("Не удалось") or \
             result.startswith("Пользователь")
    return {"ok": not failed, "message": result}, 200 if not failed else 400


def api_gamedev_install(b):
    tool = str(b.get("tool") or "").strip().lower()
    if tool not in ("playwright", "chromium", "godot", "blender"):
        return {"error": "Неизвестный инструмент."}, 400
    hints = {
        "playwright": "python -m pip install playwright\npython -m playwright install chromium",
        "chromium": "Установи Chromium или Google Chrome системным менеджером пакетов.",
        "godot": "Скачай Godot 4 с официального сайта и добавь godot/godot4 в PATH.",
        "blender": "Скачай Blender с официального сайта и добавь blender в PATH.",
    }
    return {"confirmed": bool(b.get("confirmed")), "tool": tool,
            "message": ("Установка не выполнялась автоматически. Команда для подтверждения:\n" + hints[tool]
                        if not b.get("confirmed") else
                        "Установка требует запуска внешнего установщика. Базовый агент ничего не менял автоматически."),
            "command": hints[tool] if tool == "playwright" else ""}, 200


def api_plan(b):
    pend = state.PENDING.get(b.get("id"))
    if pend:
        pend["ans"] = "yes" if b.get("answer") == "yes" else "no"
        pend["text"] = str(b.get("text") or pend["text"])[:6000]
        pend["ev"].set()
    return {"ok": True}, 200


def api_plan_mode(b):
    state.PLAN = bool(b.get("value"))
    return {"ok": True}, 200


def api_prices(b):
    try:
        state.CFG["price_in"] = float(b.get("inp")) if str(b.get("inp", "")).strip() else None
        state.CFG["price_out"] = float(b.get("out")) if str(b.get("out", "")).strip() else None
    except ValueError:
        return {"error": "Цена должна быть числом, например 0.28"}, 400
    config.save_cfg()
    events.emit(events.usage_event())
    return {"ok": True}, 200


def api_rules(b):
    f = state.WS / "AGENTS.md"
    if not f.exists():
        f.write_text("# Правила для агента\n\n- Отвечай по-русски.\n- Не удаляй файлы без моего разрешения.\n"
                     "- Стиль кода: простой, с короткими комментариями.\n- Сайты и игры делай в отдельной папке проекта.\n",
                     encoding="utf-8")
    return api_open({"path": "AGENTS.md"})


def api_review_set(b):
    if "model" in b:
        m = str(b.get("model") or "").strip()
        known = {"cloud", "local", "same"} | set(config.profiles())
        if m not in known:
            return {"error": "Модель проверки: cloud, local, same или подключённый профиль."}, 400
        state.CFG["review_model"] = m
    if "criteria" in b:
        crit = b.get("criteria")
        if not isinstance(crit, list) or any(c not in state.REVIEW_CRITERIA for c in crit):
            return {"error": "Неизвестный критерий проверки."}, 400
        state.CFG["review_criteria"] = list(dict.fromkeys(crit))
    config.save_cfg()
    events.emit(events.snapshot_light())
    return {"model": state.CFG.get("review_model", state.DEFAULT_REVIEW_MODEL),
            "criteria": agent.review_criteria()}, 200


def api_verify(b):
    state.CFG["verify"] = bool(b.get("value"))
    config.save_cfg()
    return {"ok": True}, 200


def api_tunnel_status(b):
    return tunnel.status(), 200


def api_tunnel_set(b):
    return tunnel.set_enabled(bool(b.get("enabled")), state.PORT)


def api_docker_set(b):
    on = bool(b.get("on"))
    if on and not shell.docker_available():
        state.CFG["docker"] = {**state.CFG.get("docker", {}), "on": False}
        config.save_cfg()
        return {"error": "Docker не найден или не запущен. Установи Docker Desktop и запусти его."}, 400
    state.CFG["docker"] = {"on": on, "image": str(b.get("image") or "python:3.12-slim").strip()[:100],
                           "net": not bool(b.get("nonet"))}
    if on:
        state.CFG["sandbox_mode"] = "docker"
    elif state.CFG.get("sandbox_mode") == "docker":
        state.CFG["sandbox_mode"] = "guard"
    config.save_cfg()
    return {"ok": True}, 200


def api_stream_stop(b):
    ok = shell.stop_stream(b.get("id"))
    return ({"ok": True}, 200) if ok else ({"error": "Поток не найден или уже завершён."}, 404)


def api_editor_read(b):
    try:
        rel = str(b.get("path") or "").strip()
        if not rel or len(rel) > 1024:
            return {"error": "Укажи путь к файлу (до 1024 символов)."}, 400
        path = util.safe(rel)
        if not path.is_file():
            return {"error": "Файл не найден."}, 404
        raw = _editor_read_bytes(path)
        if raw is None:
            return {"error": "Файл больше 1 МБ — открой его во внешнем редакторе."}, 413
        if b"\0" in raw:
            return {"error": "Похоже, это бинарный файл. Открой его во внешнем приложении."}, 415
        try:
            content, encoding = raw.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            try:
                content, encoding = raw.decode("cp1251"), "cp1251"
            except UnicodeDecodeError:
                content, encoding = raw.decode("utf-8", errors="replace"), "utf-8"
        return {"path": path.relative_to(state.WS).as_posix(), "content": content,
                "hash": hashlib.sha256(raw).hexdigest(), "encoding": encoding,
                "newline": "\r\n" if b"\r\n" in raw else "\n"}, 200
    except (OSError, ValueError) as e:
        return {"error": str(e)}, 400


def api_editor_save(b):
    if state.BUSY:
        return {"error": "Дождись завершения задания агента перед сохранением файла."}, 409
    rel = str(b.get("path") or "").strip()
    content = b.get("content")
    expected_hash = str(b.get("hash") or "")
    if not rel or len(rel) > 1024 or not isinstance(content, str):
        return {"error": "Некорректный путь или содержимое файла."}, 400
    if len(content.encode("utf-8")) > EDITOR_MAX_BYTES:
        return {"error": "Файл больше 1 МБ — сохрани его во внешнем редакторе."}, 413
    try:
        path = util.safe(rel)
        if path.exists():
            if not path.is_file():
                return {"error": "Это не обычный файл."}, 400
            raw = _editor_read_bytes(path)
            if raw is None:
                return {"error": "Файл больше 1 МБ — сохрани его во внешнем редакторе."}, 413
            if hashlib.sha256(raw).hexdigest() != expected_hash:
                return {"error": "Файл изменился после открытия. Перезагрузи его, чтобы не затереть изменения."}, 409
        elif expected_hash:
            return {"error": "Файл удалён после открытия. Обнови редактор."}, 409
        elif not path.parent.is_dir():
            return {"error": "Папка для нового файла не существует."}, 400

        result = fileops.t_write_file(path.relative_to(state.WS).as_posix(), content)
        if result.startswith("Пользователь отклонил."):
            return {"error": "Изменения отклонены; файл не сохранён.", "declined": True}, 409
        raw = _editor_read_bytes(path)
        if raw is None:
            return {"error": "Файл стал больше 1 МБ во время сохранения."}, 413
        events.emit({"type": "tree", "items": util.tree()})
        return {"ok": True, "hash": hashlib.sha256(raw).hexdigest(), "content": util.read_text(path)[0],
                "result": result}, 200
    except (OSError, ValueError) as e:
        return {"error": str(e)}, 400


def api_sandbox_set(b):
    m = str(b.get("mode") or "")
    if m not in sandbox.MODES:
        return {"error": "Режим: guard, docker или off."}, 400
    if m == "docker" and not shell.docker_available():
        return {"error": "Docker не найден или не запущен. Установи Docker Desktop и запусти его."}, 400
    state.CFG["sandbox_mode"] = m
    state.CFG.setdefault("docker", {})["on"] = m == "docker"
    config.save_cfg()
    return {"mode": sandbox.mode()}, 200


def api_probe(b):
    if state.BUSY:
        return {"error": "Сначала останови агента."}, 409
    threading.Thread(target=textmode.run_probe, daemon=True).start()
    return {"ok": True}, 200


def api_force_text(b):
    state.CFG["force_text"] = bool(b.get("value"))
    config.save_cfg()
    events.emit(events.snapshot_light())
    return {"ok": True}, 200


def api_autopilot(b):
    if b.get("value") and not autopilot.enabled():
        return {"error": autopilot.DISABLED_TEXT}, 400
    state.CFG["autopilot"] = bool(b.get("value"))
    config.save_cfg()
    return {"ok": True}, 200


def api_make_game(b):
    idea = str(b.get("idea") or "").strip()[:1500]
    genre = str(b.get("genre") or "").strip()[:60]
    text = ("Создай браузерную игру. " + (f"Идея: {idea}. " if idea else "Придумай оригинальную увлекательную игру сам. ") +
            (f"Жанр: {genre}. " if genre else "") + "Доведи её до играбельного состояния и проверь.")
    state.AP["oneoff"] = True
    state.AP["publish"] = bool(b.get("publish"))
    r, code = api_chat({"message": text})
    if code != 200:
        state.AP["oneoff"] = state.AP["publish"] = False
    else:
        r["autopilot"] = autopilot.enabled()
    return r, code


def api_compact(b):
    if state.BUSY:
        return {"error": "Сначала останови агента."}, 409
    if not state.ACTIVE and config.profiles():
        state.ACTIVE = config.choose_profile("")
    if not context.compact_history(context.ctx_budget(state.ACTIVE), force=True):
        return {"error": "Чат ещё короткий — сжимать нечего."}, 400
    persist.save_chat()
    events.emit(context.ctx_event())
    return {"ok": True}, 200


def api_ctx_set(b):
    if "token_budget" in b:
        try:
            budget = int(b.get("token_budget"))
        except (TypeError, ValueError):
            return {"error": "Бюджет контекста должен быть числом от 100 до 1000000."}, 400
        if not 100 <= budget <= 1000000:
            return {"error": "Бюджет контекста должен быть от 100 до 1000000."}, 400
        state.CFG["token_budget"] = budget
    if "compact_threshold" in b:
        try:
            threshold = float(b.get("compact_threshold"))
        except (TypeError, ValueError):
            return {"error": "Порог сжатия должен быть от 0.5 до 0.95."}, 400
        if not 0.5 <= threshold <= 0.95:
            return {"error": "Порог сжатия должен быть от 0.5 до 0.95."}, 400
        state.CFG["compact_threshold"] = threshold
    for name in ("local", "cloud"):
        prof = config.profiles().get(name)
        if not prof:
            continue
        v = str(b.get(name, "")).strip()
        if v.isdigit() and 2000 <= int(v) <= 2_000_000:
            prof["ctx"] = int(v)
        elif v == "":
            prof.pop("ctx", None)
    config.save_cfg()
    events.emit(context.ctx_event())
    return {"ok": True}, 200


def api_models(b):
    name = str(b.get("profile") or "")
    prof = config.profiles().get(name)
    if not prof:
        return {"models": [], "error": f"Профиль «{name or '?'}» не подключён. Подключи модель в настройках."}, 404
    try:
        return {"models": providers.list_models(prof["base_url"], prof.get("api_key", "local"), timeout=8)}, 200
    except Exception as e:
        log.exception("не удалось получить список моделей профиля %s", name)
        hint = ("Проверь, что локальный сервер запущен и доступен."
                if prof.get("local") else "Проверь интернет, адрес API и доступность сервиса.")
        return {"models": [], "error": f"Не удалось получить список моделей. {hint} "
                         f"Подробность: {type(e).__name__}: {e}"}, 502


def api_model(b):
    prof = config.profiles().get(b.get("profile"))
    m = (b.get("model") or "").strip()
    if prof and m:
        prof["model"] = m
        config.save_cfg()
    return {"ok": True}, 200


def api_mode(b):
    m = b.get("mode")
    if (m == "auto" and len(config.profiles()) > 1) or m in config.profiles():
        state.CFG["mode"] = m
        config.save_cfg()
        events.emit({"type": "mode", "value": m})
    return {"ok": True}, 200


def api_reset(b):
    if state.BUSY:
        return {"error": "Сначала останови агента."}, 409
    persist.reset_chat()
    persist.save_chat()
    events.emit(events.snapshot())
    return {"ok": True}, 200


def api_workspace(b):
    if state.BUSY:
        return {"error": "Сначала останови агента."}, 409
    p = pathlib.Path(str(b.get("path", "")).strip().strip('"')).expanduser()
    if not p.is_dir():
        return {"error": "Такой папки нет."}, 400
    persist.save_chat()
    state.WS = p.resolve()
    state.CFG["workspace"] = str(state.WS)
    config.add_recent(state.WS)
    persist.load_chat()
    events.emit(events.snapshot())
    return {"ok": True}, 200


def api_pick(b):
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        p = filedialog.askdirectory(initialdir=str(state.WS), title="Выбери рабочую папку")
        root.destroy()
        return {"path": p or ""}, 200
    except Exception:
        return {"error": "no_tk"}, 200


def api_open(b):
    try:
        p = util.safe(b.get("path") or ".")
        if p.is_file() and p.suffix.lower() in util.BAD_OPEN:
            return {"error": "Такие файлы не открываю автоматически."}, 400
        if os.name == "nt":
            os.startfile(str(p))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])
        return {"ok": True}, 200
    except Exception as e:
        return {"error": str(e)}, 400
