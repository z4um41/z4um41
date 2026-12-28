"""Tests for the explicit ElevenLabs voice pipeline across WebSocket and Twilio Media Streams."""
import asyncio
import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from outsides.common import ZaumOutsideClient
from outsides.face import ElevenLabsVoicePipeline, VALID_PIPELINES, create_face_app, create_pipeline
from outsides.face.elevenlabs import DEFAULT_ELEVENLABS_MODEL_ID, DEFAULT_ELEVENLABS_VOICE_ID


def test_elevenlabs_pipeline_in_valid_modes_and_requires_api_key(monkeypatch):
    assert "elevenlabs" in VALID_PIPELINES
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    with pytest.raises(ValueError, match="ELEVENLABS_API_KEY"):
        ElevenLabsVoicePipeline()
    with pytest.raises(ValueError, match="ELEVENLABS_API_KEY"):
        create_pipeline("elevenlabs")


def test_elevenlabs_pipeline_env_defaults_and_synthesis(monkeypatch):
    calls: list[dict] = []

    def el_handler(request: httpx.Request) -> httpx.Response:
        calls.append({
            "method": request.method,
            "url": str(request.url),
            "api_key": request.headers.get("xi-api-key"),
            "body": json.loads(request.content.decode("utf-8")),
        })
        fmt = request.url.params.get("output_format", "")
        if fmt == "ulaw_8000":
            return httpx.Response(200, content=b"\xff\x00\xfe\x01", headers={"content-type": "audio/mulaw"})
        return httpx.Response(200, content=b"ID3-MP3-BYTES", headers={"content-type": "audio/mpeg"})

    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-key")
    monkeypatch.delenv("ELEVENLABS_VOICE_ID", raising=False)
    monkeypatch.delenv("ELEVENLABS_MODEL_ID", raising=False)

    pipe = ElevenLabsVoicePipeline(
        greeting="Welcome to ZAUM",
        transport=httpx.MockTransport(el_handler),
    )
    assert pipe.voice_id == DEFAULT_ELEVENLABS_VOICE_ID
    assert pipe.model_id == DEFAULT_ELEVENLABS_MODEL_ID

    async def run():
        session = await pipe.start_session()
        assert session["mode"] == "elevenlabs"
        assert session["greeting"] == "Welcome to ZAUM"
        assert session["audio_mime"] == "audio/mpeg"
        assert base64.b64decode(session["audio_b64"]) == b"ID3-MP3-BYTES"

        turn = await pipe.handle_text("hello standalone")
        assert turn.user_text == "hello standalone"
        assert "hello standalone" in turn.reply_text
        assert turn.audio_mime == "audio/mpeg"
        assert base64.b64decode(turn.audio_b64) == b"ID3-MP3-BYTES"

        mulaw_turn = await pipe.handle_audio(b"caller speech", mime_type="audio/mulaw")
        assert mulaw_turn.user_text == "caller speech"
        assert mulaw_turn.audio_mime == "audio/mulaw"
        assert base64.b64decode(mulaw_turn.audio_b64) == b"\xff\x00\xfe\x01"

    asyncio.run(run())

    assert len(calls) == 3
    assert calls[0]["api_key"] == "el-test-key"
    assert f"/v1/text-to-speech/{DEFAULT_ELEVENLABS_VOICE_ID}?output_format=mp3_22050_32" in calls[0]["url"]
    assert calls[0]["body"] == {"text": "Welcome to ZAUM", "model_id": DEFAULT_ELEVENLABS_MODEL_ID}
    assert "output_format=ulaw_8000" in calls[2]["url"]


def test_elevenlabs_pipeline_posts_dialogue_when_client_configured():
    dialogue_posts: list[dict] = []

    def api_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/dialogue":
            body = json.loads(request.content.decode("utf-8"))
            dialogue_posts.append(body)
            return httpx.Response(200, json={"event_id": "$el-ev-1"})
        raise AssertionError(request.url.path)

    def el_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"MP3-REPLY")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(api_handler)) as http:
            client = ZaumOutsideClient("http://zaum-api", token_supplier=lambda: "tok", http=http)
            pipe = ElevenLabsVoicePipeline(
                client=client,
                api_key="el-key",
                voice_id="custom-voice",
                model_id="eleven_multilingual_v2",
                transport=httpx.MockTransport(el_handler),
            )
            turn = await pipe.handle_text("check my inbox", txn_id="txn-el-1")
            assert turn.meta == {"receipt": {"event_id": "$el-ev-1"}}
            assert "$el-ev-1" in turn.reply_text
            assert base64.b64decode(turn.audio_b64) == b"MP3-REPLY"

    asyncio.run(run())
    assert dialogue_posts == [{"body": "check my inbox", "transaction_id": "txn-el-1"}]


