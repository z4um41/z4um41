"""Tests for the Unified Voice & Web Face outside."""
import asyncio
import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from outsides.common import ZaumOutsideClient
from outsides.face import compute_twilio_signature, create_face_app, create_pipeline, verify_twilio_signature
from outsides.face.twilio import send_sms


def test_face_pipeline_validation_refuses_unknown_mode():
    with pytest.raises(ValueError, match="Unsupported ZAUM_VOICE_PIPELINE"):
        create_pipeline("silently-broken-provider")


def test_face_web_ws_speaks_first_twilio_twiml_media_and_handoff():
    app = create_face_app(greeting="Hello from ZAUM")
    with TestClient(app) as client:
        html = client.get("/")
        assert html.status_code == 200
        assert 'id="being"' in html.text
        assert "Living presence" in html.text

        # Browser WebSocket speaks first immediately upon connect
        with client.websocket_connect("/ws/voice") as ws:
            first = ws.receive_json()
            assert first["type"] == "greeting"
            assert first["text"] == "Hello from ZAUM"

            ws.send_json({"type": "text", "text": "What is my schedule?"})
            reply = ws.receive_json()
            assert reply["type"] == "reply"
            assert "What is my schedule?" in reply["text"]
            assert reply["audio_b64"]

            ws.send_json({"type": "interrupt"})
            cleared = ws.receive_json()
            assert cleared["type"] == "clear"

        # Twilio Voice webhook returns TwiML Connect/Stream
        twiml = client.post("/twilio/voice", headers={"Host": "voice.zaum.local"})
        assert twiml.status_code == 200
        assert "<Connect><Stream url=\"ws://voice.zaum.local/twilio/media-stream\"/></Connect>" in twiml.text

        # Twilio Media Streams WS handles start, buffered mulaw chunks, barge-in, stop
        import audioop
        import struct
        loud_b64 = base64.b64encode(audioop.lin2ulaw(struct.pack("<" + "h" * 160, *([4000, -4000] * 80)), 2)).decode("ascii")
        quiet_b64 = base64.b64encode(audioop.lin2ulaw(b"\x00" * 320, 2)).decode("ascii")
        with client.websocket_connect("/twilio/media-stream") as tws:
            tws.send_json({"event": "connected"})
            assert tws.receive_json()["event"] == "session"
            tws.send_json({"event": "start", "start": {"streamSid": "MZ123"}})
            for _ in range(5):
                tws.send_json({"event": "media", "media": {"payload": loud_b64}})
            # Flush only after the configured silence window (20 ms per frame).
            import runtime_config
            for _ in range(runtime_config.being("face")["twilio_voice"]["silence_chunks_to_flush"]):
                tws.send_json({"event": "media", "media": {"payload": quiet_b64}})
            out_media = tws.receive_json()
            assert out_media["event"] == "media"
            assert out_media["streamSid"] == "MZ123"
            tws.send_json({"event": "barge_in"})
            assert tws.receive_json()["event"] == "clear"
            tws.send_json({"event": "stop"})

        # Standalone handoff returns explicit 501
        h = client.post("/v1/face/handoff", json={"caller_name": "Alex", "caller_phone": "+15551234", "invited_by": "the human"})
        assert h.status_code == 501


