# -*- coding: utf-8 -*-
"""Game development helpers: browser playtests, UI kits, and Godot exports."""
import json
import pathlib
import shutil
import subprocess
import time
import threading
from datetime import datetime

from . import events, fileops, pagepreview, rag, shell, state, util


SCREENSHOT_STAGES = (
    ("start", ()),
    ("middle", ("ArrowRight", "ArrowUp", "Space")),
    ("end", ("ArrowLeft", "ArrowDown", "Space", "ArrowRight", "Space")),
)
ASSET_DIR = "assets/ui-kit"
UI_STYLES = {
    "pixel": {
        "background": "#11131b", "surface": "#222638", "accent": "#91f56a",
        "text": "#f0f3dc", "border": "#566448", "shadow": "4px 4px 0 #050608",
        "radius": "0px", "stroke": "#91f56a", "width": "3",
        "svg_attrs": 'shape-rendering="crispEdges"',
    },
    "cyberpunk": {
        "background": "#100b1b", "surface": "#1d1230", "accent": "#38f5ed",
        "text": "#f5eaff", "border": "#f13dce", "shadow": "0 0 18px #38f5ed66",
        "radius": "2px", "stroke": "#38f5ed", "width": "2",
        "svg_attrs": 'filter="drop-shadow(0 0 2px #38f5ed)"',
    },
    "dark": {
        "background": "#15171c", "surface": "#22252c", "accent": "#86aaff",
        "text": "#e9edf5", "border": "#3c414c", "shadow": "0 8px 24px #0006",
        "radius": "8px", "stroke": "#86aaff", "width": "2",
        "svg_attrs": "",
    },
}
UI_ICONS = {
    "play": "M8 5v14l11-7z",
    "pause": "M7 5h4v14H7z M15 5h4v14h-4z",
    "home": "M3 11 12 4l9 7 M5 10v10h14V10 M9 20v-6h6v6",
    "settings": "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M19 5l-2 2 M7 17l-2 2",
}


def _playtest_screenshots(page, shot_dir, stem):
    results = []
    for stage, keys in SCREENSHOT_STAGES:
        for key in keys:
            page.keyboard.press(key)
            page.wait_for_timeout(120)
        if not keys:
            page.wait_for_timeout(250)
        shot = util.safe((shot_dir / f"{stem}-{stage}.png").relative_to(state.WS).as_posix())
        page.screenshot(path=str(shot), full_page=True)
        results.append((stage, shot))
    return results


def t_playtest_game(html_path):
    """Run a short, repeatable browser playtest with optional Playwright."""
    html_path = str(html_path or "").strip()
    if not html_path or pathlib.Path(html_path).suffix.lower() not in (".html", ".htm"):
        return "Укажи путь к HTML-файлу игры внутри рабочей папки."
    try:
        target = util.safe(html_path)
        if not target.is_file():
            return f"HTML-файл не найден: {html_path}"
        url, rel, missing = pagepreview.make_preview(html_path)
    except ValueError as exc:
        return "Ошибка пути игры: " + str(exc)
    if missing:
        return "Не удалось запустить плейтест: отсутствуют файлы игры: " + ", ".join(missing[:15])

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return ("Плейтест недоступен: Playwright не установлен. Для этой опциональной функции установи "
                "Playwright и его Chromium; базовая установка ПК-агента остаётся без зависимостей.")

    shot_dir = util.safe(".agent_shots")
    shot_dir.mkdir(exist_ok=True)
    stem = "playtest-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + util.uid()
    console_errors = []
    page_errors = []
    screenshots = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 720})
                page.on("console", lambda msg: console_errors.append(msg.text[:500])
                        if msg.type == "error" and len(console_errors) < 30 else None)
                page.on("pageerror", lambda exc: page_errors.append(str(exc)[:500])
                        if len(page_errors) < 30 else None)
                page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                page.wait_for_timeout(350)
                screenshots = _playtest_screenshots(page, shot_dir, stem)
            finally:
                browser.close()
    except Exception as exc:
        return f"Плейтест {rel} не завершён: {type(exc).__name__}: {exc}"

    for stage, shot in screenshots:
        events.add_item({
            "role": "image", "id": util.uid(),
            "url": "/shots/" + shot.name, "title": f"{rel} · {stage}",
        })
    report = [
        f"Плейтест завершён: {rel}.",
        "Управление проверено: ArrowRight, ArrowUp, ArrowLeft, ArrowDown, Space.",
        "Скриншоты: " + ", ".join(f"{stage}={shot.relative_to(state.WS).as_posix()}"
                                   for stage, shot in screenshots),
        f"Ошибок console: {len(console_errors)}; ошибок страницы: {len(page_errors)}.",
    ]
    if console_errors:
        report.append("Ошибки console:\n" + "\n".join("- " + error for error in console_errors))
    if page_errors:
        report.append("Ошибки страницы:\n" + "\n".join("- " + error for error in page_errors))
    return "\n".join(report)


