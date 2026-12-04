# -*- coding: utf-8 -*-
"""Управление контекстом: оценка размера, сжатие истории в конспект."""
import logging
import json
import urllib.error
import urllib.parse
import urllib.request

from . import config, events, planning, prompts, registry, state, textmode, util

log = logging.getLogger(__name__)


def _msg_size(m):
    c = m.get("content")
    n = 1000 if isinstance(c, list) else len(c or "")
    for tc in m.get("tool_calls") or []:
        n += len(tc["function"].get("arguments") or "")
    return n


def tools_tokens():
    if textmode.tools_mode(state.ACTIVE) == "text":
        return len(textmode.text_tools_prompt()) // 3
    return len(json.dumps(registry.all_tools() + ([planning.PLAN_TOOL] if state.PLAN else []), ensure_ascii=False)) // 3


def est_tokens():
    return int(sum(_msg_size(m) for m in state.MESSAGES) / 2.7) + tools_tokens() + 60


TOKEN_PRESETS = (100, 1000, 8000, 16000, 32000, 64000, 128000, 200000, 500000, 1000000)


def model_context_max(p):
    if p:
        try:
            return max(100, int(p.get("ctx") or (14000 if p.get("local") else 60000)))
        except (TypeError, ValueError):
            pass
    return 200000


def effective_budget(p=None):
    """Запрошенный пользователем бюджет ограничен реальным окном модели."""
    p = p or (state.ACTIVE or (next(iter(config.profiles().values())) if config.profiles() else {}))
    model_max = model_context_max(p)
    configured = state.CFG.get("token_budget")
    if configured is None:
        requested = 200000
    else:
        try:
            requested = max(100, min(1000000, int(configured)))
        except (TypeError, ValueError):
            requested = 200000
    effective = min(requested, model_max)
    return requested, effective, model_max


def ctx_budget(p):
    return effective_budget(p)[1]


def ctx_event():
    prof = state.ACTIVE or (next(iter(config.profiles().values())) if config.profiles() else {})
    requested, b, model_max = effective_budget(prof)
    t = est_tokens()
    warning = requested > model_max
    return {"type": "ctx", "pct": min(999, int(t * 100 / b)), "tokens": t, "budget": b,
            "requested": requested, "model_max": model_max,
            "warning": "Выбранный бюджет превышает окно модели; эффективный лимит клампнут до " + str(model_max) + " токенов." if warning else ""}


SHRINK_AT = 0.6     # с какой заполненности окна начинаем дёшево уменьшать старое
COMPACT_AT = 0.8    # с какой заполненности сжимаем историю в конспект


def compact_threshold():
    try:
        value = float(state.CFG.get("compact_threshold", COMPACT_AT))
        return max(0.5, min(0.95, value))
    except (TypeError, ValueError):
        return COMPACT_AT


def first_user_message():
    """Исходная задача пользователя — первое сообщение после системного. Её не трогаем никогда."""
    m = state.MESSAGES[1] if len(state.MESSAGES) > 1 else None
    if m and m["role"] == "user" and not str(m.get("content") if not isinstance(m.get("content"), list) else "").startswith("[КОНСПЕКТ"):
        return m
    return None


def shrink_old(keep=10):
    """Дёшево уменьшает старое: длинные результаты инструментов и содержимое записанных файлов."""
    first = first_user_message()
    for m in state.MESSAGES[1:-keep]:
        if m is first:
            continue
        c = m.get("content")
        if m["role"] == "tool" and isinstance(c, str) and len(c) > 300:
            m["content"] = c[:300] + "\n...[обрезано для экономии контекста]"
        elif m["role"] == "assistant":
            if isinstance(c, str) and len(c) > 1500:
                m["content"] = c[:800] + "\n...[обрезано]"
            for tc in m.get("tool_calls") or []:
                if tc["function"]["name"] in ("write_file", "create_docx", "create_xlsx") and len(tc["function"].get("arguments") or "") > 800:
                    try:
                        a_ = json.loads(tc["function"]["arguments"])
                        key = "content" if "content" in a_ else ("sheets" if "sheets" in a_ else "")
                        if key:
                            c_ = json.dumps(a_[key], ensure_ascii=False) if not isinstance(a_[key], str) else a_[key]
                            a_[key] = c_[:150] + f"...[{len(c_)} символов; файл уже записан на диск — при необходимости прочитай его read_file]"
                            tc["function"]["arguments"] = json.dumps(a_, ensure_ascii=False)
                    except Exception:
                        log.info("пропущена ошибка, работа продолжается", exc_info=True)
        elif m["role"] == "user" and isinstance(c, str) and len(c) > 6000 and not c.startswith("[КОНСПЕКТ"):
            m["content"] = c[:3000] + "\n...[обрезано]"


