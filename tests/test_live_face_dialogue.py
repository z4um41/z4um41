"""Tests for PersonalFaceBrain, persistent passive-graph memory, Whisper STT, and live ElevenLabs Face wiring."""
from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from outsides.face import (
    ElevenLabsVoicePipeline,
    PersonalFaceBrain,
    create_face_app,
    transcribe_audio_openai,
)


def _clear_provider_env(monkeypatch) -> None:
    for key in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "HUGGINGFACE_API_KEY",
        "ZAUM_FACE_MODEL",
        "ZAUM_FACE_MEMORY_DIR",
        "ZAUM_FACE_BRAIN",
        "ZAUM_VOICE_PIPELINE",
        "ELEVENLABS_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)


def test_rung0_deterministic_fast_path_skips_llm(monkeypatch, tmp_path):
    _clear_provider_env(monkeypatch)
    llm_calls: list[str] = []

    def fail_if_called(request: httpx.Request) -> httpx.Response:
        llm_calls.append(str(request.url))
        raise AssertionError(f"LLM should not be called for Rung 0 asks: {request.url}")

    brain = PersonalFaceBrain(
        memory_dir=tmp_path / "mem",
        openai_api_key="sk-test-rung0",
        transport=httpx.MockTransport(fail_if_called),
    )

    async def run():
        status_reply = await brain.respond("status")
        assert status_reply.rung == 0
        assert status_reply.provider == "rung0"
        assert "alive" in status_reply.text.lower()

        time_reply = await brain.respond("what time is it?")
        assert time_reply.rung == 0
        assert "UTC" in time_reply.text

        mem_empty = await brain.respond("what do you remember about me?")
        assert mem_empty.rung == 0
        assert "memory" in mem_empty.text.lower() or "saved facts" in mem_empty.text.lower()

    asyncio.run(run())
    assert llm_calls == []


def test_persistent_memory_and_passive_graph_recall_across_restarts(monkeypatch, tmp_path):
    _clear_provider_env(monkeypatch)
    mem_dir = tmp_path / "face_memory"
    captured_systems: list[str] = []

    def anthropic_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        raw_sys = body.get("system", "")
        sys_text = raw_sys if isinstance(raw_sys, str) else "\n".join(b.get("text", "") for b in raw_sys if isinstance(b, dict))
        captured_systems.append(sys_text)
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "Got it, I will keep that in mind."}]},
        )

    # First instance: store user facts + topic turn
    brain1 = PersonalFaceBrain(
        memory_dir=mem_dir,
        anthropic_api_key="sk-ant-test",
        transport=httpx.MockTransport(anthropic_handler),
    )

    async def phase1():
        r1 = await brain1.respond("My name is Sasha and I'm working on the Kyoto transit map.")
        assert r1.provider == "anthropic"
        assert r1.rung == 1
        assert any(f["kind"] == "name" and "Sasha" in f["value"] for f in brain1.facts)
        assert any(f["kind"] == "project" and "Kyoto transit map" in f["value"] for f in brain1.facts)

    asyncio.run(phase1())
    assert (mem_dir / "turns.jsonl").is_file()
    assert (mem_dir / "facts.json").is_file()

    # Second instance (simulating container restart): reloads turns, facts, and PassiveMemoryGraph
    brain2 = PersonalFaceBrain(
        memory_dir=mem_dir,
        anthropic_api_key="sk-ant-test",
        transport=httpx.MockTransport(anthropic_handler),
    )
    assert len(brain2.turns) == 2
    assert len(brain2.facts) >= 2

    async def phase2():
        # Rung 0 memory summary recalls persisted facts without an LLM call
        summary = await brain2.respond("what do you remember about me?")
        assert summary.rung == 0
        assert "Sasha" in summary.text
        assert "Kyoto transit map" in summary.text

        # Semantic query triggers PassiveMemoryGraph recall and injects context into system prompt
        followup = await brain2.respond("Any updates for the Kyoto transit map?")
        assert followup.provider == "anthropic"
        assert any("Kyoto transit map" in hit for hit in followup.recalled)

    asyncio.run(phase2())
    assert "Kyoto transit map" in captured_systems[-1]
    assert "Sasha" in captured_systems[-1]


