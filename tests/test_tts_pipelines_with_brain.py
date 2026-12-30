"""The OpenAI and local speech pipelines must handle a real BrainReply, with and without tool notes."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from outsides.face.brain import BrainReply
from outsides.face.local_tts import LocalTTSVoicePipeline
from outsides.face.openai_tts import OpenAITTSVoicePipeline


class _Brain:
    def __init__(self, reply: BrainReply):
        self.reply = reply

    async def respond(self, text):
        return self.reply


def _audio(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"AUDIO", headers={"content-type": "audio/mpeg"})


def _pipeline(kind: str, brain: _Brain):
    transport = httpx.MockTransport(_audio)
    if kind == "openai_tts":
        return OpenAITTSVoicePipeline(api_key="sk-test-fake-key", transport=transport, brain=brain)  # hygiene: allow
    return LocalTTSVoicePipeline(tts_url="http://tts.test/v1/audio/speech", transport=transport, brain=brain)


@pytest.mark.parametrize("kind", ["openai_tts", "local_tts"])
def test_reply_without_tool_notes(kind):
    reply = BrainReply(text="Hello.", provider="openai", model="m", rung=3)
    turn = asyncio.run(_pipeline(kind, _Brain(reply)).handle_text("hi"))

    assert turn.reply_text == "Hello."
    assert turn.meta["provider"] == "openai" and "tool_notes" not in turn.meta
    assert turn.audio_b64


@pytest.mark.parametrize("kind", ["openai_tts", "local_tts"])
def test_reply_with_tool_notes(kind):
    reply = BrainReply(text="Done.", provider="openai", model="m", rung=3, tool_notes=("remember_fact: saved",))
    turn = asyncio.run(_pipeline(kind, _Brain(reply)).handle_text("remember this"))

    assert turn.meta["tool_notes"] == ("remember_fact: saved",)
