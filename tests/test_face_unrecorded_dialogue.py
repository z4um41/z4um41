"""A dialogue post that fails while a brain answers must be logged, never discarded silently."""
from __future__ import annotations

import asyncio
import logging

import httpx

from outsides.common import ZaumAPIError
from outsides.face.elevenlabs import ElevenLabsVoicePipeline


class _RefusingClient:
    async def post_dialogue(self, text, *, transaction_id=None):
        raise ZaumAPIError(status=403, code="outside-registration", detail="Outside identity is not registered")


class _Reply:
    text = "Hello."
    meta = {"provider": "test"}


class _Brain:
    memory_dir = None

    async def respond(self, text):
        return _Reply()


def _pipeline(monkeypatch, tmp_path, *, brain):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-key")  # hygiene: allow
    monkeypatch.delenv("ELEVENLABS_MODEL_ID", raising=False)
    audio = httpx.MockTransport(lambda request: httpx.Response(200, content=b"ID3", headers={"content-type": "audio/mpeg"}))
    return ElevenLabsVoicePipeline(client=_RefusingClient(), brain=brain, transport=audio, memory_dir=tmp_path)


def test_refused_dialogue_post_is_logged_and_the_brain_still_answers(monkeypatch, tmp_path, caplog):
    pipe = _pipeline(monkeypatch, tmp_path, brain=_Brain())
    with caplog.at_level(logging.WARNING, logger="zaum.face.elevenlabs"):
        turn = asyncio.run(pipe.handle_text("hi", txn_id="t-1"))

    assert turn.reply_text == "Hello."
    assert "receipt" not in turn.meta
    [record] = [r for r in caplog.records if r.name == "zaum.face.elevenlabs"]
    assert "not recorded in Matrix" in record.getMessage()
    assert "outside-registration" in record.getMessage() and "403" in record.getMessage()


def test_refused_dialogue_post_without_a_brain_still_raises(monkeypatch, tmp_path):
    pipe = _pipeline(monkeypatch, tmp_path, brain=None)
    try:
        asyncio.run(pipe.handle_text("hi", txn_id="t-2"))
    except ZaumAPIError as error:
        assert error.code == "outside-registration"
    else:
        raise AssertionError("a refused dialogue post with no brain must not be hidden")
