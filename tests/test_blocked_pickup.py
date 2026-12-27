"""Unit tests for pre-pickup caller blocking and model-driven pickup judgment."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from outsides.face.app import create_face_app
from outsides.face.blocked import BlockedNumbersStore
from outsides.face.twilio import build_reject_twiml


def test_blocked_numbers_store_roundtrip(tmp_path: Path):
    store = BlockedNumbersStore(tmp_path)
    assert store.is_blocked("+13235550199") is False
    store.block("+1 (323) 555-0199", reason="sales_spam")
    assert store.is_blocked("+13235550199") is True
    assert store.is_blocked("3235550199") is True
    assert store.unblock("3235550199") is True
    assert store.is_blocked("+13235550199") is False


def test_build_reject_twiml_zero_stream():
    xml = build_reject_twiml(reason="rejected")
    assert "<Reject reason=\"rejected\"/>" in xml
    assert "<Stream" not in xml


def test_twilio_voice_webhook_rejects_blocked_caller_without_stream(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path))
    BlockedNumbersStore(tmp_path).block("+15559998888", reason="robocall")
    app = create_face_app()
    with TestClient(app) as tc:
        resp = tc.post(
            "/twilio/voice",
            data={"From": "+15559998888", "To": "+15550190132", "CallSid": "CA-blk"},
        )
        assert resp.status_code == 200
        assert "<Reject reason=\"rejected\"/>" in resp.text
        assert "<Stream" not in resp.text


def test_twilio_media_stream_unpacks_elevenlabs_pickup_greeting_tuple(tmp_path: Path, monkeypatch):
    import base64
    import httpx
    from outsides.face.elevenlabs import ElevenLabsVoicePipeline

    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path))

    class _FakeBrain:
        memory_dir = tmp_path

        def attach_voice_controller(self, controller):
            pass

        async def compose_pickup_greeting(self, *, arrival_prediction, call_metadata=None):
            return "Hello, who is calling?"

    fake_ulaw = b"\xff" * 8000

    def el_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=fake_ulaw)

    pipe = ElevenLabsVoicePipeline(
        greeting="unused",
        api_key="el-key",
        voice_id="voice123",
        brain=_FakeBrain(),
        transport=httpx.MockTransport(el_handler),
    )
    app = create_face_app(pipeline=pipe)
    with TestClient(app) as tc:
        with tc.websocket_connect("/twilio/media-stream") as tws:
            tws.send_json({"event": "connected"})
            assert tws.receive_json()["event"] == "session"
            tws.send_json({"event": "start", "start": {"streamSid": "MZ-PICKUP-1", "customParameters": {"From": "+15551234567"}}})
            greet = tws.receive_json()
            assert greet["event"] == "media"
            assert base64.b64decode(greet["media"]["payload"]) == fake_ulaw
