"""Deterministic multi-turn simulated phone call E2E suite.

Drives the real `handle_media_stream()` streaming voice loop over WebSocket using
mock Whisper STT (`httpx.MockTransport`), a fake streaming brain, fake ElevenLabs
`stream_synthesize()`, and a real temporary `FaceDB` — giving fast repeatable
feedback on sticky language tracking, per-call owner authority, voice sample
gating, and `gen`-tagged telemetry without requiring a live Twilio call.
"""
from __future__ import annotations

import audioop
import base64
import struct
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
import httpx

from outsides.face.app import create_face_app
from outsides.face.db import FaceDB

AUTH_TOKEN = "test-twilio-auth-token-sim"


def _mulaw_frames() -> tuple[str, str]:
    loud_pcm = struct.pack("<" + "h" * 160, *([4000, -4000] * 80))
    quiet_pcm = b"\x00" * 320
    return (
        base64.b64encode(audioop.lin2ulaw(loud_pcm, 2)).decode("ascii"),
        base64.b64encode(audioop.lin2ulaw(quiet_pcm, 2)).decode("ascii"),
    )


def _send_utterance(ws: Any, loud_b64: str, quiet_b64: str, *, loud_frames: int = 12, quiet_frames: int = 52) -> None:
    for _ in range(loud_frames):
        ws.send_json({"event": "media", "media": {"payload": loud_b64}})
    for _ in range(quiet_frames):
        ws.send_json({"event": "media", "media": {"payload": quiet_b64}})


def _make_sim_pipeline(
    *,
    stt_script: list[tuple[str, str]],
    owner_number: str = "+15550100001",
    reply_text: str = "Got it.",
) -> tuple[Any, list[bytes], list[dict[str, Any]], list[tuple[bytes, str]]]:
    stt_requests: list[bytes] = []
    brain_calls: list[dict[str, Any]] = []
    voice_samples: list[tuple[bytes, str]] = []
    idx = 0

    def stt_handler(request: httpx.Request) -> httpx.Response:
        nonlocal idx
        stt_requests.append(request.content)
        text, lang = stt_script[min(idx, len(stt_script) - 1)]
        idx += 1
        return httpx.Response(
            200,
            json={
                "language": lang,
                "text": text,
                "segments": [{"text": text, "no_speech_prob": 0.05, "avg_logprob": -0.2}],
            },
        )

    class _SimBrain:
        def _resolve_turn_auth_level(self, meta: dict[str, Any]) -> str:
            return "owner_verified" if str(meta.get("From") or "") == owner_number else "unknown"

        async def respond(
            self,
            text: str,
            *,
            call_metadata: dict[str, Any] | None = None,
            on_text_delta: Any = None,
            commit_gate: Any = None,
            **_: Any,
        ) -> Any:
            brain_calls.append({"text": text, "call_metadata": dict(call_metadata or {})})
            if on_text_delta is not None:
                on_text_delta(reply_text)
            if commit_gate is not None:
                await commit_gate.wait()
            return SimpleNamespace(text=reply_text, tool_notes=())

    class _SimPipeline:
        mode = "elevenlabs"
        voice_id = "sim-voice-1"
        _stt_api_key = "sk-test-fake-key"  # hygiene: allow
        _stt_transport = httpx.MockTransport(stt_handler)
        brain = _SimBrain()

        async def start_session(self, output_format: str = "") -> dict[str, str]:
            assert output_format == "ulaw_8000"
            return {"greeting": "Hi.", "audio_b64": base64.b64encode(b"\xff" * 160).decode("ascii")}

        def record_owner_audio_sample(self, wav_bytes: bytes, *, mime_type: str = "") -> None:
            voice_samples.append((wav_bytes, mime_type))

        async def stream_synthesize(self, text: str, *, output_format: str = ""):
            assert output_format == "ulaw_8000"
            yield b"\xfe" * 160, "audio/basic"

    return _SimPipeline(), stt_requests, brain_calls, voice_samples


class _InstantOverlapGate:
    async def evaluate_turn_end(self, *, caller_text: str, assistant_text: str = "", silence_ms: int = 0) -> Any:
        return SimpleNamespace(
            status="complete",
            confidence=1.0,
            reason="sim_complete",
            to_detail=lambda: {"status": "complete", "confidence": 1.0, "timings_ms": {"total_ms": 0.0}},
        )

    async def evaluate(self, raw_audio: bytes, *, overlap_text: str = "", assistant_text: str = "") -> Any:
        return SimpleNamespace(action="ignore", to_detail=lambda: {"action": "ignore", "timings_ms": {"total_ms": 0.0}})


