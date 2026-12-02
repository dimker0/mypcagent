# -*- coding: utf-8 -*-
"""Опциональная интеграция LiteLLM поверх существующих провайдеров."""
import importlib.util


def is_available():
    return importlib.util.find_spec("litellm") is not None


def map_model(model, provider=""):
    model = str(model or "").strip()
    if not model:
        return ""
    if "/" in model or model.startswith(("openai/", "anthropic/", "gemini/", "ollama/", "azure/")):
        return model
    provider = provider.lower()
    if provider in ("openrouter", "open-router"):
        return "openrouter/" + model
    if provider in ("anthropic", "claude"):
        return "anthropic/" + model
    if provider in ("google", "gemini"):
        return "gemini/" + model
    if provider in ("ollama", "local"):
        return "ollama/" + model
    if provider in ("openai",):
        return "openai/" + model
    return model


def map_profile(profile):
    """Возвращает копию профиля с LiteLLM-моделью и метаданными fallback."""
    result = dict(profile or {})
    if not result:
        return result
    result["litellm_model"] = map_model(result.get("model"), result.get("provider", ""))
    result["original_model"] = result.get("model", "")
    result["gateway"] = "litellm" if is_available() else "native"
    if is_available():
        result["model"] = result["litellm_model"]
    return result
