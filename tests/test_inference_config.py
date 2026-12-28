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
    env = {"OPENROUTER_API_KEY": "sk-or-secret-value-never-show", "HUGGINGFACE_API_KEY": "hf_secret"}  # hygiene: allow synthetic test fixture
    res = asyncio.run(list_inference_providers(None, memory_dir=tmp_path, env=env))
    serialized = str(res)
    assert "sk-or-secret-value-never-show" not in serialized  # hygiene: allow synthetic test fixture
    assert "hf_secret" not in serialized

    by_id = {p["id"]: p for p in res["providers"]}
    assert by_id["openrouter"]["active"] is True
    assert by_id["openrouter"]["configured"] is True
    assert by_id["openrouter"]["key_source"] == "env"
    assert by_id["huggingface"]["configured"] is True
    assert by_id["anthropic"]["configured"] is False
    assert by_id["ollama"]["key_source"] == "local"
    assert by_id["vertex"]["key_source"] == "local"


def test_recommend_initial_inference_prefers_keyless_then_local_then_connected(tmp_path: Path):
    from api.inference_config import recommend_initial_inference

    empty = asyncio.run(list_inference_providers(None, memory_dir=tmp_path, env={}))
    rec_none = recommend_initial_inference(empty["providers"])
    assert rec_none["selected"] is None
    assert len(rec_none["suggestions"]) == 2
    assert any(t["model"] == "qwen2.5:7b" for t in rec_none["local_hardware_tiers"])

    rec_vertex = recommend_initial_inference(empty["providers"], vertex_project_set=True)
    assert rec_vertex["selected"]["provider"] == "vertex"

    rec_ollama = recommend_initial_inference(empty["providers"], ollama_reachable=True)
    assert rec_ollama["selected"]["provider"] == "ollama"

    with_or = asyncio.run(list_inference_providers(None, memory_dir=tmp_path, env={"OPENROUTER_API_KEY": "sk-or-x"}))
    rec_or = recommend_initial_inference(with_or["providers"])
    assert rec_or["selected"]["provider"] == "openrouter"


def test_face_brain_ollama_and_keyless_vertex(monkeypatch):
    import httpx
    from outsides.face.brain import PersonalFaceBrain

    seen_ollama: list[str] = []

    def ollama_handler(request: httpx.Request) -> httpx.Response:
        seen_ollama.append(str(request.url))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hi locally from Ollama."}}]})

    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.local:11434")
    b_local = PersonalFaceBrain(
        provider="ollama",
        model="qwen2.5:7b",
        transport=httpx.MockTransport(ollama_handler),
    )
    r_local = asyncio.run(b_local.respond("hello local"))
    assert r_local.provider == "ollama"
    assert r_local.text == "Hi locally from Ollama."
    assert seen_ollama[0] == "http://ollama.local:11434/v1/chat/completions"

    seen_vertex: list[str] = []

    def vertex_handler(request: httpx.Request) -> httpx.Response:
        seen_vertex.append(str(request.url))
        if "metadata.google.internal" in str(request.url):
            assert request.headers.get("Metadata-Flavor") == "Google"
            return httpx.Response(200, json={"access_token": "ephemeral-gcp-tok"})
        assert request.headers.get("Authorization") == "Bearer ephemeral-gcp-tok"
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Hi from keyless Vertex Gemini."}]}}]},
        )

    monkeypatch.setenv("VERTEX_PROJECT_ID", "demo-proj")
    b_vertex = PersonalFaceBrain(
        provider="vertex",
        model="gemini-2.5-flash",
        transport=httpx.MockTransport(vertex_handler),
    )
    r_vertex = asyncio.run(b_vertex.respond("hello vertex"))
    assert r_vertex.provider == "vertex"
    assert r_vertex.text == "Hi from keyless Vertex Gemini."
    assert any("metadata.google.internal" in u for u in seen_vertex)
    assert any("aiplatform.googleapis.com" in u for u in seen_vertex)