def test_face_turn_audio_realtime_and_gated_sms():
    model_calls = []
    sms_sent = []
    decision = "pending"

    def api_handler(request: httpx.Request):
        if request.url.path == "/v1/model-calls":
            body = json.loads(request.content)
            model_calls.append(body["kind"])
            if body["kind"] == "realtime_session":
                return httpx.Response(200, json={"call_id": 1, "client_secret": {"value": "ek_test"}})
            if body["kind"] == "audio_transcribe":
                return httpx.Response(200, json={"call_id": 2, "text": "please text alice"})
            if body["kind"] == "audio_speak":
                return httpx.Response(200, json={"call_id": 3, "audio_b64": "AQID", "mime_type": "audio/mpeg"})
        if request.url.path == "/v1/dialogue":
            return httpx.Response(200, json={"event_id": "$face-1"})
        if request.url.path == "/v1/credentials/twilio/releases":
            return httpx.Response(200, json={"version": 1, "value": {"account_sid": "AC1", "auth_token": "tok-sec", "from": "+1000"}})
        if request.url.path == "/v1/outside/action-requests":
            return httpx.Response(200, json={"request_id": "req-sms-1", "decision": decision})
        if request.url.path == "/v1/outside/actions":
            return httpx.Response(200, json={"receipt_id": 2})
        raise AssertionError(request.url.path)

    async def fake_twilio_send(secret, to, body):
        sms_sent.append((secret["account_sid"], to, body))
        return {"sid": "SM123"}

    async def run():
        nonlocal decision
        async with httpx.AsyncClient(transport=httpx.MockTransport(api_handler)) as http:
            client = ZaumOutsideClient("http://zaum-api", token_supplier=lambda: "face-tok", http=http)

            turn_pipe = create_pipeline("turn_audio", client=client)
            turn_res = await turn_pipe.handle_audio(b"raw-pcm", mime_type="audio/wav")
            assert turn_res.user_text == "please text alice"
            assert turn_res.audio_b64 == "AQID"
            assert model_calls == ["audio_transcribe", "audio_speak"]

            rt_pipe = create_pipeline("realtime", client=client)
            sess = await rt_pipe.start_session()
            assert sess["realtime_session"]["client_secret"]["value"] == "ek_test"

            r1 = await send_sms(client, request_event_id="$req-sms", to="+15559999", body="Hi", transport_send=fake_twilio_send)
            assert r1["status"] == "pending" and sms_sent == []

            decision = "allow"
            r2 = await send_sms(client, request_event_id="$req-sms", to="+15559999", body="Hi", transport_send=fake_twilio_send)
            assert r2["status"] == "executed" and len(sms_sent) == 1

    asyncio.run(run())


def test_twilio_webhook_signature_verification_and_enforcement(monkeypatch):
    secret = "twilio-auth-secret-123"
    url = "http://voice.zaum.local/twilio/sms"
    params = {"From": "+15550101", "Body": "hello", "SmsMessageSid": "SM999"}
    sig = compute_twilio_signature(url, params, secret)

    assert verify_twilio_signature(url, params, sig, secret) is True
    assert verify_twilio_signature(url, params, "bad-signature", secret) is False
    assert verify_twilio_signature(url, params, "", secret) is False
    assert verify_twilio_signature(url, {"From": "+15550101"}, sig, secret) is False

    # Enforce when ZAUM_TWILIO_AUTH_TOKEN is set
    monkeypatch.setenv("ZAUM_TWILIO_AUTH_TOKEN", secret)
    app = create_face_app()
    with TestClient(app) as tc:
        # Missing signature -> 403
        assert tc.post("/twilio/voice", headers={"Host": "voice.zaum.local"}).status_code == 403
        assert tc.post("/twilio/sms", headers={"Host": "voice.zaum.local"}, data=params).status_code == 403

        # Wrong signature -> 403
        assert tc.post(
            "/twilio/sms",
            headers={"Host": "voice.zaum.local", "X-Twilio-Signature": "wrong"},
            data=params,
        ).status_code == 403

        # Valid signature -> 200
        voice_sig = compute_twilio_signature("http://voice.zaum.local/twilio/voice", {}, secret)
        ok_voice = tc.post(
            "/twilio/voice",
            headers={"Host": "voice.zaum.local", "X-Twilio-Signature": voice_sig},
        )
        assert ok_voice.status_code == 200
        assert "<Connect><Stream" in ok_voice.text

        ok_sms = tc.post(
            "/twilio/sms",
            headers={"Host": "voice.zaum.local", "X-Twilio-Signature": sig},
            data=params,
        )
        assert ok_sms.status_code == 200

    # Local dev without ZAUM_TWILIO_AUTH_TOKEN allows unsigned webhooks
    monkeypatch.delenv("ZAUM_TWILIO_AUTH_TOKEN", raising=False)
    app_dev = create_face_app()
    with TestClient(app_dev) as tc:
        assert tc.post("/twilio/voice", headers={"Host": "voice.zaum.local"}).status_code == 200



def test_face_visitor_isolation(tmp_path):
    from outsides.face.brain import PersonalFaceBrain

    owner_brain = PersonalFaceBrain(memory_dir=tmp_path)
    app = create_face_app(brain=owner_brain)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/voice?mode=contextual&visitor_id=alice_01") as ws_a:
            ready_a = ws_a.receive_json()
            assert ready_a["type"] == "ready"
            assert ready_a["history"] == []
            ws_a.send_json({"type": "text", "text": "my name is Alice"})
            reply_a = ws_a.receive_json()
            assert reply_a["type"] == "reply"

        with client.websocket_connect("/ws/voice?mode=contextual&visitor_id=bob_02") as ws_b:
            ready_b = ws_b.receive_json()
            assert ready_b["type"] == "ready"
            assert ready_b["history"] == []

        # Owner brain remains untouched by public visitors
        assert owner_brain.turns == []
        assert (tmp_path / "visitors" / "alice_01" / "turns.jsonl").is_file()



