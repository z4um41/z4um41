"""Tests for incremental OpenAI SSE streaming into sentence-chunked TTS."""
from __future__ import annotations

import asyncio
import json

import httpx

from outsides.face.brain import OPENAI_CHAT_URL, PersonalFaceBrain
from outsides.face.twilio import pop_speakable_chunk


def _sse_body(events: list[dict]) -> bytes:
    lines = [f"data: {json.dumps(ev)}\n\n" for ev in events]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode("utf-8")


def test_pop_speakable_chunk_sentence_and_clause_boundaries():
    seg, rest = pop_speakable_chunk("Hello world")
    assert seg == ""
    assert rest == "Hello world"

    seg, rest = pop_speakable_chunk("Hello world. Next sentence")
    assert seg == "Hello world."
    assert rest == "Next sentence"

    seg, rest = pop_speakable_chunk("Really? Yes!")
    assert seg == "Really?"
    assert rest == "Yes!"

    # Clause split triggers once buffer reaches min_clause_chars
    long_clause = "This is a fairly long opening clause for streaming speech, and it continues here"
    seg, rest = pop_speakable_chunk(long_clause, min_clause_chars=65)
    assert seg == "This is a fairly long opening clause for streaming speech,"
    assert rest == "and it continues here"

    seg, rest = pop_speakable_chunk("trailing tail", final=True)
    assert seg == "trailing tail"
    assert rest == ""


def test_openai_sse_streaming_emits_deltas_and_assembles_tool_calls(tmp_path):
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        body = json.loads(request.content.decode("utf-8"))
        assert body.get("stream") is True
        if call_count == 1:
            # Round 1: stream a tool call split across two SSE deltas.
            events = [
                {
                    "choices": [{
                        "delta": {
                            "tool_calls": [{
                                "index": 0,
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "search_memory", "arguments": '{"que'},
                            }]
                        }
                    }]
                },
                {
                    "choices": [{
                        "delta": {
                            "tool_calls": [{
                                "index": 0,
                                "function": {"arguments": 'ry": "test"}'},
                            }]
                        }
                    }]
                },
            ]
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse_body(events),
            )
        # Round 2: stream spoken answer deltas.
        events = [
            {"choices": [{"delta": {"content": "Got it. "}}]},
            {"choices": [{"delta": {"content": "Memory checked."}}]},
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_sse_body(events),
        )

    brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        provider="openai",
        model="gpt-4.1",
        openai_api_key="sk-test-fake-key",  # hygiene: synthetic unit test key
        transport=httpx.MockTransport(handler),
    )
    deltas: list[str] = []
    brain._stream_text_cb = deltas.append
    out = asyncio.run(
        brain._call_openai_compat(
            OPENAI_CHAT_URL,
            "system",
            [{"role": "user", "content": "check memory"}],
            tools=brain._openai_tool_schemas(is_owner=True),
            owner_approved=True,
        )
    )
    assert out == "Got it. Memory checked."
    assert deltas == ["Got it. ", "Memory checked."]
    assert call_count == 2


def test_openai_stream_cb_falls_back_cleanly_for_json_response(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"choices": [{"message": {"role": "assistant", "content": "Plain JSON reply."}}]},
        )

    brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        provider="openai",
        model="gpt-4.1",
        openai_api_key="sk-test-fake-key",  # hygiene: synthetic unit test key
        transport=httpx.MockTransport(handler),
    )
    deltas: list[str] = []
    brain._stream_text_cb = deltas.append
    out = asyncio.run(
        brain._call_openai_compat(
            OPENAI_CHAT_URL,
            "system",
            [{"role": "user", "content": "hi"}],
        )
    )
    assert out == "Plain JSON reply."
    assert deltas == []


def test_presence_cue_cache_warms_rotates_and_keys_by_voice():
    import base64
    from outsides.face import twilio

    calls: list[str] = []

    class _FakePipeline:
        voice_id = "voice_test_abc"

        async def synthesize(self, text: str, output_format: str = "ulaw_8000"):
            calls.append(f"{text}:{output_format}")
            return base64.b64encode(f"audio:{text}".encode("utf-8")).decode("ascii"), "audio/basic"

    twilio._PRESENCE_CUE_CACHE.clear()
    try:
        assert twilio.get_cached_presence_cue("voice_test_abc") is None
        warmed = asyncio.run(twilio.warm_presence_cues(_FakePipeline()))
        assert warmed == len(twilio._PRESENCE_PHRASES)
        p0, a0 = twilio.get_cached_presence_cue("voice_test_abc", 0)
        p1, a1 = twilio.get_cached_presence_cue("voice_test_abc", 1)
        assert p0 != p1
        assert a0 == f"audio:{p0}".encode("utf-8")
        assert a1 == f"audio:{p1}".encode("utf-8")
        # Different voice ID does not reuse another voice's cached audio.
        assert twilio.get_cached_presence_cue("other_voice_xyz") is None
        # Second warm is a no-op (zero extra API calls).
        assert asyncio.run(twilio.warm_presence_cues(_FakePipeline())) == 0
        assert len(calls) == len(twilio._PRESENCE_PHRASES)
    finally:
        twilio._PRESENCE_CUE_CACHE.clear()
