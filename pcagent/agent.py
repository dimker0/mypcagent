# -*- coding: utf-8 -*-
"""Главный цикл агента: шаги модели, инструменты, обработка задания."""
import logging
import json
import pathlib
import urllib.error
import urllib.parse
import urllib.request

from . import autopilot, browser, config, context, events, gitops, llm, logsetup, persist, prompts, registry, state, textmode, util

log = logging.getLogger(__name__)


MAX_NUDGES = 3            # сколько раз за задание можно подтолкнуть модель продолжить
LOOP_LIMIT = 3            # столько одинаковых вызовов подряд считаются зацикливанием
DEFAULT_BUDGET = 300_000  # токенов на одно задание


def task_budget():
    try:
        return int(state.CFG.get("task_budget") or DEFAULT_BUDGET)
    except (TypeError, ValueError):
        return DEFAULT_BUDGET


def task_tokens():
    """Сколько токенов израсходовано с начала текущего задания (запросы, ответы, проверяющий проход, всё вместе)."""
    return state.USAGE["prompt"] + state.USAGE["completion"] - state.TASK["start"]


def check_budget():
    """Мягкий контекстный лимит больше не останавливает задачу."""
    context.manage_context()


def drop_incomplete_tail():
    """После аварийной остановки убираем вызов инструментов без результатов — иначе API откажет в следующем запросе."""
    for i in range(len(state.MESSAGES) - 1, 0, -1):
        m = state.MESSAGES[i]
        if m["role"] == "assistant" and m.get("tool_calls"):
            answered = sum(1 for x in state.MESSAGES[i + 1:] if x["role"] == "tool")
            if answered < len(m["tool_calls"]):
                del state.MESSAGES[i:]
            return


def is_loop(sig):
    """Запоминает вызов; True, если это третий одинаковый вызов подряд."""
    state.LOOP.append(sig)
    del state.LOOP[:-LOOP_LIMIT]
    return len(state.LOOP) == LOOP_LIMIT and len(set(state.LOOP)) == 1


def run_turn(max_steps=40):
    bad = used = nudges = 0
    for _ in range(max_steps):
        check_budget()
        msg = llm.chat_stream()
        state.MESSAGES.append(msg)
        check_budget()
        if not msg.get("tool_calls"):
            content = msg.get("content") or ""
            # модель остановилась, не сказав «готово»: подталкиваем на любом шаге, но не мешаем ей задать вопрос пользователю
            if (nudges < MAX_NUDGES and prompts.ACTION_RE.search(state.CURRENT_TASK[0]) and not prompts.DONE_RE.search(content)
                    and not content.rstrip().endswith("?")):
                nudges += 1
                instructions = prompts.INSTR_RE.search(content)
                if used == 0 and instructions and nudges >= 2 and textmode.tools_mode(state.ACTIVE) != "text":
                    state.ACTIVE["tools_mode"] = "text"
                    config.save_cfg()
                    events.add_item({"role": "note", "id": util.uid(),
                                     "text": "Модель пишет инструкции вместо действий — включаю текстовый режим инструментов."})
                    events.emit({"type": "engine", "label": config.engine_label()})
                nudge = prompts.NUDGE_CONTINUE if used else (prompts.NUDGE if instructions else prompts.NUDGE_START)
                state.MESSAGES.append({"role": "user", "content": nudge})
                continue
            return
        used += len(msg["tool_calls"])
        looped = False
        for tc in msg["tool_calls"]:
            if state.CANCEL.is_set():
                raise state.Cancelled()
            name = tc["function"]["name"]
            if looped:                                   # шаг прерван: остальным вызовам нужен ответ, но выполнять их не будем
                state.MESSAGES.append({"role": "tool", "tool_call_id": tc["id"], "content": "Не выполнено: шаг прерван из-за зацикливания."})
                continue
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = None
            sig = (name, json.dumps(args, sort_keys=True, ensure_ascii=False) if args is not None else tc["function"]["arguments"])
            if is_loop(sig):
                looped = True
                state.LOOP.clear()
                events.add_item({"role": "note", "id": util.uid(),
                                 "text": f"🔁 Агент {LOOP_LIMIT} раза подряд повторил «{name}» с теми же аргументами — прерываю шаг и прошу сменить подход."})
                state.MESSAGES.append({"role": "tool", "tool_call_id": tc["id"],
                                       "content": f"Не выполнено: тот же вызов {name} уже был {LOOP_LIMIT - 1} раза подряд."})
                continue
            if args is None or not registry.has_tool(name):
                bad += 1
                if bad >= 2 and state.ACTIVE.get("local") and "cloud" in config.profiles() and state.CFG.get("mode") == "auto":
                    state.ACTIVE = config.profiles()["cloud"]
                    events.emit({"type": "engine", "label": config.engine_label()})
                    events.add_item({"role": "note", "id": util.uid(),
                                     "text": "Локальная модель путается в инструментах — переключаюсь на облако."})
            item = {"role": "tool", "id": util.uid(), "name": name, "args": args or {}, "result": None}
            events.add_item(item)
            state.LAST_UNDO[0] = None
            result = registry.call_tool(name, args) if args is not None else "Ошибка: неверный JSON аргументов."
            rid = state.LAST_UNDO[0]
            if rid in state.UNDO:
                state.UNDO[rid]["item"] = item["id"]
            events.patch_item(item["id"], {"result": result[:4000], "undo": rid if rid in state.UNDO else None})
            state.MESSAGES.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
            events.emit({"type": "tree", "items": util.tree()})
        if looped:
            state.MESSAGES.append({"role": "user", "content": prompts.LOOP_STOP.format(n=LOOP_LIMIT, name=sig[0])})
        if state.PENDING_IMAGES:
            browser.add_image_messages()
        persist.save_chat()
    events.add_item({"role": "note", "id": util.uid(), "text": "Достигнут лимит шагов. Напиши «продолжай», если нужно."})