def test_elevenlabs_ws_voice_and_twilio_media_stream_ulaw():
    requested_formats: list[str] = []

    fake_ulaw = b"\xff" * 8000  # 1.0s of 8kHz mu-law so barge-in fires deterministically

    def el_handler(request: httpx.Request) -> httpx.Response:
        fmt = request.url.params.get("output_format", "")
        requested_formats.append(fmt)
        if fmt == "ulaw_8000":
            return httpx.Response(200, content=fake_ulaw)
        return httpx.Response(200, content=b"MP3AUDIO")

    pipe = ElevenLabsVoicePipeline(
        greeting="Hello via ElevenLabs",
        api_key="el-key",
        voice_id="voice123",
        transport=httpx.MockTransport(el_handler),
    )
    app = create_face_app(pipeline=pipe)

    with TestClient(app) as tc:
        assert tc.get("/healthz").json() == {"status": "alive", "pipeline": "elevenlabs"}

        with tc.websocket_connect("/ws/voice") as ws:
            first = ws.receive_json()
            assert first["type"] == "greeting"
            assert first["audio_mime"] == "audio/mpeg"
            assert base64.b64decode(first["audio_b64"]) == b"MP3AUDIO"

            ws.send_json({"type": "text", "text": "ping"})
            reply = ws.receive_json()
            assert reply["type"] == "reply"
            assert reply["audio_mime"] == "audio/mpeg"
            assert base64.b64decode(reply["audio_b64"]) == b"MP3AUDIO"

        import audioop
        import struct
        loud_b64 = base64.b64encode(audioop.lin2ulaw(struct.pack("<" + "h" * 160, *([4000, -4000] * 80)), 2)).decode("ascii")
        quiet_b64 = base64.b64encode(audioop.lin2ulaw(b"\x00" * 320, 2)).decode("ascii")
        with tc.websocket_connect("/twilio/media-stream") as tws:
            tws.send_json({"event": "connected"})
            sess = tws.receive_json()
            assert sess["event"] == "session"
            assert sess["audio_mime"] == "audio/mulaw"

            tws.send_json({"event": "start", "start": {"streamSid": "MZ-EL-1"}})
            greet = tws.receive_json()
            assert greet["event"] == "media"
            assert greet["streamSid"] == "MZ-EL-1"
            assert base64.b64decode(greet["media"]["payload"]) == fake_ulaw

            for _ in range(5):
                tws.send_json({"event": "media", "media": {"payload": loud_b64}})
            clear = tws.receive_json()
            assert clear["event"] == "clear"
            # Flush only after the configured silence window (20 ms per frame).
            import runtime_config
            for _ in range(runtime_config.being("face")["twilio_voice"]["silence_chunks_to_flush"]):
                tws.send_json({"event": "media", "media": {"payload": quiet_b64}})
            out = tws.receive_json()
            assert out["event"] == "media"
            assert out["streamSid"] == "MZ-EL-1"
            assert base64.b64decode(out["media"]["payload"]) == fake_ulaw
            tws.send_json({"event": "stop"})

    assert requested_formats == ["mp3_22050_32", "mp3_22050_32", "ulaw_8000", "ulaw_8000"]


def test_elevenlabs_stream_synthesize_yields_chunks_immediately():
    import asyncio
    seen_urls: list[str] = []

    def stream_handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, content=b"A" * 160 + b"B" * 160)

    pipe = ElevenLabsVoicePipeline(
        api_key="el-key",
        voice_id="voice123",
        transport=httpx.MockTransport(stream_handler),
    )

    async def collect():
        chunks = []
        async for chunk, mime in pipe.stream_synthesize("Hello!", output_format="ulaw_8000", chunk_size=160):
            chunks.append((chunk, mime))
        return chunks

    chunks = asyncio.run(collect())
    assert len(chunks) == 2
    assert chunks[0] == (b"A" * 160, "audio/mulaw")
    assert chunks[1] == (b"B" * 160, "audio/mulaw")
    assert "/stream?" in seen_urls[0]
    assert "optimize_streaming_latency=4" in seen_urls[0]


def test_face_brain_routes_to_openrouter_models():
    import asyncio
    from outsides.face.brain import PersonalFaceBrain

    seen: list[dict] = []

    def or_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
        seen.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hi from OpenRouter."}}]})

    brain = PersonalFaceBrain(
        provider="openrouter",
        model="google/gemini-2.5-flash",
        openrouter_api_key="or-test-key",
        transport=httpx.MockTransport(or_handler),
    )
    reply = asyncio.run(brain.respond("Testing openrouter."))
    assert reply.provider == "openrouter"
    assert reply.model == "google/gemini-2.5-flash"
    assert reply.text == "Hi from OpenRouter."
    assert seen[0]["model"] == "google/gemini-2.5-flash"
