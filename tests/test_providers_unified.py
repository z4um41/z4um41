"""Multi-provider model adapter tests: request formatting, canonical normalization, and fail-loud behavior."""
import asyncio
import json
import httpx
import pytest

from apis.model import app as model_app, providers
from apis.model.providers import ProviderError


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_openai_anthropic_google_openrouter_and_local_chat():
    seen = []

    def handler(request: httpx.Request):
        seen.append((str(request.url), dict(request.headers), json.loads(request.content)))
        url = str(request.url)
        if url.startswith("https://api.openai.com/"):
            return httpx.Response(200, json={
                "id": "oai-1",
                "choices": [{"message": {"role": "assistant", "content": "hi from openai"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4},
            })
        if url.startswith("https://api.anthropic.com/"):
            return httpx.Response(200, json={
                "id": "ant-1",
                "content": [
                    {"type": "text", "text": "checking"},
                    {"type": "tool_use", "id": "tu_1", "name": "search_memory", "input": {"query": "x"}},
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 15, "output_tokens": 9},
            })
        if url.startswith("https://generativelanguage.googleapis.com/"):
            return httpx.Response(200, json={
                "responseId": "gem-1",
                "candidates": [{
                    "content": {"parts": [{"text": "gemini answer"}]},
                    "finishReason": "STOP",
                }],
                "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3},
            })
        if url.startswith("https://openrouter.ai/"):
            return httpx.Response(200, json={
                "id": "or-1",
                "choices": [{"message": {"role": "assistant", "content": "or reply"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            })
        if url.startswith("http://ollama:11434/"):
            return httpx.Response(200, json={
                "id": "loc-1",
                "choices": [{"message": {"role": "assistant", "content": "local reply"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 5},
            })
        raise AssertionError(url)

    keys = {"openai": "sk-oai", "anthropic": "sk-ant", "google": "goog-key", "openrouter": "sk-or"}
    req = {
        "messages": [{"role": "system", "content": "sys facts"}, {"role": "user", "content": "hello"}],
        "tools": [{"type": "function", "function": {"name": "search_memory", "description": "search", "parameters": {"type": "object", "properties": {}}}}],
        "max_tokens": 64,
    }

    async def run():
        async with _client(handler) as http:
            o = await providers.call(http, keys, "openai/openai/gpt-4o-mini", req, 10)
            assert o.body["choices"][0]["message"]["content"] == "hi from openai"

            a = await providers.call(http, keys, "anthropic/anthropic/claude-sonnet-4-5", req, 10)
            assert a.body["choices"][0]["finish_reason"] == "tool_calls"
            assert a.body["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "search_memory"
            assert a.body["usage"] == {"prompt_tokens": 15, "completion_tokens": 9}

            g = await providers.call(http, keys, "google/google/gemini-2.5-flash", req, 10)
            assert g.body["choices"][0]["message"]["content"] == "gemini answer"
            assert g.body["usage"] == {"prompt_tokens": 7, "completion_tokens": 3}

            r = await providers.call(http, keys, "openrouter/meta-llama/llama-3.3-70b", req, 10)
            assert r.body["choices"][0]["message"]["content"] == "or reply"

            l = await providers.call(http, keys, "local/qwen/qwen2.5-7b", req, 10)
            assert l.body["choices"][0]["message"]["content"] == "local reply"

    asyncio.run(run())
    assert seen[1][2]["system"] == "sys facts"
    assert seen[1][1]["x-api-key"] == "sk-ant"
    assert seen[2][1]["x-goog-api-key"] == "goog-key"


def test_missing_keys_and_http_errors_fail_loud_without_fallback():
    def handler(request: httpx.Request):
        return httpx.Response(503, text="upstream down")

    async def run():
        async with _client(handler) as http:
            with pytest.raises(ProviderError, match="no anthropic key"):
                await providers.call(http, {}, "anthropic/anthropic/claude-sonnet-4-5",
                                     {"messages": [{"role": "user", "content": "hi"}]}, 5)
            with pytest.raises(ProviderError, match="HTTP 503"):
                await providers.call(http, {"openai": "k"}, "openai/openai/gpt-4o-mini",
                                     {"messages": [{"role": "user", "content": "hi"}]}, 5)
            with pytest.raises(ProviderError, match="not wired"):
                await providers.call(http, {}, "unknown/p/m",
                                     {"messages": [{"role": "user", "content": "hi"}]}, 5)

    asyncio.run(run())


def test_audio_transcription_tts_and_realtime_session():
    def handler(request: httpx.Request):
        url = str(request.url)
        if url == "http://whisper:8770/v1/audio/transcriptions":
            return httpx.Response(200, json={"text": "local transcript", "duration": 1.2})
        if url == "http://piper:8771/v1/audio/speech":
            return httpx.Response(200, content=b"LOCALAUDIO")
        if url == "https://api.openai.com/v1/realtime/sessions":
            return httpx.Response(200, json={"client_secret": {"value": "ek_test"}})
        raise AssertionError(url)

    async def run():
        async with _client(handler) as http:
            tr = await providers.transcribe(http, {}, "local/whisper/base", b"wav", "audio/wav", "en", None, 10)
            assert tr.body["text"] == "local transcript"
            sp = await providers.synthesize_speech(http, {}, "local/piper/en_US", "hello", "default", 10)
            assert sp.body["data"] == b"LOCALAUDIO"
            rt = await providers.mint_realtime_session(http, {"openai": "sk"}, "openai/openai/gpt-4o-realtime", "alloy", 10)
            assert rt.body["client_secret"]["value"] == "ek_test"

    asyncio.run(run())


def test_read_provider_keys_from_credentials_dir_and_env(tmp_path, monkeypatch):
    (tmp_path / "anthropic").write_text("file-ant\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("ZAUM_KEY_GOOGLE", "env-goog")
    keys = model_app.read_provider_keys()
    assert keys["anthropic"] == "file-ant"
    assert keys["google"] == "env-goog"
