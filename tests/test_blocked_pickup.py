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