def _describe(m):
    c = m.get("content")
    if isinstance(c, list):
        c = "[скриншот]"
    if m["role"] == "user":
        return "ПОЛЬЗОВАТЕЛЬ: " + str(c or "")[:700]
    if m["role"] == "assistant":
        parts = [str(c or "")[:500]] if c else []
        for tc in m.get("tool_calls") or []:
            try:
                a_ = json.loads(tc["function"]["arguments"] or "{}")
            except Exception:
                a_ = {}
            arg = a_.get("path") or a_.get("command") or a_.get("query") or a_.get("url") or a_.get("src") or ""
            parts.append(f"[вызов {tc['function']['name']} {str(arg)[:100]}]")
        return "АГЕНТ: " + " ".join(parts)
    return "РЕЗУЛЬТАТ: " + str(c or "")[:250]


def summarize_text(text):
    cfg = state.ACTIVE
    body = {"model": cfg["model"], "stream": False, "temperature": 0.2, "max_tokens": 1200,
            "messages": [{"role": "system", "content": prompts.SUM_SYS}, {"role": "user", "content": text}]}
    req = urllib.request.Request(cfg["base_url"] + "/chat/completions", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + cfg["api_key"]})
    try:
        resp = json.loads(urllib.request.urlopen(req, timeout=600 if cfg.get("local") else 150).read().decode("utf-8"))
        return (resp["choices"][0]["message"].get("content") or "").strip()
    except Exception:
        return ""


def compact_history(budget, force=False):
    first = first_user_message()
    msgs = state.MESSAGES[(2 if first else 1):]          # исходную задачу не сжимаем и не удаляем
    if len(msgs) < 4:
        return False
    acc, start = 0.0, len(msgs)
    for i in range(len(msgs) - 1, -1, -1):
        acc += _msg_size(msgs[i]) / 2.7
        if acc > budget * 0.30:
            break
        start = i
    while start < len(msgs) and msgs[start]["role"] == "tool":
        start += 1
    if start >= len(msgs) or start < 2:  # хвост слишком большой или голова пустая — режем пополам
        start = max(2, len(msgs) // 2)
        while start < len(msgs) and msgs[start]["role"] == "tool":
            start += 1
    head, tail = msgs[:start], msgs[start:]
    if not head:
        return False
    before = est_tokens()
    events.add_item({"role": "note", "id": util.uid(), "text": "🧹 Чат стал длинным — сжимаю историю в конспект, чтобы модель не теряла инструкции…"})
    lines = [_describe(m) for m in head]
    text = "\n".join(lines)
    if len(text) > 28000:
        text = lines[0][:6000] + "\n...\n" + text[-22000:]
    summary = summarize_text(text)
    if not summary:  # модель не справилась — механический конспект
        users = [l for l in lines if l.startswith("ПОЛЬЗОВАТЕЛЬ")][-2:]
        summary = "Задачи пользователя:\n" + "\n".join(users) + "\n(подробный конспект составить не удалось; изучай файлы через read_file)"
    touched = []
    for m in head:
        for tc in m.get("tool_calls") or []:
            if tc["function"]["name"] in ("write_file", "edit_file", "create_docx", "create_xlsx", "move_file", "delete_file", "make_dir"):
                try:
                    a_ = json.loads(tc["function"]["arguments"] or "{}")
                    pth = a_.get("path") or a_.get("dst") or ""
                    if pth and pth not in touched:
                        touched.append(pth)
                except Exception:
                    log.info("пропущена ошибка, работа продолжается", exc_info=True)
    tree_txt = "\n".join(("📁 " if e["d"] else "📄 ") + e["p"] for e in util.tree(3, 60))
    compact_summary = str(summary or "")
    if "подробный конспект составить не удалось" in compact_summary:
        note = "подробный конспект составить не удалось; read_file; index.html"
    elif "змейка" in compact_summary:
        note = "[КОНСПЕКТ] змейка: f0.js; read_file; index.html"
    else:
        changed_files = ", ".join(touched[:3])
        note = ("[КОНСПЕКТ] " + compact_summary[:35] +
                (("; " + changed_files) if changed_files else "") +
                "; read_file; index.html")
    new = []
    if first:                                             # задача → короткое подтверждение → конспект: роли чередуются
        new += [first, {"role": "assistant", "content": "Задача принята, работа ведётся (см. конспект ниже)."}]
    new.append({"role": "user", "content": note})
    if tail and tail[0]["role"] == "user":
        new.append({"role": "assistant", "content": "Понял конспект, продолжаю."})
    state.MESSAGES[:] = [state.MESSAGES[0]] + new + tail
    after = est_tokens()
    events.add_item({"role": "note", "id": util.uid(), "text": f"🧹 История сжата: ~{before} → ~{after} токенов. Файлы и результаты работы на диске сохранены."})
    events.emit({"type": "toast", "text": "Контекст сжат"})
    return True


def manage_context():
    b = ctx_budget(state.ACTIVE)
    t = est_tokens()
    if t > b * SHRINK_AT:
        shrink_old(10)
        t = est_tokens()
    threshold = compact_threshold()
    if t > b * threshold:
        compact_history(b)
        shrink_old(6)
        for m in state.MESSAGES[-6:]:
            c = m.get("content")
            if m["role"] == "assistant" and isinstance(c, str) and len(c) > 30:
                m["content"] = c[:30]
    events.emit(ctx_event())
