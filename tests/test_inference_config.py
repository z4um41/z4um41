"""Tests for BYO inference provider registry and live model configuration."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from api.inference_config import list_inference_providers, load_model_config, save_model_config


def test_save_and_load_model_config_validates_explicitly(tmp_path: Path):
    saved = save_model_config(tmp_path, provider="openrouter", model="google/gemini-2.5-flash")
    assert saved["provider"] == "openrouter"
    assert saved["model"] == "google/gemini-2.5-flash"
    loaded = load_model_config(tmp_path)
    assert loaded["provider"] == "openrouter"
    assert loaded["model"] == "google/gemini-2.5-flash"

    with pytest.raises(ValueError, match="Unknown inference provider"):
        save_model_config(tmp_path, provider="nonexistent", model="x")
    with pytest.raises(ValueError, match="non-empty"):
        save_model_config(tmp_path, provider="openrouter", model="  ")


def test_list_inference_providers_never_leaks_keys(tmp_path: Path):
    save_model_config(tmp_path, provider="openrouter", model="deepseek/deepseek-chat")
    env = {"OPENROUTER_API_KEY": "sk-or-secret-value-never-show", "HUGGINGFACE_API_KEY": "hf_secret"}
    res = asyncio.run(list_inference_providers(None, memory_dir=tmp_path, env=env))
    serialized = str(res)
    assert "sk-or-secret-value-never-show" not in serialized
    assert "hf_secret" not in serialized

    by_id = {p["id"]: p for p in res["providers"]}
    assert by_id["openrouter"]["active"] is True
    assert by_id["openrouter"]["configured"] is True
    assert by_id["openrouter"]["key_source"] == "env"
    assert by_id["huggingface"]["configured"] is True
    assert by_id["anthropic"]["configured"] is False
    assert by_id["ollama"]["key_source"] == "local"