def run_task(text):
    oneoff, state.AP["oneoff"] = state.AP["oneoff"], False
    if state.CFG.get("autopilot") and not autopilot.enabled():       # выключатель: пока автопилот не проверен — не запускаем
        state.CFG["autopilot"] = False
        config.save_cfg()
        events.add_item({"role": "user", "id": util.uid(), "text": text})
        events.add_item({"role": "error", "id": util.uid(), "text": autopilot.DISABLED_TEXT + " Настройка «Автопилот для всех заданий» выключена, повтори задание."})
        state.AP["publish"] = False
        with state.LOCK:
            state.BUSY = False
        events.emit({"type": "busy", "value": False})
        return
    if oneoff and not autopilot.enabled():                          # кнопки «Создать игру/видео»: работаем в обычном режиме
        oneoff = False
        state.AP["publish"] = False
        events.add_item({"role": "note", "id": util.uid(),
                         "text": "ℹ Автопилот отключён: задание выполняется в обычном режиме (с подтверждениями и возможными вопросами)."})
    ap = oneoff
    state.TASK["start"] = state.USAGE["prompt"] + state.USAGE["completion"]
    state.LOOP.clear()
    state.AP["on"] = ap
    prev_auto, prev_plan = state.AUTO, state.PLAN
    if ap:
        state.AUTO, state.PLAN = True, False
        events.emit({"type": "auto", "value": True})
    events.add_item({"role": "user", "id": util.uid(), "text": text})
    state.CURRENT_TASK[0] = text
    state.TASK["id"] = util.uid()
    state.ACTIVE = config.choose_profile(text)
    state.MESSAGES[0] = {"role": "system", "content": prompts.system_prompt(text)}
    mark = len(state.MESSAGES)
    state.MESSAGES.append({"role": "user", "content": text})
    state.ACTIVE = config.choose_profile(text)
    events.emit({"type": "busy", "value": True, "engine": config.engine_label()})
    try:
        try:
            run_body(text)
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError:
            if state.ACTIVE.get("local") and "cloud" in config.profiles() and state.CFG.get("mode") == "auto":
                del state.MESSAGES[mark + 1:]
                state.ACTIVE = config.profiles()["cloud"]
                events.emit({"type": "engine", "label": config.engine_label()})
                events.add_item({"role": "note", "id": util.uid(), "text": "Локальный ИИ недоступен — продолжаю в облаке."})
                run_body(text)
            else:
                raise
    except state.BudgetExceeded:
        drop_incomplete_tail()          # сделанное сохраняем: файлы на диске, история остаётся
        events.add_item({"role": "error", "id": util.uid(), "text":
                         f"⛔ Остановлено: за это задание израсходовано ~{task_tokens():,} токенов при лимите {task_budget():,}. "
                         "Всё уже сделанное сохранено. Напиши «продолжай», если нужно, или уточни задачу. "
                         "Лимит меняется параметром task_budget в config.json.".replace(",", " ")})
    except state.Cancelled:
        del state.MESSAGES[mark:]
        events.add_item({"role": "note", "id": util.uid(), "text": "Остановлено."})
    except urllib.error.HTTPError as e:
        del state.MESSAGES[mark:]
        log.warning("модель вернула HTTP %s", e.code)
        events.add_item({"role": "error", "id": util.uid(), "text": llm.explain_http_error(e)})
    except urllib.error.URLError as e:
        del state.MESSAGES[mark:]
        log.warning("не удалось подключиться к модели: %s", e.reason)
        text = ("Не удаётся подключиться к локальному ИИ. Запущен ли Ollama / LM Studio и загружена ли модель?"
                if state.ACTIVE.get("local") else f"Нет соединения с сервером: {e.reason}")
        events.add_item({"role": "error", "id": util.uid(), "text": f"{text} Подробности: {logsetup.log_path()}"})
    except Exception as e:
        del state.MESSAGES[mark:]
        log.exception("ошибка при выполнении задания")
        events.add_item({"role": "error", "id": util.uid(), "text": f"Ошибка: {e}. Подробности: {logsetup.log_path()}"})
    finally:
        try:
            gitops.post_task(text)
        except Exception:
            log.info("пропущена ошибка, работа продолжается", exc_info=True)
        state.TASK["id"] = None
        if ap:
            state.AUTO, state.PLAN = prev_auto, prev_plan
            events.emit({"type": "auto", "value": state.AUTO})
        state.AP["on"] = False
        persist.save_chat()
        with state.LOCK:
            state.BUSY = False
        events.emit({"type": "busy", "value": False})
        events.emit({"type": "tree", "items": util.tree()})


