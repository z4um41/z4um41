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


def test_system_prompt_surfaces_auto_detected_language_as_pure_fact(tmp_path):
    brain = PersonalFaceBrain(memory_dir=tmp_path)
    prompt = brain._build_system_prompt(
        [],
        arrival_context={"From": "+15550109999", "detected_language": "french"},
        auth_level="unknown",
    )
    assert "Speech recognition detected: french (this turn)." in prompt
    assert "Respond naturally" not in prompt
    assert "Browser Accept-Language header" not in prompt


def test_system_prompt_separates_browser_accept_language(tmp_path):
    brain = PersonalFaceBrain(memory_dir=tmp_path)
    prompt = brain._build_system_prompt(
        [],
        arrival_context={"From": "+15550109999", "language": "fr-CA"},
        auth_level="unknown",
    )
    assert "Browser Accept-Language header: fr-CA." in prompt
    assert "Speech recognition detected:" not in prompt
    assert "auto-detected" not in prompt.lower()


def test_call_language_tracker_is_sticky_and_ignores_short_clips():
    tracker = twilio._CallLanguageTracker()

    # Short utterance does not lock in an initial language
    assert tracker.observe("welsh", "yeah") == ""
    assert tracker.hint_for_clip(4000) is None

    # First substantive utterance locks in language
    assert tracker.observe("english", "hey how are you doing today") == "english"
    assert tracker.hint_for_clip(4000) == "english"
    assert tracker.hint_for_clip(16000) is None

    # Short backchannel does not flip sticky language
    assert tracker.observe("french", "mm-hm") == "english"

    # Single substantive utterance in another language does not flip yet
    assert tracker.observe("french", "bonjour est-ce que tu m'entends") == "english"

    # Returning to current language resets pending switch streak
    assert tracker.observe("english", "yes okay I am back now") == "english"
    assert tracker.observe("french", "bonjour encore une fois ici") == "english"

    # Second consecutive substantive utterance switches sticky language
    assert tracker.observe("french", "oui je parle francais maintenant") == "french"
    assert tracker.hint_for_clip(4000) == "french"


def test_whisper_normalizes_full_language_name_to_iso639_1(monkeypatch):
    monkeypatch.delenv("ZAUM_STT_LANGUAGE", raising=False)
    captured: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request.content)
        return httpx.Response(200, json={"language": "english", "text": "Yes"})

    asyncio.run(
        transcribe_audio_openai_with_meta(
            b"RIFFWAVE",
            api_key="sk-test-fake-key",  # hygiene: allow
            language="english",
            transport=httpx.MockTransport(handler),
        )
    )
    assert b'name="language"' in captured[0]
    assert b"\r\n\r\nen\r\n" in captured[0]
    assert b"english" not in captured[0]

    # Unknown non-ISO names are omitted instead of sending an invalid value (HTTP 400).
    asyncio.run(
        transcribe_audio_openai_with_meta(
            b"RIFFWAVE",
            api_key="sk-test-fake-key",  # hygiene: allow
            language="klingon",
            transport=httpx.MockTransport(handler),
        )
    )
    assert b'name="language"' not in captured[1]


def test_presence_cues_are_language_neutral():
    assert twilio._PRESENCE_PHRASES == ("Mm.", "Hmm.")
