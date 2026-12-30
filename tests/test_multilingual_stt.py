"""Tests for language-agnostic Whisper auto-detection and neutral presence cues."""
from __future__ import annotations

import asyncio

import httpx

from outsides.face import twilio
from outsides.face.brain import PersonalFaceBrain, transcribe_audio_openai_with_meta


def test_whisper_omits_language_by_default_and_returns_detected_language(monkeypatch):
    monkeypatch.delenv("ZAUM_STT_LANGUAGE", raising=False)
    captured: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request.content)
        return httpx.Response(
            200,
            json={
                "language": "french",
                "text": "Bonjour, comment ça va?",
                "segments": [{"text": "Bonjour, comment ça va?", "no_speech_prob": 0.05, "avg_logprob": -0.2}],
            },
        )

    text, lang = asyncio.run(
        transcribe_audio_openai_with_meta(
            b"RIFFWAVE",
            api_key="sk-test-fake-key",  # hygiene: allow
            transport=httpx.MockTransport(handler),
        )
    )
    assert text == "Bonjour, comment ça va?"
    assert lang == "french"
    assert b'name="language"' not in captured[0]


def test_whisper_respects_explicit_zaum_stt_language(monkeypatch):
    monkeypatch.setenv("ZAUM_STT_LANGUAGE", "fr")
    captured: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request.content)
        return httpx.Response(200, json={"language": "french", "text": "Salut"})

    text, lang = asyncio.run(
        transcribe_audio_openai_with_meta(
            b"RIFFWAVE",
            api_key="sk-test-fake-key",  # hygiene: allow
            transport=httpx.MockTransport(handler),
        )
    )
    assert text == "Salut"
    assert lang == "french"
    assert b'name="language"' in captured[0]


def test_system_prompt_surfaces_auto_detected_language(tmp_path):
    brain = PersonalFaceBrain(memory_dir=tmp_path)
    prompt = brain._build_system_prompt(
        [],
        arrival_context={"From": "+15550109999", "detected_language": "french"},
        auth_level="unknown",
    )
    assert "Caller language (auto-detected): french" in prompt


def test_presence_cues_are_language_neutral():
    assert twilio._PRESENCE_PHRASES == ("Mm.", "Hmm.")