def review_reviewer():
    """(профиль, пометка). По умолчанию — облачная модель; если её нет — та, что работала (с пометкой)."""
    choice = state.CFG.get("review_model") or state.DEFAULT_REVIEW_MODEL
    profs = config.profiles()
    if choice == "same":
        return state.ACTIVE, ""
    if choice in profs:
        return profs[choice], ""
    return state.ACTIVE, f"модель проверки «{choice}» не подключена — проверяет текущая"


def review_criteria():
    chosen = state.CFG.get("review_criteria")
    if chosen is None:
        chosen = state.DEFAULT_REVIEW_CRITERIA
    return [c for c in chosen if c in state.REVIEW_CRITERIA]


def review_pass(text):
    criteria = review_criteria()
    if not criteria:
        events.add_item({"role": "note", "id": util.uid(), "text": "Проверяющий проход пропущен: не выбраны критерии."})
        return
    files = []
    for pth in sorted(state.CHANGED):
        try:
            rel = pathlib.Path(pth).resolve().relative_to(state.WS).as_posix()
        except Exception:
            continue
        if not rel.startswith(".agent_"):
            files.append(rel)
    if not files:
        return
    prev = state.ACTIVE
    reviewer, note = review_reviewer()
    state.ACTIVE = reviewer
    events.emit({"type": "engine", "label": config.engine_label()})
    events.add_item({"role": "note", "id": util.uid(), "text": "🔎 Проверяющий проход: " + config.engine_label()
                     + " · " + ", ".join(state.REVIEW_CRITERIA[c].split(":")[0] for c in criteria)
                     + (" · " + note if note else "")})
    state.MESSAGES.append({"role": "user", "content": prompts.review_prompt(text.strip(), files, criteria)})
    try:
        run_turn()
    finally:
        state.ACTIVE = prev


def run_body(text):
    if state.AP["on"]:
        autopilot.autopilot_run(text)
    else:
        run_turn()
        if state.CFG.get("verify") and state.CHANGED and not state.CANCEL.is_set():
            review_pass(text)