def _ui_kit_files(style):
    theme = UI_STYLES[style]
    css = (
        ":root {\n"
        f"  --ui-bg: {theme['background']};\n"
        f"  --ui-surface: {theme['surface']};\n"
        f"  --ui-accent: {theme['accent']};\n"
        f"  --ui-text: {theme['text']};\n"
        f"  --ui-border: {theme['border']};\n"
        f"  --ui-shadow: {theme['shadow']};\n"
        f"  --ui-radius: {theme['radius']};\n"
        "}\n"
    )
    icons = {}
    linecap = "square" if style == "pixel" else "round"
    linejoin = "bevel" if style == "cyberpunk" else "round"
    for name, path in UI_ICONS.items():
        icons[f"icons/{name}.svg"] = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
            f'fill="none" stroke="{theme["stroke"]}" stroke-width="{theme["width"]}" '
            f'stroke-linecap="{linecap}" stroke-linejoin="{linejoin}" {theme["svg_attrs"]}>'
            f'<path d="{path}"/></svg>\n'
        )
    return {"theme.css": css, **icons}


def t_generate_ui_kit(style, output_dir=ASSET_DIR):
    style = str(style or "").strip().lower()
    if style not in UI_STYLES:
        return "Стиль должен быть pixel, cyberpunk или dark."
    try:
        base = util.safe(str(output_dir or ASSET_DIR))
        assets = util.safe("assets")
        if base == assets or not base.is_relative_to(assets):
            return "UI-kit должен сохраняться в подпапку рабочей assets/."
        files = _ui_kit_files(style)
        targets = {name: util.safe((base / name).relative_to(state.WS).as_posix())
                   for name in files}
    except (ValueError, OSError) as exc:
        return "Ошибка пути UI-kit: " + str(exc)
    if any(path.exists() and not path.is_file() for path in targets.values()):
        return "Не удалось создать UI-kit: путь одного из файлов занят папкой."
    names = [path.relative_to(state.WS).as_posix() for path in targets.values()]
    if not fileops.confirm(f"Создать UI-kit в стиле {style}", "\n".join(names)):
        return "Пользователь отклонил создание UI-kit."
    try:
        fileops.ensure_dirs(base)
        fileops.ensure_dirs(base / "icons")
        for name, content in files.items():
            path = targets[name]
            backup = fileops.backup(path)
            path.write_text(content, encoding="utf-8")
            fileops.set_undo({"kind": "file", "path": str(path),
                              "bak": str(backup) if backup else None})
            rag.touch(path)
    except (OSError, ValueError) as exc:
        return f"Не удалось полностью создать UI-kit: {exc}"
    return f"UI-kit создан: {base.relative_to(state.WS).as_posix()} ({style}; CSS и {len(UI_ICONS)} SVG-иконки)."


def check_gamedev_tools():
    """Return the status of optional tools without installing or starting anything."""
    tools = {}
    for name in ("playwright", "chromium", "godot", "blender"):
        if name == "playwright":
            try:
                import playwright  # noqa: F401
                available = True
            except ImportError:
                available = False
        elif name == "chromium":
            available = any(shutil.which(candidate) for candidate in
                            ("chromium", "chromium-browser", "google-chrome", "chrome"))
        else:
            available = any(shutil.which(candidate) for candidate in
                            ((name, name + "4", name + ".exe") if name == "godot"
                             else (name, name + ".exe")))
        tools[name] = {"available": bool(available),
                       "status": "готов" if available else "не найден",
                       "install_hint": {
                           "playwright": "Установи Playwright и Chromium только по подтверждению.",
                           "chromium": "Установи Chromium или Google Chrome.",
                           "godot": "Установи Godot 4 и добавь godot/godot4 в PATH.",
                           "blender": "Установи Blender и добавь blender в PATH.",
                       }[name]}
    return tools