def test_face_openai_compatible_custom_llm_keyless_ephemeral_jwt():
    """Fail-closed Custom LLM endpoint using ephemeral in-RAM Ed25519 JWTs (zero static secrets)."""
    app = create_face_app(
        greeting="Hello",
        owner_verifier=lambda headers: headers.get("x-test-owner") == "yes",
    )
    with TestClient(app) as client:
        # Fail-closed by default: missing token is rejected with 401
        unauth = client.post(
            "/v1/face/chat/completions",
            json={"model": "zaum", "messages": [{"role": "user", "content": "hi"}], "stream": False},
        )
        assert unauth.status_code == 401

        # Public JWKS exposes the ephemeral Ed25519 public key
        jwks_res = client.get("/v1/face/.well-known/jwks.json")
        assert jwks_res.status_code == 200
        keys = jwks_res.json()["keys"]
        assert len(keys) == 1
        assert keys[0]["kty"] == "OKP"
        assert keys[0]["crv"] == "Ed25519"
        assert keys[0]["alg"] == "EdDSA"

        # Unauthenticated caller can only mint an isolated visitor session token (never owner)
        vis_res = client.post("/v1/face/voice-session", json={"visitor_id": "car-guest"})
        assert vis_res.status_code == 200
        vis_data = vis_res.json()
        assert vis_data["subject"] == "visitor:car-guest"
        extra_body = vis_data["custom_llm_extra_body"]
        assert "zaum_session_token" in extra_body

        # Authenticated owner mints an owner-scoped ephemeral token
        owner_res = client.post("/v1/face/voice-session", headers={"X-Test-Owner": "yes"}, json={})
        assert owner_res.status_code == 200
        assert owner_res.json()["subject"] == "owner"

        # Non-streaming JSON response using custom_llm_extra_body token
        res = client.post(
            "/v1/face/chat/completions",
            json={
                "model": "zaum",
                "messages": [{"role": "user", "content": "check schedule"}],
                "stream": False,
                **extra_body,
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["object"] == "chat.completion"
        assert "check schedule" in data["choices"][0]["message"]["content"]

        # Streaming SSE response (ElevenLabs Conversational AI Custom LLM format)
        sres = client.post(
            "/v1/face/chat/completions",
            json={
                "model": "zaum",
                "messages": [{"role": "user", "content": "stream test"}],
                "stream": True,
                **owner_res.json()["custom_llm_extra_body"],
            },
        )
        assert sres.status_code == 200
        assert "text/event-stream" in sres.headers["content-type"]
        assert "stream test" in sres.text
        assert "data: [DONE]" in sres.text


def test_face_custom_llm_oidc_jwks_and_mtls(monkeypatch):
    """Service-to-service OIDC/Private-Key JWT via JWKS + Caddy mTLS enforcement."""
    import time
    import jwt as pyjwt
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from outsides.face.voice_auth import OIDCJWKSVerifier

    gateway_priv = Ed25519PrivateKey.generate()
    gateway_pub = gateway_priv.public_key()

    class _FakeSigningKey:
        def __init__(self, key):
            self.key = key

    class _FakeJWKClient:
        def get_signing_key_from_jwt(self, _token: str):
            return _FakeSigningKey(gateway_pub)

    oidc = OIDCJWKSVerifier(
        jwks_url="https://idp.example.test/.well-known/jwks.json",
        issuer="https://idp.example.test",
        audience="https://face.example.test/v1/face/chat/completions",
        jwk_client=_FakeJWKClient(),
    )
    monkeypatch.setenv("ZAUM_CUSTOM_LLM_REQUIRE_MTLS", "1")
    monkeypatch.setenv("ZAUM_CUSTOM_LLM_MTLS_ALLOWED_SUBJECTS", "CN=voice-gateway.example.test")

    app = create_face_app(greeting="Hello", oidc_verifier=oidc)
    now = int(time.time())
    oidc_jwt = pyjwt.encode(
        {
            "iss": "https://idp.example.test",
            "aud": "https://face.example.test/v1/face/chat/completions",
            "sub": "elevenlabs-workspace",
            "iat": now,
            "exp": now + 300,
        },
        gateway_priv,
        algorithm="EdDSA",
    )

    with TestClient(app) as client:
        # Missing mTLS client cert header -> 401
        r1 = client.post(
            "/v1/face/chat/completions",
            headers={"Authorization": f"Bearer {oidc_jwt}"},
            json={"model": "zaum", "messages": [{"role": "user", "content": "hi"}], "stream": False},
        )
        assert r1.status_code == 401

        # Wrong mTLS client cert subject -> 403
        r2 = client.post(
            "/v1/face/chat/completions",
            headers={
                "Authorization": f"Bearer {oidc_jwt}",
                "X-Client-Cert-Subject": "CN=untrusted.example.test",
            },
            json={"model": "zaum", "messages": [{"role": "user", "content": "hi"}], "stream": False},
        )
        assert r2.status_code == 403

        # Valid mTLS cert but missing OIDC bearer JWT -> 401
        r3 = client.post(
            "/v1/face/chat/completions",
            headers={"X-Client-Cert-Subject": "CN=voice-gateway.example.test"},
            json={"model": "zaum", "messages": [{"role": "user", "content": "hi"}], "stream": False},
        )
        assert r3.status_code == 401

        # Both mTLS cert + valid OIDC/JWKS JWT -> 200
        r4 = client.post(
            "/v1/face/chat/completions",
            headers={
                "Authorization": f"Bearer {oidc_jwt}",
                "X-Client-Cert-Subject": "CN=voice-gateway.example.test",
            },
            json={"model": "zaum", "messages": [{"role": "user", "content": "hello mtls"}], "stream": False},
        )
        assert r4.status_code == 200
        assert "hello mtls" in r4.json()["choices"][0]["message"]["content"]


def test_face_conversational_voice_tools_design_clone_and_v3_tags(tmp_path):
    """Owner brain can list/configure/design/clone voices live; visitors stay isolated."""
    import asyncio
    import json
    import httpx
    from outsides.face.brain import PersonalFaceBrain
    from outsides.face.elevenlabs import ElevenLabsVoicePipeline, strip_audio_tags

    seen_requests: list[tuple[str, str, dict]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/v1/voices"):
            seen_requests.append(("GET", path, {}))
            return httpx.Response(
                200,
                json={
                    "voices": [
                        {"voice_id": "v_warm", "name": "Warm Host", "category": "premade", "description": "Warm calm voice", "labels": {"accent": "american"}},
                        {"voice_id": "v_dry", "name": "Dry Wit", "category": "premade", "description": "Deadpan voice", "labels": {"accent": "british"}},
                    ]
                },
            )
        if request.method == "POST" and path.endswith("/v1/text-to-voice/create-previews"):
            body = json.loads(request.content.decode("utf-8"))
            seen_requests.append(("POST", path, body))
            return httpx.Response(200, json={"previews": [{"generated_voice_id": "gen_preview_1", "audio_base_64": "AAAA"}]})
        if request.method == "POST" and path.endswith("/v1/text-to-voice/create"):
            body = json.loads(request.content.decode("utf-8"))
            seen_requests.append(("POST", path, body))
            return httpx.Response(200, json={"voice_id": "v_designed_99"})
        if request.method == "POST" and path.endswith("/v1/voices/add"):
            seen_requests.append(("POST", path, {"multipart": True}))
            return httpx.Response(200, json={"voice_id": "v_cloned_owner"})
        if request.method == "POST" and "/v1/text-to-speech/" in path:
            body = json.loads(request.content.decode("utf-8"))
            seen_requests.append(("POST", path, body))
            return httpx.Response(200, content=b"FAKE_MP3_BYTES")
        return httpx.Response(404, json={"detail": "not found"})

    owner_brain = PersonalFaceBrain(memory_dir=tmp_path, provider=None)
    pipeline = ElevenLabsVoicePipeline(
        api_key="test-el-key",
        voice_id="v_initial",
        brain=owner_brain,
        memory_dir=tmp_path,
        transport=httpx.MockTransport(_handler),
    )

    # Owner brain sees all 4 voice tools; isolated visitor brain sees none of them
    owner_tool_names = {t["name"] for t in owner_brain._anthropic_tool_schemas()}
    assert {"list_voices", "configure_voice", "design_voice", "clone_owner_voice"}.issubset(owner_tool_names)
    visitor_brain = owner_brain.for_visitor("public-guest")
    visitor_tool_names = {t["name"] for t in visitor_brain._anthropic_tool_schemas()}
    assert visitor_tool_names.isdisjoint({"list_voices", "configure_voice", "design_voice", "clone_owner_voice"})

    async def _run():
        # 1. list_voices
        listed = await owner_brain._execute_tool("list_voices", {"limit": 10})
        assert len(listed["voices"]) == 2
        assert listed["voices"][0]["voice_id"] == "v_warm"

        # 2. configure_voice -> switch to eleven_v3 + expressive settings + persist
        cfg = await owner_brain._execute_tool(
            "configure_voice",
            {"voice_id": "v_warm", "model_id": "eleven_v3", "stability": 0.35, "speed": 1.05, "style": 0.4},
        )
        assert cfg["status"] == "updated"
        assert cfg["model_id"] == "eleven_v3"
        assert cfg["v3_audio_tags_active"] is True
        assert (tmp_path / "voice_config.json").is_file()

        # Synthesize sends voice_settings + eleven_v3; caption helper strips [whispers]
        await pipeline.synthesize("[whispers] Hey, this is a test [laughs]")
        tts_call = seen_requests[-1]
        assert "/v1/text-to-speech/v_warm" in tts_call[1]
        assert tts_call[2]["model_id"] == "eleven_v3"
        assert tts_call[2]["voice_settings"]["stability"] == 0.35
        assert tts_call[2]["voice_settings"]["speed"] == 1.05
        assert strip_audio_tags("[whispers] Hey, this is a test [laughs]") == "Hey, this is a test"

        # 3. design_voice from natural language description -> auto-switches
        designed = await owner_brain._execute_tool(
            "design_voice",
            {
                "voice_name": "Late Night Radio",
                "voice_description": "A dry, raspy late-night radio host with a relaxed Pacific Northwest cadence.",
            },
        )
        assert designed["status"] == "designed"
        assert designed["voice_id"] == "v_designed_99"
        assert pipeline.voice_id == "v_designed_99"

        # 4. clone_owner_voice -> needs audio first, then succeeds after owner sample recorded
        no_audio = await owner_brain._execute_tool("clone_owner_voice", {"name": "My Clone"})
        assert no_audio["status"] == "needs_audio_sample"

        pipeline.record_owner_audio_sample(b"RIFF....WAVEfmt ", mime_type="audio/wav")
        cloned = await owner_brain._execute_tool("clone_owner_voice", {"name": "My Clone"})
        assert cloned["status"] == "cloned"
        assert cloned["voice_id"] == "v_cloned_owner"
        assert pipeline.voice_id == "v_cloned_owner"

    asyncio.run(_run())


def test_face_brain_persists_tool_notes_and_handles_elevenlabs_403(tmp_path):
    """Tool outcomes survive into subsequent turn context so the model never gaslights itself; 403 is graceful."""
    import asyncio
    import httpx
    from outsides.face.brain import BrainTurn, PersonalFaceBrain
    from outsides.face.elevenlabs import ElevenLabsVoicePipeline

    def _forbidden_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": "missing permission"})

    owner_brain = PersonalFaceBrain(memory_dir=tmp_path, provider=None)
    pipeline = ElevenLabsVoicePipeline(
        api_key="test-el-key",
        voice_id="v_initial",
        brain=owner_brain,
        memory_dir=tmp_path,
        transport=httpx.MockTransport(_forbidden_handler),
    )

    async def _run():
        res = await pipeline.design_voice(
            voice_description="A playful cat boy voice with bright energetic cadence.",
            voice_name="Cat Boy",
        )
        assert res["status"] == "error"
        assert res["http_status"] == 403
        assert "voices_write" in res["message"]

    asyncio.run(_run())

    note = owner_brain._summarize_tool_note("design_voice", {"status": "error", "message": "HTTP 403"})
    assert "design_voice->error" in note
    turn = BrainTurn(
        turn_id="turn-000001-a",
        role="assistant",
        text="That didn't go through.",
        timestamp="2026-12-18T19:48:13+00:00",
        tool_notes=(note,),
    )
    owner_brain.turns.append(turn)
    owner_brain.turns.append(
        BrainTurn(
            turn_id="turn-000002-u",
            role="user",
            text="What happened?",
            timestamp="2026-12-18T19:48:20+00:00",
        )
    )
    msgs = owner_brain._recent_messages("turn-000002-u")
    assert "Tool actions performed on that turn" in msgs[0]["content"]
    assert "design_voice->error" in msgs[0]["content"]
    assert BrainTurn.from_dict(turn.to_dict()).tool_notes == (note,)
