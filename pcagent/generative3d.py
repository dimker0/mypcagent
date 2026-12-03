# -*- coding: utf-8 -*-
"""Text- and image-to-3D integrations using the standard library only."""
import base64
import json
import mimetypes
import os
import pathlib
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from . import events, fileops, state, util

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_MODEL_BYTES = 300 * 1024 * 1024
MODEL_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _json_request(url, token, body=None, authorization="Bearer", timeout=60, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request_headers = {"Authorization": f"{authorization} {token}", "Accept": "application/json"}
    if data is not None:
        request_headers["Content-Type"] = "application/json"
    request_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
            retry_after = response.headers.get("Retry-After")
    except urllib.error.HTTPError as exc:
        detail = exc.read(2000).decode("utf-8", "replace")
        raise RuntimeError(f"API вернул HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Не удалось связаться с API: {exc.reason}") from exc
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("API вернул некорректный JSON.") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("API вернул неожиданный формат ответа.")
    return parsed, retry_after


def _api_error(value):
    if isinstance(value, dict):
        value = value.get("message") or value.get("detail") or json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        value = json.dumps(value, ensure_ascii=False)
    text = " ".join(str(value or "неизвестная ошибка").split())
    return text[:500]


def _poll_meshy(task_id, token, timeout=900):
    endpoint = "https://api.meshy.ai/openapi/v2/tasks/" + urllib.parse.quote(task_id, safe="")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if state.CANCEL.is_set():
            raise state.Cancelled()
        task, retry_after = _json_request(endpoint, token)
        status = str(task.get("status", "")).upper()
        if status == "SUCCEEDED":
            return task.get("output")
        if status in ("FAILED", "CANCELED", "CANCELLED"):
            error = task.get("task_error") or task.get("error") or status
            raise RuntimeError(f"Генерация Meshy не выполнена: {_api_error(error)}")
        if status not in ("PENDING", "IN_PROGRESS", "QUEUED", "PROCESSING"):
            raise RuntimeError(f"Meshy вернул неизвестный статус: {status or 'пустой'}")
        progress = task.get("progress")
        events.emit({"type": "status", "text": f"Meshy: генерация модели… {progress}%" if progress is not None
                     else "Meshy создаёт 3D-модель…"})
        try:
            delay = min(max(int(retry_after or 5), 1), 30)
        except ValueError:
            delay = 5
        if state.CANCEL.wait(delay):
            raise state.Cancelled()
    raise RuntimeError("Meshy не закончил генерацию за 15 минут; задачу можно проверить позже в кабинете Meshy.")


def _poll_replicate(prediction, token, timeout=900):
    deadline = time.monotonic() + timeout
    current = prediction
    while time.monotonic() < deadline:
        if state.CANCEL.is_set():
            raise state.Cancelled()
        status = str(current.get("status", "")).lower()
        if status == "succeeded":
            return current.get("output")
        if status in ("failed", "canceled", "cancelled"):
            raise RuntimeError("Генерация Replicate не выполнена: " + _api_error(current.get("error") or status))
        get_url = (current.get("urls") or {}).get("get")
        if not isinstance(get_url, str) or not get_url.startswith("https://api.replicate.com/"):
            raise RuntimeError("Replicate вернул некорректный адрес задачи.")
        events.emit({"type": "status", "text": "Replicate: генерация 3D-модели…"})
        if state.CANCEL.wait(3):
            raise state.Cancelled()
        current, _ = _json_request(get_url, token, authorization="Token")
    raise RuntimeError("Replicate не закончил генерацию за 15 минут.")


def _find_model_url(value):
    if isinstance(value, str) and value.startswith("https://"):
        return value
    if isinstance(value, dict):
        for key in ("glb", "model_glb", "url", "model_url"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.startswith("https://"):
                return candidate
        for child in value.values():
            found = _find_model_url(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_model_url(child)
            if found:
                return found
    return None


def _download_glb(url):
    request = urllib.request.Request(url, headers={"User-Agent": "PC-Agent"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read(MAX_MODEL_BYTES + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"Не удалось скачать GLB-файл: {exc}") from exc
    if len(data) > MAX_MODEL_BYTES:
        raise RuntimeError("GLB-файл больше допустимого лимита 300 МБ.")
    if len(data) < 12 or data[:4] != b"glTF":
        raise RuntimeError("Сервис вернул файл, который не является GLB.")
    from . import model3d
    model3d._read_glb(data)
    return data


def _image_data(image_path):
    path = util.safe(image_path)
    if not path.is_file():
        raise ValueError(f"Изображение не найдено: {image_path}")
    if path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        raise ValueError("Для генерации 3D подойдут PNG, JPEG или WebP.")
    data = path.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Изображение превышает лимит 20 МБ.")
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    return path, "data:{};base64,{}".format(mime, base64.b64encode(data).decode("ascii"))


def _meshy(prompt, image_data, token):
    if image_data:
        endpoint = "https://api.meshy.ai/openapi/v2/image-to-3d"
        body = {"image_url": image_data, "ai_model": "meshy-7.1", "should_texture": True,
                "texture_model": "meshy-7", "target_formats": ["glb"]}
    else:
        endpoint = "https://api.meshy.ai/openapi/v2/text-to-3d"
        body = {"prompt": prompt, "ai_model": "meshy-7.1", "should_texture": True,
                "texture_model": "meshy-7"}
    task, _ = _json_request(endpoint, token, body)
    task_id = task.get("id") or task.get("result")
    if not isinstance(task_id, str) or not task_id:
        raise RuntimeError("Meshy не вернул идентификатор задачи.")
    return _find_model_url(_poll_meshy(task_id, token))


def _replicate(prompt, image_data, token, model):
    if not MODEL_RE.fullmatch(model):
        raise ValueError("Укажи Replicate model в формате владелец/модель в настройках.")
    owner, name = model.split("/", 1)
    endpoint = "https://api.replicate.com/v1/models/{}/{}/predictions".format(
        urllib.parse.quote(owner, safe=""), urllib.parse.quote(name, safe="")
    )
    inputs = {"prompt": prompt}
    if image_data:
        inputs["image"] = image_data
    prediction, _ = _json_request(
        endpoint, token, {"input": inputs}, authorization="Token", headers={"Prefer": "wait=60"}
    )
    output = prediction.get("output") if str(prediction.get("status", "")).lower() == "succeeded" else _poll_replicate(prediction, token)
    return _find_model_url(output)


def t_generate_3d_model(prompt="", image_path="", output="assets/model.glb"):
    prompt = str(prompt or "").strip()
    image_path = str(image_path or "").strip()
    output = str(output or "assets/model.glb")
    if len(prompt) > 800:
        return "Описание модели слишком длинное (максимум 800 символов)."
    if not prompt and not image_path:
        return "Опиши 3D-модель или укажи image_path с изображением."
    try:
        out = util.safe(output)
        source_image, image_data = _image_data(image_path) if image_path else (None, None)
    except (ValueError, OSError) as exc:
        return "Ошибка: " + str(exc)
    settings = state.CFG.get("creative_3d", {})
    provider = str(settings.get("provider") or "meshy").lower()
    if provider == "meshy":
        token = os.environ.get("MESHY_API_KEY") or settings.get("meshy_api_key", "")
    elif provider == "replicate":
        token = os.environ.get("REPLICATE_API_TOKEN") or settings.get("replicate_api_key", "")
    else:
        return "Неизвестный 3D-провайдер. Выбери Meshy или Replicate в настройках."
    if not token:
        return f"Не настроен API-ключ {provider.capitalize()}. Добавь его в «Дополнительные настройки»."
    if not fileops.confirm(
            f"Создать 3D-модель через {provider.capitalize()} и сохранить {out.relative_to(state.WS).as_posix()}",
            "Внешнему сервису будут отправлены описание модели"
            + (f" и изображение {source_image.relative_to(state.WS).as_posix()}" if source_image else "")
            + ". Генерация может расходовать кредиты API.",
            force=True):
        return "Пользователь отклонил отправку данных и генерацию."
    try:
        events.emit({"type": "status", "text": f"{provider.capitalize()}: отправляю запрос и ожидаю модель…"})
        if provider == "meshy":
            model_url = _meshy(prompt, image_data, token)
        else:
            model_url = _replicate(prompt, image_data, token, str(settings.get("replicate_model") or ""))
        if not model_url:
            raise RuntimeError("Сервис завершил задачу, но не вернул ссылку на GLB.")
        model_bytes = _download_glb(model_url)
        fileops.ensure_dirs(out.parent)
        backup = fileops.backup(out)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=str(out.parent), prefix=".agent_model_", delete=False) as temp:
                temp.write(model_bytes)
                temp_path = pathlib.Path(temp.name)
            os.replace(str(temp_path), str(out))
        finally:
            if temp_path:
                temp_path.unlink(missing_ok=True)
        fileops.set_undo({"kind": "file", "path": str(out), "bak": str(backup) if backup else None})
        return f"3D-модель создана: {out.relative_to(state.WS).as_posix()}\nРазмер: {len(model_bytes) // 1024} КБ, GLB"
    except state.Cancelled:
        raise
    except (RuntimeError, ValueError, OSError) as exc:
        return f"Не удалось создать 3D-модель: {exc}"
    finally:
        events.emit({"type": "status", "text": ""})