def test_simulated_call_sticky_language_and_gen_telemetry(monkeypatch, tmp_path):
    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path))
    monkeypatch.delenv("ZAUM_STT_LANGUAGE", raising=False)
    monkeypatch.setattr(
        "outsides.face.overlap_gate.build_default_overlap_gate",
        lambda **_: _InstantOverlapGate(),
    )
    script = [
        ("hey how are you doing today", "english"),
        ("mm-hm", "welsh"),
        ("bonjour est-ce que tu m'entends", "french"),
        ("oui je parle francais maintenant", "french"),
    ]
    pipeline, stt_requests, brain_calls, voice_samples = _make_sim_pipeline(
        stt_script=script,
        owner_number="+15550100001",
    )
    app = create_face_app(pipeline=pipeline, twilio_auth_token=AUTH_TOKEN)
    loud_b64, quiet_b64 = _mulaw_frames()

    with TestClient(app, base_url="http://app.example.test") as client:
        with client.websocket_connect("/twilio/media-stream") as ws:
            ws.send_json(
                {
                    "event": "start",
                    "start": {
                        "streamSid": "MZ_SIM_LANG",
                        "callSid": "CA_SIM_LANG",
                        "customParameters": {"From": "+15550100001", "CallSid": "CA_SIM_LANG"},
                    },
                }
            )
            greeting = ws.receive_json()
            assert greeting["event"] == "media"
            ws.send_json({"event": "barge_in"})
            assert ws.receive_json()["event"] == "clear"

            for turn_i, loud_frames in enumerate((80, 12, 80, 80)):
                if turn_i > 0:
                    ws.send_json({"event": "barge_in"})
                    assert ws.receive_json()["event"] == "clear"
                _send_utterance(ws, loud_b64, quiet_b64, loud_frames=loud_frames, quiet_frames=52)
                reply = ws.receive_json()
                assert reply["event"] == "media"
                assert reply["streamSid"] == "MZ_SIM_LANG"

            ws.send_json({"event": "stop"})

    assert [c["call_metadata"].get("detected_language") for c in brain_calls] == [
        "english",
        "english",
        "english",
        "french",
    ]
    # Turn 2 is short (< 1.5s / 12000 bytes mu-law), so Whisper receives ISO-639-1 hint 'en' (never 'english').
    assert b'name="language"' in stt_requests[1]
    assert b"\r\n\r\nen\r\n" in stt_requests[1]
    assert b"english" not in stt_requests[1]
    # Longer turns (Turn 1, 3, 4) omit language so Whisper can detect switches.
    assert b'name="language"' not in stt_requests[0]
    assert b'name="language"' not in stt_requests[2]
    assert b'name="language"' not in stt_requests[3]
    # Verified owner recorded voice samples for all 4 spoken turns.
    assert len(voice_samples) == 4

    face_db = FaceDB(memory_dir=tmp_path)
    events = face_db.list_call_events("CA_SIM_LANG")
    stt_done = [e for e in events if e["event_type"] == "stt_done"]
    assert len(stt_done) == 4
    assert all("stt_ms" in e["detail"] and "gen" in e["detail"] for e in stt_done)
    tts_first = [e for e in events if e["event_type"] == "tts_first_byte"]
    assert len(tts_first) == 4
    gens = [e["detail"]["gen"] for e in tts_first]
    assert gens == sorted(gens) and len(set(gens)) == 4


def test_simulated_call_unknown_caller_blocks_owner_voice_samples(monkeypatch, tmp_path):
    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path))
    monkeypatch.delenv("ZAUM_STT_LANGUAGE", raising=False)
    monkeypatch.setattr(
        "outsides.face.overlap_gate.build_default_overlap_gate",
        lambda **_: _InstantOverlapGate(),
    )
    pipeline, _stt_requests, brain_calls, voice_samples = _make_sim_pipeline(
        stt_script=[("hello who is this speaking", "english")],
        owner_number="+15550100001",
    )
    app = create_face_app(pipeline=pipeline, twilio_auth_token=AUTH_TOKEN)
    loud_b64, quiet_b64 = _mulaw_frames()

    with TestClient(app, base_url="http://app.example.test") as client:
        with client.websocket_connect("/twilio/media-stream") as ws:
            ws.send_json(
                {
                    "event": "start",
                    "start": {
                        "streamSid": "MZ_SIM_UNK",
                        "callSid": "CA_SIM_UNK",
                        "customParameters": {"From": "+15550109999"},
                    },
                }
            )
            greeting = ws.receive_json()
            assert greeting["event"] == "media"
            ws.send_json({"event": "barge_in"})
            assert ws.receive_json()["event"] == "clear"
            _send_utterance(ws, loud_b64, quiet_b64, loud_frames=12, quiet_frames=52)
            reply = ws.receive_json()
            assert reply["event"] == "media"
            ws.send_json({"event": "stop"})

    assert len(brain_calls) == 1
    assert voice_samples == []