def test_anthropic_openai_and_huggingface_providers(monkeypatch):
    _clear_provider_env(monkeypatch)
    seen: list[dict] = []

    def multi_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen.append({
            "url": str(request.url),
            "headers": dict(request.headers),
            "body": body,
        })
        if "api.anthropic.com" in str(request.url):
            return httpx.Response(200, json={"content": [{"type": "text", "text": "Reply from Anthropic."}]})
        if "api.openai.com" in str(request.url):
            return httpx.Response(200, json={"choices": [{"message": {"content": "Reply from OpenAI."}}]})
        if "router.huggingface.co" in str(request.url):
            return httpx.Response(200, json={"choices": [{"message": {"content": "Reply from HuggingFace."}}]})
        raise AssertionError(f"Unexpected URL: {request.url}")

    transport = httpx.MockTransport(multi_handler)

    async def run():
        b_ant = PersonalFaceBrain(anthropic_api_key="ant-key", model="claude-test", transport=transport)
        r_ant = await b_ant.respond("Tell me a short plan for today.")
        assert r_ant.text == "Reply from Anthropic."
        assert r_ant.provider == "anthropic"
        assert r_ant.model == "claude-test"

        b_oai = PersonalFaceBrain(openai_api_key="oai-key", model="gpt-test", transport=transport)
        r_oai = await b_oai.respond("Draft a quick grocery list.")
        assert r_oai.text == "Reply from OpenAI."
        assert r_oai.provider == "openai"
        assert r_oai.model == "gpt-test"

        b_hf = PersonalFaceBrain(huggingface_api_key="hf-key", model="qwen-test", transport=transport)
        r_hf = await b_hf.respond("Summarize our sprint goals.")
        assert r_hf.text == "Reply from HuggingFace."
        assert r_hf.provider == "huggingface"
        assert r_hf.model == "qwen-test"

    asyncio.run(run())

    assert len(seen) == 3
    assert seen[0]["url"] == "https://api.anthropic.com/v1/messages"
    assert seen[0]["headers"]["x-api-key"] == "ant-key"
    assert seen[0]["headers"]["anthropic-version"] == "2023-06-01"
    assert seen[1]["url"] == "https://api.openai.com/v1/chat/completions"
    assert seen[1]["headers"]["authorization"] == "Bearer oai-key"
    assert seen[2]["url"] == "https://router.huggingface.co/v1/chat/completions"
    assert seen[2]["headers"]["authorization"] == "Bearer hf-key"


def test_whisper_stt_transcription_and_missing_key(monkeypatch):
    _clear_provider_env(monkeypatch)
    requests_seen: list[httpx.Request] = []

    def whisper_handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        assert str(request.url) == "https://api.openai.com/v1/audio/transcriptions"
        assert request.headers["authorization"] == "Bearer oai-stt-key"
        raw = request.content.decode("latin1")
        assert "whisper-1" in raw
        assert "audio.m4a" in raw
        return httpx.Response(200, json={"text": "Remind me to buy coffee beans."})

    async def run():
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            await transcribe_audio_openai(b"RIFF-AUDIO", transport=httpx.MockTransport(whisper_handler))

        text = await transcribe_audio_openai(
            b"\x00\x01\x02M4A-BYTES",
            mime_type="audio/m4a",
            api_key="oai-stt-key",
            transport=httpx.MockTransport(whisper_handler),
        )
        assert text == "Remind me to buy coffee beans."

    asyncio.run(run())
    assert len(requests_seen) == 1


