# -*- coding: utf-8 -*-
"""Реестр инструментов: описания для модели и вызов по имени."""
import logging
import json
import time

from . import audit, browser, codeintel, docconv, docs, fileops, gamedev, generative3d, model3d, pixelart, gitops, mcp, pagepreview, planning, rag, shell, util, video, webtools

log = logging.getLogger(__name__)


def tool(name, desc, props, req):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": req}}}


S = {"type": "string"}


TOOLS = [
    tool("list_dir", "Показать содержимое папки", {"path": S}, []),
    tool("read_file", "Прочитать текстовый файл (можно диапазон строк)",
         {"path": S, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
    tool("write_file", "Создать или полностью перезаписать файл", {"path": S, "content": S}, ["path", "content"]),
    tool("edit_file", "Заменить точный фрагмент old на new в файле (old должен встречаться один раз)",
         {"path": S, "old": S, "new": S}, ["path", "old", "new"]),
    tool("make_dir", "Создать папку", {"path": S}, ["path"]),
    tool("move_file", "Переместить или переименовать файл/папку", {"src": S, "dst": S}, ["src", "dst"]),
    tool("delete_file", "Удалить файл/папку (в корзину агента)", {"path": S}, ["path"]),
    tool("search", "Поиск по тексту файлов (регулярное выражение)", {"pattern": S, "path": S}, ["pattern"]),
    tool("run_command", "Выполнить команду в терминале в рабочей папке", {"command": S}, ["command"]),
    tool("run_blender", "Запустить подтверждённый скрипт Blender.",
         {"script_code": S}, ["script_code"]),
    tool("playtest_game", "Открыть HTML-игру через опциональный Playwright, проверить управление и ошибки; сохранить три скриншота.",
         {"html_path": S}, ["html_path"]),
    tool("gamedev_tools", "Статус инструментов GameDev.", {}, []),
    tool("start_game_project", "Запустить HTML, Three.js или Godot-проект.",
         {"project_path": S, "target": {"type": "string", "enum": ["html", "threejs", "godot"]}}, []),
    tool("reload_game_project", "Перезагрузить запущенный проект.", {}, []),
    tool("stop_game_project", "Остановить запущенный проект.", {}, []),
    tool("gamedev_status", "Статус и журнал запущенного проекта.", {}, []),
    tool("gamedev_checks", "Проверить затронутые HTML, JavaScript, Python или GDScript-файлы.",
         {"paths": {"type": "array", "items": S}}, []),
    tool("save_gamedev_scene", "Сохранить изменения GLB-сцены в JSON-сайдкар, не изменяя исходный GLB.",
         {"asset": S, "scene": {"type": "object"}}, ["asset", "scene"]),
    tool("generate_ui_kit", "Создать CSS-тему и SVG-иконки в assets/ui-kit.",
         {"style": {"type": "string", "enum": ["pixel", "cyberpunk", "dark"]},
          "output_dir": S}, ["style"]),
    tool("godot_build", "Собрать Godot 4 export preset. Запуск проекта всегда требует подтверждения.",
         {"project_path": S, "preset": S, "output": S}, ["project_path", "preset", "output"]),
    tool("open_preview", "Показать пользователю html-страницу (сайт, игру) из рабочей папки в браузере; "
         "проверяет, что файлы, на которые она ссылается, существуют. Путь можно не указывать.", {"path": S}, []),
    tool("read_document", "Прочитать текст из Word (.docx), Excel (.xlsx), PowerPoint (.pptx) или PDF", {"path": S}, ["path"]),
    tool("create_docx", "Создать Word-документ. content — текст с разметкой: # Заголовок, ## Подзаголовок, - список, "
         "1. нумерация, **жирный**, таблицы в виде | a | b |. Чтобы изменить существующий документ, прочитай его "
         "read_document и создай заново.", {"path": S, "content": S}, ["path", "content"]),
    tool("create_xlsx", "Создать Excel-файл. sheets — объект {\"Имя листа\": [[ячейки первой строки], [вторая строка], ...]}; "
         "первая строка — заголовки; строка, начинающаяся с =, считается формулой.",
         {"path": S, "sheets": {"type": "object"}}, ["path", "sheets"]),
    tool("web_search", "Поиск в интернете. Возвращает заголовки, ссылки и описания", {"query": S}, ["query"]),
    tool("fetch_url", "Открыть веб-страницу по ссылке и получить её текст", {"url": S}, ["url"]),
    tool("check_page", "Автопроверка страницы: открывает html в скрытом браузере (Chrome/Edge), ловит ошибки "
         "JavaScript и пустой экран, проверяет ссылки на файлы. Путь можно не указывать.", {"path": S}, []),
    tool("screenshot_page", "Сделать скриншот страницы и показать его пользователю (если модель умеет видеть "
         "картинки — она тоже его увидит)", {"path": S}, []),
    tool("publish_project", "Опубликовать проект: отправить его в git-репозиторий публикации (например Amvera). "
         "Вызывай только если пользователь попросил опубликовать. Адрес задаёт пользователь в настройках.", {}, []),
    tool("preview_errors", "Получить ошибки JavaScript и загрузки ресурсов, пойманные на открытой странице предпросмотра",
         {}, []),
    tool("convert_doc", "Конвертировать документ: Markdown (.md), HTML (.html) или Word (.docx) в другой из этих форматов. "
         "Исходный файл не меняется; результат попадает в новый файл, его можно отменить кнопкой «Отменить». "
         "Для записи в Word нужна библиотека python-docx.", {"src": S, "dst": S}, ["src", "dst"]),
    tool("extract_text", "Извлечь текст из PDF (с номерами страниц), Word (.docx) или текстового файла. "
         "Для сканов PDF текста не будет — это честно сообщается.", {"path": S, "max_chars": {"type": "integer"}}, ["path"]),
    tool("read_3d", "Прочитать 3D-модель (.obj, .gltf, .glb): число вершин и полигонов, размер (bounding box), материалы",
         {"path": S}, ["path"]),
    tool("make_voxel", "Создать 3D-модель в .obj: kind=cube (куб, size), sphere (сфера, radius, segments), "
         "landscape (ландшафт из PNG-карты высот heightmap; светлее = выше, height_scale). Файл создаётся с подтверждением и откатом.",
         {"kind": S, "output": S, "size": {"type": "number"}, "radius": {"type": "number"}, "segments": {"type": "integer"},
          "heightmap": S, "height_scale": {"type": "number"}}, ["kind"]),
    tool("generate_3d_model", "Получить .glb через Meshy или Replicate.",
         {"prompt": S, "image_path": S, "output": S}, []),
    tool("create_pixel_art", "Локально создать PNG-спрайт или тайл.",
         {"prompt": S, "width": {"type": "integer"}, "height": {"type": "integer"}, "output": S,
          "kind": {"type": "string", "enum": ["auto", "sprite", "texture"]},
          "palette": {"type": "string", "enum": ["auto", "water", "fire", "grass", "stone", "pastel", "neon", "monochrome"]},
          "style": {"type": "string", "enum": ["classic", "outlined", "monochrome"]}},
         ["prompt"]),
    tool("search_project", "Поиск по смыслу и ключевым словам среди файлов проекта (индекс кода, текстов и документов). Возвращает самые "
         "подходящие фрагменты с путями и строками; удобно, когда не знаешь, в каком файле искать", {"query": S, "k": {"type": "integer"}}, ["query"]),
    tool("list_symbols", "Структура кода: классы, функции и методы с номерами строк (Python, JavaScript, TypeScript). path — файл или папка", {"path": S}, []),
    tool("find_symbol", "Найти определение функции, класса, метода или константы по имени (можно Класс.метод) вместе с фрагментом кода",
         {"name": S, "kind": S}, ["name"]),
    tool("find_references", "Найти все использования имени в проекте по структуре кода (строки и комментарии не считаются)", {"name": S}, ["name"]),
    tool("diagnostics", "Проверить код без запуска: синтаксис, неопределённые имена, неверные вызовы функций, неиспользуемые импорты (Python), "
         "баланс скобок (JS/TS), теги (HTML), CSS и JSON. path — файл или папка", {"path": S}, []),
    tool("edit_symbol", "Заменить целиком функцию, класс или метод по имени. Границы определяются по структуре кода, отступы сохраняются, "
         "правка, ломающая синтаксис, отклоняется. new_code — полный новый код определения", {"path": S, "symbol": S, "new_code": S}, ["path", "symbol", "new_code"]),
    tool("rename_symbol", "Переименовать идентификатор во всём проекте точно по структуре кода (строки и комментарии не трогает)",
         {"old": S, "new": S, "path": S, "force": {"type": "boolean"}}, ["old", "new"]),
    tool("replace_across_files", "Точно или с fuzzy-fallback заменить фрагменты в нескольких файлах с резервной копией и undo",
         {"replacements": {"type": "array", "items": {"type": "object",
          "properties": {"path": S, "old": S, "new": S}, "required": ["path", "old", "new"]}}},
         ["replacements"]),
    tool("list_media", "Показать фото, видео, музыку и текстовые файлы рабочей папки: размер кадра, длительность, есть ли звук",
         {"path": S}, []),
    tool("make_video", "Собрать видео (mp4) из файлов рабочей папки. scenes — список сцен: {\"file\": \"photo.jpg\" или \"clip.mp4\", "
         "\"duration\": секунды, \"start\": с какой секунды брать клип, \"text\": подпись на экране, \"voice\": текст для озвучки, "
         "\"effect\": zoom|pan|fit|cover|none, \"keep_audio\": true} или титульный кадр {\"title\": \"Текст\", \"duration\": 3, "
         "\"bg\": \"#14181f\"}. Если scenes не указать, ролик соберётся автоматически из всех фото и видео папки. "
         "format: auto|landscape|vertical|square (auto выбирает по файлам); quality: hd|draft; music: файл музыки; "
         "transition: fade|cut; voiceover: озвучить text каждой сцены; результат — mp4 (и .srt, если есть подписи).",
         {"output": S, "scenes": {"type": "array", "items": {"type": "object"}}, "format": S, "fps": {"type": "integer"},
          "quality": S, "music": S, "music_volume": {"type": "number"}, "transition": S, "srt": {"type": "boolean"},
          "voiceover": {"type": "boolean"}, "voice_lang": S, "voice_gender": S}, []),
    tool("make_voice", "Озвучить текст голосом в аудиофайл (для закадрового голоса, обычно достаточно voiceover в make_video)",
         {"text": S, "output": S, "lang": S, "gender": S}, ["text"]),
    tool("check_video", "Проверить готовый видеофайл: длительность, размер кадра, звук; показать контрольные кадры",
         {"path": S}, ["path"]),
]


def _build_impl():
    return {
        "list_dir": fileops.t_list_dir, "read_file": fileops.t_read_file, "write_file": fileops.t_write_file,
        "edit_file": fileops.t_edit_file, "make_dir": fileops.t_make_dir, "move_file": fileops.t_move_file,
        "delete_file": fileops.t_delete_file, "search": fileops.t_search, "run_command": shell.t_run_command,
        "run_blender": shell.t_run_blender,
        "playtest_game": gamedev.t_playtest_game, "generate_ui_kit": gamedev.t_generate_ui_kit,
        "gamedev_tools": gamedev.t_gamedev_tools, "start_game_project": gamedev.t_start_game_project,
        "reload_game_project": gamedev.t_reload_game_project, "stop_game_project": gamedev.t_stop_game_project,
        "gamedev_status": gamedev.t_gamedev_status,
        "gamedev_checks": gamedev.t_gamedev_checks,
        "save_gamedev_scene": gamedev.t_save_scene,
        "godot_build": gamedev.t_godot_build,
        "open_preview": pagepreview.t_open_preview, "preview_errors": pagepreview.t_preview_errors, "check_page": browser.t_check_page, "publish_project": gitops.t_publish_project,
        "screenshot_page": browser.t_screenshot_page,
        "propose_plan": planning.t_propose_plan, "read_document": docs.t_read_document, "create_docx": docs.t_create_docx,
        "create_xlsx": docs.t_create_xlsx, "web_search": webtools.t_web_search, "fetch_url": webtools.t_fetch_url,
        "read_3d": model3d.t_read_3d, "make_voxel": model3d.t_make_voxel,
        "generate_3d_model": generative3d.t_generate_3d_model, "create_pixel_art": pixelart.t_create_pixel_art,
        "convert_doc": docconv.t_convert_doc, "extract_text": docconv.t_extract_text,
        "search_project": rag.t_search_project, "list_symbols": codeintel.t_list_symbols, "find_symbol": codeintel.t_find_symbol, "find_references": codeintel.t_find_references,
        "diagnostics": codeintel.t_diagnostics, "edit_symbol": codeintel.t_edit_symbol, "rename_symbol": codeintel.t_rename_symbol,
        "replace_across_files": codeintel.t_replace_across_files,
        "list_media": video.t_list_media, "make_video": video.t_make_video, "make_voice": video.t_make_voice,
        "check_video": video.t_check_video,
    }


IMPL = util.Lazy(_build_impl)


def all_tools():
    """Встроенные инструменты и инструменты подключённых MCP-серверов."""
    return TOOLS + mcp.all_tool_defs()


def has_tool(name):
    return name in IMPL or mcp.owns(name)


def _call_mcp(name, args):
    server, tool_name, readonly, trusted = mcp.meta(name)
    if not (readonly or trusted):          # чужой код: пока пользователь не доверил сервер, каждый вызов подтверждается
        shown = json.dumps(args, ensure_ascii=False)[:800]
        if not fileops.confirm(f"Вызвать инструмент MCP «{server}»: {tool_name}", shown):
            return "Пользователь отклонил."
    return mcp.call(name, args)


def _call_tool(name, args):
    try:
        if mcp.owns(name):
            return _call_mcp(name, args)
        if name not in IMPL:
            return "Неизвестный инструмент: " + name
        return str(IMPL[name](**args))
    except TypeError as e:
        return "Неверные аргументы: " + str(e)
    except Exception as e:
        log.exception("ошибка инструмента %s", name)
        return f"Ошибка: {e}"


def call_tool(name, args):
    """Выполняет инструмент и записывает строку в аудит-лог (см. pcagent/audit.py)."""
    started = time.time()
    result = _call_tool(name, args)
    audit.record(name, args, result, started)
    return result
