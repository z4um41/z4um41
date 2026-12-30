"""Tests for thin Twilio Verify v2 adapter using mock httpx transport."""
from __future__ import annotations

import asyncio
from urllib.parse import parse_qs

import httpx
import pytest

from outsides.face.verify import TwilioVerifyClient, VerifyError


def test_from_env_returns_none_when_incomplete():
    assert TwilioVerifyClient.from_env({}) is None
    assert (
        TwilioVerifyClient.from_env(
            {
                "TWILIO_ACCOUNT_SID": "AC00000000000000000000000000000000",  # hygiene: allow
                "TWILIO_AUTH_TOKEN": "fake-token",  # hygiene: allow
            }
        )
        is None
    )
    client = TwilioVerifyClient.from_env(
        {
            "TWILIO_ACCOUNT_SID": "AC00000000000000000000000000000000",  # hygiene: allow
            "TWILIO_AUTH_TOKEN": "fake-token",  # hygiene: allow
            "TWILIO_VERIFY_SERVICE_SID": "VA00000000000000000000000000000000",  # hygiene: allow
        }
    )
    assert client is not None


def test_start_verification_sends_channel_and_optional_locale():
    captured: list[tuple[str, dict[str, list[str]], str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode("utf-8"))
        captured.append((str(request.url), form, request.headers.get("authorization", "")))
        return httpx.Response(
            201,
            json={
                "sid": "VE00000000000000000000000000000001",
                "to": "+15550109999",
                "channel": "sms",
                "status": "pending",
            },
        )

    client = TwilioVerifyClient(
        account_sid="AC00000000000000000000000000000000",  # hygiene: allow
        auth_token="fake-token",  # hygiene: allow
        service_sid="VA00000000000000000000000000000000",  # hygiene: allow
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(
        client.start_verification("+15550109999", channel="sms", locale="fr")
    )
    assert result.status == "pending"
    assert result.approved is False
    assert result.channel == "sms"
    url, form, auth_header = captured[0]
    assert url.endswith("/v2/Services/VA00000000000000000000000000000000/Verifications")
    assert form["To"] == ["+15550109999"]
    assert form["Channel"] == ["sms"]
    assert form["Locale"] == ["fr"]
    assert auth_header.startswith("Basic ")


def test_check_verification_normalizes_code_and_returns_approval():
    sent_codes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode("utf-8"))
        code = form["Code"][0]
        sent_codes.append(code)
        approved = code == "482193"
        return httpx.Response(
            200,
            json={
                "sid": "VE00000000000000000000000000000001",
                "to": "+15550109999",
                "channel": "sms",
                "status": "approved" if approved else "pending",
            },
        )

    client = TwilioVerifyClient(
        account_sid="AC00000000000000000000000000000000",  # hygiene: allow
        auth_token="fake-token",  # hygiene: allow
        service_sid="VA00000000000000000000000000000000",  # hygiene: allow
        transport=httpx.MockTransport(handler),
    )

    ok = asyncio.run(client.check_verification("+15550109999", "482-193"))
    bad = asyncio.run(client.check_verification("+15550109999", "000 000"))
    assert sent_codes == ["482193", "000000"]
    assert ok.approved is True
    assert ok.status == "approved"
    assert bad.approved is False
    assert bad.status == "pending"


def test_validation_and_non_leaking_http_error():
    fake_token = "fake-auth-token-secret-xyz"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"unauthorized {fake_token}")

    client = TwilioVerifyClient(
        account_sid="AC00000000000000000000000000000000",  # hygiene: allow
        auth_token=fake_token,
        service_sid="VA00000000000000000000000000000000",  # hygiene: allow
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(VerifyError, match="Unsupported verification channel"):
        asyncio.run(client.start_verification("+15550109999", channel="pigeon"))

    with pytest.raises(VerifyError, match="code is required"):
        asyncio.run(client.check_verification("+15550109999", "   "))

    with pytest.raises(VerifyError) as exc_info:
        asyncio.run(client.start_verification("+15550109999", channel="call"))
    assert fake_token not in str(exc_info.value)
    assert "HTTP 401" in str(exc_info.value)