def test_elevenlabs_pipeline_with_brain_stt_and_create_face_app_auto(monkeypatch, tmp_path):
    _clear_provider_env(monkeypatch)
    tts_texts: list[str] = []

    def el_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        tts_texts.append(body["text"])
        return httpx.Response(200, content=b"MP3-LIVE-BYTES", headers={"content-type": "audio/mpeg"})

    def llm_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "Coffee beans added to your list."}}]})

    def stt_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "Remember that I need coffee beans."})

    brain = PersonalFaceBrain(
        memory_dir=tmp_path / "live_mem",
        openai_api_key="oai-live-key",
        transport=httpx.MockTransport(llm_handler),
    )
    pipe = ElevenLabsVoicePipeline(
        greeting="Hello, Zaum is ready.",
        api_key="el-live-key",
        transport=httpx.MockTransport(el_handler),
        brain=brain,
        stt_api_key="oai-live-key",
        stt_transport=httpx.MockTransport(stt_handler),
    )
    app = create_face_app(pipeline=pipe)
    assert app.state.brain is brain

    with TestClient(app) as tc:
        with tc.websocket_connect("/ws/voice") as ws:
            greeting = ws.receive_json()
            assert greeting["type"] == "greeting"
            assert base64.b64decode(greeting["audio_b64"]) == b"MP3-LIVE-BYTES"

            # Audio turn: Whisper STT -> PersonalFaceBrain -> ElevenLabs TTS
            ws.send_json({
                "type": "audio",
                "audio_b64": base64.b64encode(b"RAW-MIC-WAV").decode("ascii"),
                "mime_type": "audio/wav",
            })
            reply = ws.receive_json()
            assert reply["type"] == "reply"
            assert reply["user_text"] == "Remember that I need coffee beans."
            assert reply["text"] == "Coffee beans added to your list."
            assert base64.b64decode(reply["audio_b64"]) == b"MP3-LIVE-BYTES"

            # Rung 0 memory summary over WS
            ws.send_json({"type": "text", "text": "memory summary"})
            mem_reply = ws.receive_json()
            assert mem_reply["type"] == "reply"
            assert "coffee beans" in mem_reply["text"].lower()

    assert tts_texts[0] == "Hello, Zaum is ready."
    assert tts_texts[1] == "Coffee beans added to your list."

    # Verify ZAUM_FACE_BRAIN=auto wires brain automatically in create_face_app
    monkeypatch.setenv("ZAUM_VOICE_PIPELINE", "elevenlabs")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-auto-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ant-auto-key")
    monkeypatch.setenv("ZAUM_FACE_BRAIN", "auto")
    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path / "auto_mem"))

    auto_app = create_face_app()
    assert isinstance(auto_app.state.brain, PersonalFaceBrain)
    assert auto_app.state.brain.provider == "anthropic"
    assert auto_app.state.pipeline.brain is auto_app.state.brain


def test_contextual_opening_situational_awareness_and_resets(tmp_path):
    """Contextual WS mode skips canned greetings, injects situational awareness, and supports conversation vs full reset."""
    seen_systems: list[str] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sys_msg = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
        seen_systems.append(sys_msg)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "Welcome back — ready to pick up on your project."}}],
        })

    def el_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"MP3-OPENING", headers={"content-type": "audio/mpeg"})

    brain = PersonalFaceBrain(
        memory_dir=tmp_path / "ctx_mem",
        openai_api_key="oai-key",
        transport=httpx.MockTransport(llm_handler),
    )
    pipe = ElevenLabsVoicePipeline(
        api_key="el-key",
        transport=httpx.MockTransport(el_handler),
        brain=brain,
    )
    app = create_face_app(pipeline=pipe)

    with TestClient(app) as tc:
        with tc.websocket_connect("/ws/voice?mode=contextual") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready"
            assert ready["history"] == []
            assert "current_time_utc" in ready["situational_awareness"]

            # Fresh open develops contextual greeting via LLM (not canned)
            ws.send_json({"type": "open"})
            opening = ws.receive_json()
            assert opening["type"] == "opening"
            assert opening["silent"] is False
            assert "Welcome back" in opening["text"]
            assert any("Situational awareness:" in s for s in seen_systems)

            # Store a user fact in conversation
            ws.send_json({"type": "text", "text": "Remember that I prefer tea over coffee."})
            reply = ws.receive_json()
            assert reply["type"] == "reply"
            saved_facts = len(brain.facts)
            assert saved_facts >= 1

            # Quick reopen (<5 min) stays silent
            ws.send_json({"type": "open"})
            quiet = ws.receive_json()
            assert quiet["type"] == "opening"
            assert quiet["silent"] is True

            # Conversation reset clears turns but keeps user facts/bio
            ws.send_json({"type": "reset", "scope": "conversation"})
            ack = ws.receive_json()
            assert ack == {"type": "reset_ack", "scope": "conversation"}
            assert len(brain.turns) == 0
            assert len(brain.facts) == saved_facts

            # Full memory reset wipes facts too
            ws.send_json({"type": "reset", "scope": "memory"})
            ack2 = ws.receive_json()
            assert ack2 == {"type": "reset_ack", "scope": "memory"}
            assert len(brain.turns) == 0
            assert len(brain.facts) == 0