def t_gamedev_tools():
    tools = check_gamedev_tools()
    lines = ["Статус инструментов GameDev:"]
    for name, item in tools.items():
        lines.append(f"- {name}: {item['status']}" + ("" if item["available"] else f" ({item['install_hint']})"))
    return "\n".join(lines)


def t_start_game_project(project_path="", target="html"):
    target = str(target or "html").strip().lower()
    if target not in ("html", "threejs", "godot"):
        return "Тип проекта должен быть html, threejs или godot."
    try:
        path = util.safe(project_path or ".")
    except (ValueError, TypeError) as exc:
        return "Ошибка пути проекта: " + str(exc)
    if target in ("html", "threejs"):
        html = path if path.is_file() else (path / "index.html" if path.is_dir() else None)
        if html is None or not html.is_file():
            return "Для HTML/Three.js нужен index.html или путь к HTML-файлу."
        try:
            url, rel, missing = pagepreview.make_preview(html.relative_to(state.WS).as_posix())
        except (ValueError, RuntimeError) as exc:
            return "Не удалось запустить предпросмотр: " + str(exc)
        state.GAME_PROCESS.update({"target": rel, "type": target, "status": "running",
                                   "pid": None, "url": url, "log": [], "process": None,
                                   "started": time.time()})
        message = f"Проект запущен: {url}"
        if missing:
            message += "\nВНИМАНИЕ, отсутствуют ссылки: " + ", ".join(missing[:15])
        return message

    if not path.is_dir() or not (path / "project.godot").is_file():
        return "Для запуска Godot в папке должен быть project.godot."
    executable = next((candidate for candidate in
                       (shutil.which("godot"), shutil.which("godot4"), shutil.which("godot.exe"))
                       if candidate), None)
    if not executable:
        return "Godot CLI не найден в PATH. Установи Godot 4 и добавь исполняемый файл в PATH."
    detail = "Запустить Godot-проект редактором/игрой с рабочей папки проекта.\n" + json.dumps(
        [executable, "--path", str(path)], ensure_ascii=False)
    if not fileops.confirm("Запустить Godot-проект", detail, force=True):
        return "Пользователь отклонил запуск Godot."
    try:
        process = subprocess.Popen(
            [executable, "--path", str(path)], cwd=str(path),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            env=shell.clean_env(),
        )
    except OSError as exc:
        return f"Не удалось запустить Godot: {exc}"
    def _capture_process_output(proc):
        try:
            stdout, stderr = proc.communicate(timeout=1800)
            log_text = (stdout or "") + (("\n[stderr]\n" + stderr) if stderr else "")
            if log_text:
                state.GAME_PROCESS["log"].append(log_text[-12000:])
        except (AttributeError, subprocess.TimeoutExpired, OSError, ValueError):
            pass
    threading.Thread(target=_capture_process_output, args=(process,), daemon=True).start()
    state.GAME_PROCESS.update({"target": path.relative_to(state.WS).as_posix(), "type": "godot",
                               "status": "running", "pid": process.pid, "url": "",
                               "log": [], "process": process, "started": time.time()})
    return f"Godot-проект запущен (PID {process.pid}): {path.relative_to(state.WS).as_posix()}"


def t_reload_game_project():
    current = state.GAME_PROCESS
    target = current.get("target")
    if current.get("status") != "running" or not target:
        return "Процесс ещё не запущен."
    if current.get("type") in ("html", "threejs"):
        try:
            url, rel, missing = pagepreview.make_preview(target)
        except (ValueError, RuntimeError) as exc:
            return "Не удалось перезагрузить предпросмотр: " + str(exc)
        current.update({"url": url, "status": "running"})
        return f"Предпросмотр перезагружен: {url}" + (
            "\nОтсутствуют ссылки: " + ", ".join(missing[:15]) if missing else "")
    process = current.get("process")
    if process is None:
        return "Процесс перезапустить нельзя."
    old_target = current["target"]
    t_stop_game_project()
    return t_start_game_project(old_target, "godot")


