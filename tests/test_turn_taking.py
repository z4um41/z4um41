"""Tests for Rung 0 semantic turn-taking and /ws/voice partial_transcript flow."""
import base64
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from outsides.face import ElevenLabsVoicePipeline, TurnDecision, create_face_app, evaluate_turn_end


@pytest.mark.parametrize("text", ["", "   ", "\n\t", "...", "uh", "um", "hmm", "uh um", "Hmm...", "ah!"])
def test_empty_and_filler_utterances_are_ignored(text):
    d = evaluate_turn_end(text, silence_ms=1500)
    assert isinstance(d, TurnDecision)
    assert d.action == "ignore"
    assert d.suggested_wait_ms == 0


@pytest.mark.parametrize(
    "text",
    [
        "I'm being told that",
        "I wanted to check my calendar and",
        "We should probably wait but",
        "I called earlier so",
        "I couldn't make it because",
        "It felt kind of like",
        "Let me check uh",
        "I was thinking um",
        "I was going to say...",
        "Hold on a second…",
        "Actually,",
    ],
)
def test_incomplete_trailing_utterances_wait_before_long_silence(text):
    d = evaluate_turn_end(text, silence_ms=1200)
    assert d.action == "wait"
    assert d.suggested_wait_ms >= 400


@pytest.mark.parametrize(
    "text",
    [
        "I'm being told that",
        "I wanted to check my calendar and",
        "I was going to say...",
    ],
)
def test_long_silence_overrides_wait_and_replies(text):
    d = evaluate_turn_end(text, silence_ms=3200)
    assert d.action == "reply"
    assert d.reason == "long_silence"
    assert d.suggested_wait_ms == 0


@pytest.mark.parametrize(
    "text,expected_reason",
    [
        ("What is my schedule?", "terminal_punctuation"),
        ("Check my calendar.", "terminal_punctuation"),
        ("That's awesome!", "terminal_punctuation"),
        ("stop", "short_command"),
        ("wait", "short_command"),
        ("yes", "short_command"),
        ("no", "short_command"),
    ],
)
def test_terminal_punctuation_and_short_commands_reply_immediately(text, expected_reason):
    d = evaluate_turn_end(text, silence_ms=0)
    assert d.action == "reply"
    assert d.reason == expected_reason
    assert d.suggested_wait_ms == 0


def test_complete_clause_waits_on_brief_pause_and_replies_after_natural_pause():
    brief = evaluate_turn_end("Check my schedule for tomorrow", silence_ms=600)
    assert brief.action == "wait"
    assert brief.reason == "brief_pause"
    assert brief.suggested_wait_ms == 350

    ready = evaluate_turn_end("Check my schedule for tomorrow", silence_ms=1200)
    assert ready.action == "reply"
    assert ready.reason == "complete_clause_pause"


def test_classifier_is_deterministic_and_sub_millisecond():
    t0 = time.perf_counter()
    for _ in range(100):
        assert evaluate_turn_end("I'm being told that", silence_ms=900).action == "wait"
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms / 100.0 < 1.0


def test_ws_voice_partial_transcript_turn_wait_ignore_utterance_check_and_elevenlabs_reply():
    synth_calls: list[str] = []

    def el_handler(request: httpx.Request) -> httpx.Response:
        synth_calls.append(request.content.decode("utf-8"))
        return httpx.Response(200, content=b"MP3-TURN-AUDIO", headers={"content-type": "audio/mpeg"})

    pipe = ElevenLabsVoicePipeline(
        greeting="Hello, I'm listening.",
        api_key="el-test-key",
        voice_id="voice-turn",
        transport=httpx.MockTransport(el_handler),
    )
    app = create_face_app(pipeline=pipe)

    with TestClient(app) as tc:
        with tc.websocket_connect("/ws/voice") as ws:
            greeting = ws.receive_json()
            assert greeting["type"] == "greeting"
            assert len(synth_calls) == 1

            # 1. Filler-only -> turn_ignore (no LLM/TTS call)
            ws.send_json({"type": "partial_transcript", "text": "um", "silence_ms": 1200})
            ign = ws.receive_json()
            assert ign["type"] == "turn_ignore"
            assert ign["reason"] == "filler_only"
            assert len(synth_calls) == 1

            # 2. Trailing incomplete thought -> turn_wait (no LLM/TTS call)
            ws.send_json({"type": "partial_transcript", "text": "I'm being told that", "silence_ms": 900})
            wait_ev = ws.receive_json()
            assert wait_ev["type"] == "turn_wait"
            assert wait_ev["reason"] == "trailing_continuer"
            assert wait_ev["suggested_wait_ms"] >= 400
            assert len(synth_calls) == 1

            # 3. Pure utterance_check returns decision without triggering pipeline
            ws.send_json({"type": "utterance_check", "text": "What time is my meeting?", "silence_ms": 200})
            check_ev = ws.receive_json()
            assert check_ev == {
                "type": "utterance_decision",
                "action": "reply",
                "reason": "terminal_punctuation",
                "suggested_wait_ms": 0,
            }
            assert len(synth_calls) == 1

            # 4. Completed thought -> reply with ElevenLabs audio
            ws.send_json({
                "type": "partial_transcript",
                "text": "I'm being told that the meeting moved to 3pm",
                "silence_ms": 1300,
            })
            reply = ws.receive_json()
            assert reply["type"] == "reply"
            assert reply["user_text"] == "I'm being told that the meeting moved to 3pm"
            assert "meeting moved to 3pm" in reply["text"]
            assert reply["audio_mime"] == "audio/mpeg"
            assert base64.b64decode(reply["audio_b64"]) == b"MP3-TURN-AUDIO"
            assert len(synth_calls) == 2
