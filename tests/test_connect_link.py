"""Unit tests for real send_connect_link and [–] declined connector prefs."""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from outsides.face.brain import PersonalFaceBrain
from outsides.face.tools import FaceToolRegistry


def test_send_connect_link_sends_real_twilio_sms(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZAUM_DOMAIN", "example.invalid")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tok")
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550001111")
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(201, json={"sid": "SM-TEST-1"})

    reg = FaceToolRegistry(memory_dir=tmp_path, transport=httpx.MockTransport(handler))
    res = asyncio.run(reg.execute("send_connect_link", {"connector": "google", "channel": "sms", "destination": "+15552223333"}))
    assert res.ok is True
    assert res.data["message_sid"] == "SM-TEST-1"
    assert res.data["delivery_confirmed"] is False
    assert "queued" in res.summary
    assert len(seen) == 1
    assert "Messages.json" in str(seen[0].url)
    assert "StatusCallback=" in seen[0].content.decode("utf-8")


def test_twilio_sms_status_callback_records_delivery_failure(tmp_path: Path, monkeypatch):
    from urllib.parse import urlencode
    from fastapi.testclient import TestClient
    from outsides.face import compute_twilio_signature, create_face_app
    from outsides.face.db import FaceDB

    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path))
    auth_token = "test-sms-status-tok"
    app = create_face_app(twilio_auth_token=auth_token)
    url = "https://app.example.test/twilio/sms-status"
    params = {
        "MessageSid": "SM-STATUS-1",
        "MessageStatus": "undelivered",
        "ErrorCode": "30034",
    }
    sig = compute_twilio_signature(url, params, auth_token)
    with TestClient(app, base_url="http://app.example.test") as tc:
        resp = tc.post(
            "/twilio/sms-status",
            content=urlencode(params),
            headers={
                "Host": "app.example.test",
                "X-Forwarded-Proto": "https",
                "X-Twilio-Signature": sig,
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
    assert resp.status_code == 200
    assert resp.json()["status"] == "undelivered"
    events = FaceDB(memory_dir=tmp_path).list_call_events("SM-STATUS-1")
    assert len(events) == 1
    assert events[0]["event_type"] == "sms_status"
    assert events[0]["detail"]["message_status"] == "undelivered"
    assert events[0]["detail"]["error_code"] == "30034"


def test_console_ui_escapes_toggle_experiment_and_activates_connect_tab():
    from api.ui import render_console_html

    resp = render_console_html() if callable(render_console_html) else None
    assert resp is not None
    html = resp.body.decode("utf-8")
    assert "toggleExperiment(\\'" in html
    assert "activatePendingConnectTab" in html


def test_send_connect_link_fails_loud_without_destination_or_email(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZAUM_DOMAIN", "example.invalid")
    reg = FaceToolRegistry(memory_dir=tmp_path)
    missing = asyncio.run(reg.execute("send_connect_link", {"connector": "google", "channel": "sms"}))
    assert missing.ok is False and missing.error == "missing_destination"
    email_res = asyncio.run(reg.execute("send_connect_link", {"connector": "google", "channel": "email", "destination": "a@example.invalid"}))
    assert email_res.ok is False and email_res.error == "email_not_configured"


def test_declined_connector_renders_with_dash_marker(tmp_path: Path):
    brain = PersonalFaceBrain(memory_dir=tmp_path, openai_api_key="test-key", provider="openai")
    res = asyncio.run(brain.tools.execute("set_connector_preference", {"connector": "google", "status": "declined"}))
    assert res.ok is True
    ctx = brain._build_system_prompt([], auth_level="owner_verified")
    assert "- [–] google: declined by user" in ctx