def test_simulated_call_partitions_owner_and_caller_turns_by_scope(monkeypatch, tmp_path):
    import pytest
    from outsides.face.db import private_scope_id, shared_scope_id

    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path))
    monkeypatch.delenv("ZAUM_STT_LANGUAGE", raising=False)
    monkeypatch.setattr(
        "outsides.face.overlap_gate.build_default_overlap_gate",
        lambda **_: _InstantOverlapGate(),
    )
    loud_b64, quiet_b64 = _mulaw_frames()

    # 1. Owner calls in -> turns live in private:owner.
    owner_pipe, *_ = _make_sim_pipeline(
        stt_script=[("my private owner note for today", "english")],
        owner_number="+15550100001",
        reply_text="Noted privately.",
    )
    app1 = create_face_app(pipeline=owner_pipe, twilio_auth_token=AUTH_TOKEN)
    with TestClient(app1, base_url="http://app.example.test") as client:
        with client.websocket_connect("/twilio/media-stream") as ws:
            ws.send_json(
                {
                    "event": "start",
                    "start": {
                        "streamSid": "MZ_OWNER",
                        "customParameters": {"From": "+15550100001", "CallSid": "CA_OWNER"},
                    },
                }
            )
            assert ws.receive_json()["event"] == "media"
            ws.send_json({"event": "barge_in"})
            assert ws.receive_json()["event"] == "clear"
            _send_utterance(ws, loud_b64, quiet_b64, loud_frames=80, quiet_frames=52)
            assert ws.receive_json()["event"] == "media"
            ws.send_json({"event": "stop"})

    # 2. Unknown caller speaks French -> provisional person record + shared:owner:phone:... scope.
    caller_pipe, *_ = _make_sim_pipeline(
        stt_script=[("bonjour je veux laisser un message", "french")],
        owner_number="+15550100001",
        reply_text="Merci.",
    )
    app2 = create_face_app(pipeline=caller_pipe, twilio_auth_token=AUTH_TOKEN)
    with TestClient(app2, base_url="http://app.example.test") as client:
        with client.websocket_connect("/twilio/media-stream") as ws:
            ws.send_json(
                {
                    "event": "start",
                    "start": {
                        "streamSid": "MZ_CALLER",
                        "customParameters": {"From": "+15550109999", "CallSid": "CA_CALLER"},
                    },
                }
            )
            assert ws.receive_json()["event"] == "media"
            ws.send_json({"event": "barge_in"})
            assert ws.receive_json()["event"] == "clear"
            _send_utterance(ws, loud_b64, quiet_b64, loud_frames=80, quiet_frames=52)
            assert ws.receive_json()["event"] == "media"
            ws.send_json({"event": "stop"})

    db = FaceDB(memory_dir=tmp_path)
    caller_id = "phone_15550109999"
    caller_rec = db.get_person(caller_id)
    assert caller_rec is not None
    assert caller_rec["claim_status"] == "provisional"
    assert caller_rec["preferred_language"] == "french"

    owner_scope = private_scope_id("owner")
    shared_scope = shared_scope_id("owner", caller_id)
    assert len(db.list_scoped_turns(owner_scope, viewer_person_id="owner")) == 2
    assert len(db.list_scoped_turns(shared_scope, viewer_person_id="owner")) == 2
    assert len(db.list_scoped_turns(shared_scope, viewer_person_id=caller_id)) == 2

    # Data absence by construction: caller cannot read private:owner, third party cannot read shared scope.
    with pytest.raises(PermissionError):
        db.list_scoped_turns(owner_scope, viewer_person_id=caller_id)
    with pytest.raises(PermissionError):
        db.list_scoped_turns(shared_scope, viewer_person_id="phone_15550108888")
