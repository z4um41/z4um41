"""End-to-end tests for Twilio POTS/SMS webhooks behind a TLS-terminating reverse proxy."""
from __future__ import annotations

from urllib.parse import urlencode

from fastapi.testclient import TestClient

from outsides.face.app import create_face_app
from outsides.face.twilio import compute_twilio_signature


AUTH_TOKEN = "test-twilio-auth-token-123"


def _signed_headers(url: str, params: dict[str, str], token: str = AUTH_TOKEN) -> dict[str, str]:
    sig = compute_twilio_signature(url, params, token)
    return {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Forwarded-Proto": "https",
        "X-Twilio-Signature": sig,
    }


def test_twilio_voice_and_sms_e2e_behind_proxy(monkeypatch):
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", AUTH_TOKEN)
    monkeypatch.delenv("ZAUM_TWILIO_AUTH_TOKEN", raising=False)
    app = create_face_app(twilio_auth_token=None)

    base = "http://app.example.test"
    public_voice = "https://app.example.test/twilio/voice"
    public_sms = "https://app.example.test/twilio/sms"

    voice_params = {
        "CallSid": "CA00000000000000000000000000000001",
        "AccountSid": "AC00000000000000000000000000000001",
        "From": "+15555550100",
        "To": "+15555550199",
        "CallStatus": "ringing",
    }
    sms_params = {
        "MessageSid": "SM00000000000000000000000000000001",
        "From": "+15555550100",
        "To": "+15555550199",
        "Body": "hello",
    }

    with TestClient(app, base_url=base) as client:
        # 1. Unsigned voice & sms webhooks must fail closed (403).
        assert client.post("/twilio/voice", data=voice_params, headers={"X-Forwarded-Proto": "https"}).status_code == 403
        assert client.post("/twilio/sms", data=sms_params, headers={"X-Forwarded-Proto": "https"}).status_code == 403

        # 2. Wrong token signature must fail closed (403).
        bad_headers = _signed_headers(public_voice, voice_params, token="wrong-token")
        assert client.post("/twilio/voice", content=urlencode(voice_params), headers=bad_headers).status_code == 403

        # 3. Valid Twilio HMAC signature over public https:// URL must return 200 TwiML with wss:// stream.
        good_voice = _signed_headers(public_voice, voice_params)
        rv = client.post("/twilio/voice", content=urlencode(voice_params), headers=good_voice)
        assert rv.status_code == 200
        assert "<Connect><Stream url=\"wss://app.example.test/twilio/media-stream\"/></Connect>" in rv.text

        # 4. Valid Twilio HMAC signature on SMS webhook must return 200 XML.
        good_sms = _signed_headers(public_sms, sms_params)
        rs = client.post("/twilio/sms", content=urlencode(sms_params), headers=good_sms)
        assert rs.status_code == 200
        assert rs.headers["content-type"].startswith("application/xml")
