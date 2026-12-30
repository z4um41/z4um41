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


def test_twilio_voice_and_sms_e2e_behind_proxy(monkeypatch, tmp_path):
    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", AUTH_TOKEN)
    monkeypatch.delenv("ZAUM_TWILIO_AUTH_TOKEN", raising=False)
    app = create_face_app(twilio_auth_token=None)

    base = "http://app.example.test"
    public_voice = "https://app.example.test/twilio/voice"
    public_sms = "https://app.example.test/twilio/sms"

    voice_params = {
        "CallSid": "CA00000000000000000000000000000001",
        "AccountSid": "AC00000000000000000000000000000001",  # hygiene: allow synthetic test fixture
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
        assert '<Connect><Stream url="wss://app.example.test/twilio/media-stream">' in rv.text
        assert '<Parameter name="From" value="+15555550100"/>' in rv.text
        assert '<Parameter name="CallSid" value="CA00000000000000000000000000000001"/>' in rv.text

        # 4. Valid Twilio HMAC signature on SMS webhook must return 200 XML.
        good_sms = _signed_headers(public_sms, sms_params)
        rs = client.post("/twilio/sms", content=urlencode(sms_params), headers=good_sms)
        assert rs.status_code == 200
        assert rs.headers["content-type"].startswith("application/xml")


def test_twilio_media_stream_buffers_mulaw_into_wav_and_replies():
    import audioop
    import base64
    import struct
    from types import SimpleNamespace

    captured: list[tuple[bytes, str]] = []

    class _FakePipeline:
        mode = "elevenlabs"

        async def start_session(self, output_format: str = ""):
            assert output_format == "ulaw_8000"
            return {"greeting": "Hi!", "audio_b64": base64.b64encode(b"\xff" * 8000).decode("ascii")}

        async def handle_audio(self, raw: bytes, *, mime_type: str = "", output_format: str = ""):
            captured.append((raw, mime_type))
            assert output_format == "ulaw_8000"
            return SimpleNamespace(audio_b64=base64.b64encode(b"\xfe" * 160).decode("ascii"), reply_text="Hello back!")

    app = create_face_app(pipeline=_FakePipeline(), twilio_auth_token=AUTH_TOKEN)
    # 160 samples of loud 16-bit PCM -> 20ms Twilio mu-law frame
    loud_pcm = struct.pack("<" + "h" * 160, *([4000, -4000] * 80))
    quiet_pcm = b"\x00" * 320
    loud_b64 = base64.b64encode(audioop.lin2ulaw(loud_pcm, 2)).decode("ascii")
    quiet_b64 = base64.b64encode(audioop.lin2ulaw(quiet_pcm, 2)).decode("ascii")

    with TestClient(app, base_url="http://app.example.test") as client:
        with client.websocket_connect("/twilio/media-stream") as ws:
            ws.send_json({"event": "start", "start": {"streamSid": "MZ123"}})
            greeting = ws.receive_json()
            assert greeting["event"] == "media"
            assert greeting["streamSid"] == "MZ123"
            assert greeting["media"]["payload"]

            # Explicit barge_in clears greeting, then 12 speech + 52 silence frames -> 1 WAV utterance
            ws.send_json({"event": "barge_in"})
            barge = ws.receive_json()
            assert barge["event"] == "clear"
            assert barge["streamSid"] == "MZ123"
            for _ in range(12):
                ws.send_json({"event": "media", "media": {"payload": loud_b64}})
            for _ in range(52):
                ws.send_json({"event": "media", "media": {"payload": quiet_b64}})

            reply = ws.receive_json()
            assert reply["event"] == "media"
            assert reply["streamSid"] == "MZ123"
            ws.send_json({"event": "stop"})

    assert len(captured) == 1
    wav_bytes, mime = captured[0]
    assert mime == "audio/wav"
    assert wav_bytes[:4] == b"RIFF" and wav_bytes[8:12] == b"WAVE"


def test_twilio_voice_forwards_pre_pickup_call_metadata_parameters(monkeypatch, tmp_path):
    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path))
    from outsides.face.twilio import extract_call_metadata
    auth_token = "test-twilio-token"
    app = create_face_app(twilio_auth_token=auth_token)
    url = "https://app.example/twilio/voice"
    params = {
        "CallSid": "CA-META-1",
        "From": "+13235550199",
        "To": "+15550190132",
        "FromCity": "LOS ANGELES",
        "FromState": "CA",
        "FromCountry": "US",
        "StirVerstat": "TN-Validation-Passed-A",
        "IgnoredSecret": "should-not-forward",
    }
    meta = extract_call_metadata(params)
    assert "IgnoredSecret" not in meta
    assert meta["StirVerstat"] == "TN-Validation-Passed-A"
    assert meta["FromCity"] == "LOS ANGELES"

    sig = compute_twilio_signature(url, params, auth_token)
    with TestClient(app) as tc:
        resp = tc.post(
            "/twilio/voice",
            data=params,
            headers={
                "Host": "app.example",
                "X-Forwarded-Proto": "https",
                "X-Twilio-Signature": sig,
            },
        )
    assert resp.status_code == 200
    assert '<Parameter name="StirVerstat" value="TN-Validation-Passed-A"/>' in resp.text
    assert '<Parameter name="From" value="+13235550199"/>' in resp.text
    assert "IgnoredSecret" not in resp.text
