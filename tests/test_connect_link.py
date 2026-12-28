"""Unit tests for real send_connect_link and [–] declined connector prefs."""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from outsides.face.brain import PersonalFaceBrain
from outsides.face.tools import FaceToolRegistry


def test_send_connect_link_sends_real_twilio_sms(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZAUM_PUBLIC_URL", "https://example.invalid")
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
    assert len(seen) == 1
    assert "Messages.json" in str(seen[0].url)


def test_send_connect_link_fails_loud_without_destination_or_email(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZAUM_PUBLIC_URL", "https://example.invalid")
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
