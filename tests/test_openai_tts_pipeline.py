"""Tests for the explicit OpenAI TTS alt voice pipeline (mp3 + Twilio ulaw_8000)."""
from __future__ import annotations

import asyncio
import base64
import json
import struct

import httpx
import pytest

from outsides.face.openai_tts import OpenAITTSVoicePipeline, pcm24k_to_ulaw8k
from outsides.face.pipeline import VALID_PIPELINES, create_pipeline


def _make_sine_pcm24k(samples: int = 2400) -> bytes:
    return b"".join(struct.pack("<h", 1000 if (i // 20) % 2 == 0 else -1000) for i in range(samples))


def test_openai_tts_listed_in_valid_pipelines():
    assert "openai_tts" in VALID_PIPELINES


def test_openai_tts_requires_api_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        OpenAITTSVoicePipeline()


def test_create_pipeline_builds_openai_tts(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    p = create_pipeline("openai_tts")
    assert isinstance(p, OpenAITTSVoicePipeline)
    assert p.mode == "openai_tts"


def test_pcm24k_to_ulaw8k_downsamples_by_three():
    pcm = _make_sine_pcm24k(2400)  # 0.1s at 24kHz -> ~800 bytes at 8kHz ulaw
    ulaw = pcm24k_to_ulaw8k(pcm)
    assert 790 <= len(ulaw) <= 810


def test_synthesize_ulaw_and_mp3():
    seen_payloads: list[dict[str, object]] = []
    pcm = _make_sine_pcm24k(2400)

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if body["response_format"] == "pcm":
            return httpx.Response(200, content=pcm)
        return httpx.Response(200, content=b"FAKE_MP3_BYTES")

    pipe = OpenAITTSVoicePipeline(
        api_key="test-key",
        voice="nova",
        model="gpt-4o-mini-tts",
        transport=httpx.MockTransport(handler),
    )

    ulaw_b64, ulaw_mime = asyncio.run(pipe.synthesize("Hey there.", output_format="ulaw_8000"))
    assert ulaw_mime == "audio/mulaw"
    ulaw_bytes = base64.b64decode(ulaw_b64)
    assert 790 <= len(ulaw_bytes) <= 810
    assert seen_payloads[0]["response_format"] == "pcm"
    assert seen_payloads[0]["voice"] == "nova"

    mp3_b64, mp3_mime = asyncio.run(pipe.synthesize("Hey there.", output_format="mp3"))
    assert mp3_mime == "audio/mpeg"
    assert base64.b64decode(mp3_b64) == b"FAKE_MP3_BYTES"
    assert seen_payloads[1]["response_format"] == "mp3"