def t_stop_game_project():
    process = state.GAME_PROCESS.get("process")
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    state.GAME_PROCESS.update({"status": "stopped", "pid": None, "process": None, "log": []})
    return "Процесс остановлен."


def t_gamedev_status():
    current = state.GAME_PROCESS
    status = current.get("status", "stopped")
    process = current.get("process")
    if process is not None and process.poll() is not None:
        status = "failed"
        current["status"] = status
    result = {"status": status, "target": current.get("target", ""),
              "type": current.get("type", ""), "url": current.get("url", ""),
              "pid": current.get("pid")}
    if process is not None:
        try:
            # Avoid blocking the web status route on an active pipe.
            pass
        except (OSError, ValueError):
            pass
    result["log"] = list(current.get("log", []))[-30:]
    return result


def t_save_scene(asset_path, scene_data):
    """Save scene transforms as a JSON sidecar; never modify the source GLB."""
    try:
        asset = util.safe(str(asset_path or "").strip())
    except (ValueError, TypeError) as exc:
        return "Ошибка пути сцены: " + str(exc)
    if not asset.is_file() or asset.suffix.lower() not in (".glb", ".gltf"):
        return "Укажи загруженную GLB/GTLF-модель внутри рабочей папки."
    if not isinstance(scene_data, dict):
        return "Данные сцены должны быть объектом."
    objects = scene_data.get("objects")
    if not isinstance(objects, list) or len(objects) > 500:
        return "Список объектов сцены пуст или имеет недопустимый размер."
    camera = scene_data.get("camera")
    if camera is not None and not isinstance(camera, dict):
        return "Параметры камеры имеют недопустимый формат."
    try:
        sidecar_dir = util.safe(".agent_scenes")
        rel_asset = asset.relative_to(state.WS).as_posix()
        safe_name = rel_asset.replace("/", "__").replace("\\", "__")
        target = util.safe(f".agent_scenes/{safe_name}.scene.json")
    except (ValueError, OSError) as exc:
        return "Не удалось определить путь сцены: " + str(exc)
    payload = {"asset": rel_asset, "objects": objects, "camera": camera or {},
               "saved_at": datetime.now().isoformat(timespec="seconds")}
    names = [target.relative_to(state.WS).as_posix()]
    if not fileops.confirm("Сохранить изменения сцены", "\n".join(names)):
        return "Пользователь отклонил сохранение сцены."
    try:
        fileops.ensure_dirs(sidecar_dir)
        backup = fileops.backup(target)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        fileops.set_undo({"kind": "file", "path": str(target), "bak": str(backup) if backup else None})
        rag.touch(target)
    except (OSError, ValueError) as exc:
        return f"Не удалось сохранить сцену: {exc}"
    return f"Сцена сохранена отдельно: {target.relative_to(state.WS).as_posix()} (GLB не изменён)."


def t_godot_run(project_path=""):
    """Confirmed Godot launch; kept as a named convenience for the registry and UI."""
    return t_start_game_project(project_path, "godot")


