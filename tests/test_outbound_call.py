"""Unit tests for owner-gated outbound Twilio calling (`place_outbound_call`)."""
from __future__ import annotations

import asyncio
from urllib.parse import parse_qs

import httpx
import pytest

from outsides.face.brain import PersonalFaceBrain
from outsides.face.twilio import place_outbound_call


def test_place_outbound_call_fails_loud_when_unconfigured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("TWILIO_ACCOUNT_SID", raising=False)
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("TWILIO_PHONE_NUMBER", raising=False)
    res = asyncio.run(place_outbound_call(to="+13104975112", recipient_name="Ryan"))
    assert res == {"ok": False, "error": "twilio_not_configured"}


def test_place_outbound_call_posts_twiml_stream(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC_TEST")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "TOK_TEST")
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15551112222")
    monkeypatch.setenv("ZAUM_DOMAIN", "example.zaum.test")

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["form"] = parse_qs(request.content.decode("utf-8"))
        return httpx.Response(201, json={"sid": "CA_OUT_1", "status": "queued"})

    res = asyncio.run(
        place_outbound_call(
            to="(310) 497-5112",
            recipient_name="Ryan",
            purpose="Introduce ZAUM",
            transport=httpx.MockTransport(handler),
        )
    )
    assert res["ok"] is True
    assert res["to"] == "+13104975112"
    assert res["call_sid"] == "CA_OUT_1"
    assert captured["url"] == "https://api.twilio.com/2010-04-01/Accounts/AC_TEST/Calls.json"
    twiml = captured["form"]["Twiml"][0]  # type: ignore[index]
    assert "wss://example.zaum.test/twilio/media-stream" in twiml
    assert "outbound-api" in twiml


def test_place_outbound_call_only_exposed_to_owner(tmp_path):
    brain = PersonalFaceBrain(memory_dir=tmp_path, openai_api_key="test-key", provider="openai")
    assert brain._openai_tool_schemas(is_owner=False) == []
    owner = [t["function"]["name"] for t in brain._openai_tool_schemas(is_owner=True)]
    assert "place_outbound_call" in owner