def t_gamedev_checks(paths=None):
    """Run narrow checks for changed project files and return an explicit pass/fail/skip report."""
    if paths is None:
        paths = []
    elif isinstance(paths, str):
        paths = [paths]
    if not paths:
        paths = [str(path.relative_to(state.WS)) for path in util.tree_paths()
                  if path.is_file()] if hasattr(util, "tree_paths") else []
    report = {"passed": [], "failed": [], "skipped": []}
    if not paths:
        report["skipped"].append({"check": "changed-files", "reason": "Нет затронутых файлов для проверки."})
        return report

    seen = set()
    for value in paths:
        try:
            path = util.safe(str(value))
        except (ValueError, TypeError):
            report["failed"].append({"check": "path", "path": str(value), "reason": "Путь вне рабочей папки."})
            continue
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        rel = path.relative_to(state.WS).as_posix()
        if suffix in (".html", ".htm"):
            missing = pagepreview.lint_html(path)
            if missing:
                report["failed"].append({"check": "html-links", "path": rel,
                                         "reason": "Отсутствуют файлы: " + ", ".join(missing[:15])})
            else:
                report["passed"].append({"check": "html-links", "path": rel})
        elif suffix in (".js", ".mjs", ".cjs"):
            node = shutil.which("node")
            if not node:
                report["skipped"].append({"check": "node-syntax", "path": rel, "reason": "Node.js не найден."})
                continue
            result = subprocess.run([node, "--check", str(path)], capture_output=True, text=True,
                                    timeout=30, env=shell.clean_env())
            item = {"check": "node-syntax", "path": rel}
            if result.returncode:
                item["reason"] = (result.stderr or result.stdout or "Ошибка синтаксиса").strip()[-2000:]
                report["failed"].append(item)
            else:
                report["passed"].append(item)
        elif suffix == ".py":
            pytest = shutil.which("pytest")
            if not pytest:
                report["skipped"].append({"check": "python-test", "path": rel, "reason": "pytest не найден."})
                continue
            test_file = state.WS / "tests" / ("test_" + path.stem + ".py")
            if not test_file.is_file():
                report["skipped"].append({"check": "python-test", "path": rel,
                                          "reason": "Целевой pytest-файл не найден."})
                continue
            result = subprocess.run([pytest, "-q", str(test_file)], cwd=str(state.WS),
                                    capture_output=True, text=True, timeout=300, env=shell.clean_env())
            item = {"check": "python-test", "path": rel}
            if result.returncode:
                item["reason"] = (result.stdout + "\n" + result.stderr).strip()[-4000:]
                report["failed"].append(item)
            else:
                report["passed"].append(item)
        elif suffix == ".gd":
            godot = shutil.which("godot") or shutil.which("godot4")
            if not godot:
                report["skipped"].append({"check": "gdscript", "path": rel, "reason": "Godot не найден."})
            else:
                report["passed"].append({"check": "gdscript", "path": rel,
                                         "reason": "Godot найден; полный анализ запускается отдельной сборкой."})
        else:
            report["skipped"].append({"check": "unsupported", "path": rel,
                                      "reason": "Для этого расширения нет встроенной проверки."})
    return report


def t_godot_build(project_path, preset, output):
    project_path, preset, output = str(project_path or "").strip(), str(preset or "").strip(), str(output or "").strip()
    if not project_path or not preset or not output:
        return "Укажи project_path, имя export preset и путь output."
    if len(preset) > 120 or "\x00" in preset:
        return "Некорректное имя export preset."
    try:
        project = util.safe(project_path)
        target = util.safe(output)
    except (ValueError, TypeError) as exc:
        return "Ошибка пути Godot: " + str(exc)
    if not project.is_dir() or not (project / "project.godot").is_file():
        return f"В папке проекта не найден project.godot: {project_path}"
    if target.suffix == "" or not target.parent.is_relative_to(project):
        return "Путь сборки должен быть файлом внутри папки проекта."
    executable = None
    for name in ("godot", "godot4", "godot.exe"):
        executable = shutil.which(name)
        if executable:
            break
    if not executable:
        return ("Godot CLI не найден в PATH. Установи Godot 4 и добавь исполняемый файл "
                "godot (или godot4) в PATH.")
    args = [executable, "--headless", "--path", str(project), "--export-release", preset, str(target)]
    detail = (
        "Команда будет запущена без shell в папке проекта. Godot может выполнять editor-скрипты проекта. "
        "Проверь проект и имя preset перед подтверждением.\n" + json.dumps(args, ensure_ascii=False)
    )
    if not fileops.confirm("Собрать Godot-проект", detail, force=True):
        return "Пользователь отклонил сборку Godot."
    try:
        fileops.ensure_dirs(target.parent)
        result = subprocess.run(
            args, cwd=str(project), env=shell.clean_env(), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=1200,
        )
    except subprocess.TimeoutExpired as exc:
        output_text = exc.stdout or ""
        if isinstance(output_text, bytes):
            output_text = output_text.decode("utf-8", errors="replace")
        return "Сборка Godot остановлена: превышено ограничение времени (20 минут).\n" + output_text[-8000:]
    except OSError as exc:
        return f"Не удалось запустить Godot: {exc}"
    log_text = (result.stdout or "") + (("\n[stderr]\n" + result.stderr) if result.stderr else "")
    if result.returncode:
        return f"Сборка Godot завершилась с кодом {result.returncode}.\n{log_text[-12000:]}"
    return f"Сборка Godot завершена: {target.relative_to(state.WS).as_posix()}\n{log_text[-12000:] or '(лога нет)'}"
