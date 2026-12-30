"""Regression tests for #156 (hold tool actions & history until turn commit) and #159 (yield on resumed speech)."""
from __future__ import annotations

import asyncio
import json

import httpx

from outsides.face.brain import PersonalFaceBrain


def test_speculative_turn_holds_tool_actions_history_and_facts_until_commit(tmp_path, monkeypatch):
    """Exact #156 repro: cancelled speculative turn makes zero external calls and writes zero history/facts."""
    monkeypatch.setenv("ZAUM_DOMAIN", "example.invalid")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC" + "0" * 32)  # hygiene: allow
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550100000")

    sms_requests: list[httpx.Request] = []
    seen_prompts: list[list[dict]] = []
    round_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal round_idx
        if "api.twilio.com" in str(request.url):
            sms_requests.append(request)
            return httpx.Response(201, json={"sid": "SM_TEST_1", "status": "queued"})
        round_idx += 1
        body = json.loads(request.content.decode("utf-8"))
        seen_prompts.append(body.get("messages") or [])
        if round_idx == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [{
                                "id": "call_sms_1",
                                "type": "function",
                                "function": {
                                    "name": "send_connect_link",
                                    "arguments": json.dumps({
                                        "connector": "contacts_import",
                                        "channel": "sms",
                                        "destination": "+15550109999",
                                    }),
                                },
                            }],
                        }
                    }]
                },
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "Sent the link."}}]},
        )

    transport = httpx.MockTransport(handler)
    brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        provider="openai",
        model="gpt-4.1",
        openai_api_key="sk-test-fake-key",  # hygiene: allow
        transport=transport,
        web_transport=transport,
    )

    async def _run_cancelled():
        gate = asyncio.Event()
        task = asyncio.create_task(
            brain.respond("My name is Jordan. Text me the link if", commit_gate=gate)
        )
        # Allow the model round to finish requesting the tool call and block on commit_gate.
        await asyncio.sleep(0.05)
        assert sms_requests == []
        assert brain.turns == []
        assert brain.facts == []
        # Cancel because turn_end_check returned 'incomplete'.
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run_cancelled())

    # Speculative prompt saw the pending fragment without polluting persisted state.
    assert seen_prompts[0][-1]["content"] == "My name is Jordan. Text me the link if"
    assert sms_requests == []
    assert brain.turns == []
    assert brain.facts == []
    assert not (tmp_path / "turns.jsonl").exists()
    assert not (tmp_path / "facts.json").exists()
    assert not (tmp_path / "alibi.jsonl").exists()


def test_committed_turn_executes_tool_exactly_once_and_records_history(tmp_path, monkeypatch):
    """Positive control for #156: once commit_gate is set, tool executes exactly once and persists cleanly."""
    monkeypatch.setenv("ZAUM_DOMAIN", "example.invalid")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC" + "0" * 32)  # hygiene: allow
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550100000")

    sms_requests: list[httpx.Request] = []
    round_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal round_idx
        if "api.twilio.com" in str(request.url):
            sms_requests.append(request)
            return httpx.Response(201, json={"sid": "SM_TEST_2", "status": "queued"})
        round_idx += 1
        if round_idx == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [{
                                "id": "call_sms_2",
                                "type": "function",
                                "function": {
                                    "name": "send_connect_link",
                                    "arguments": json.dumps({
                                        "connector": "contacts_import",
                                        "channel": "sms",
                                        "destination": "+15550109999",
                                    }),
                                },
                            }],
                        }
                    }]
                },
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "I sent the link."}}]},
        )

    transport = httpx.MockTransport(handler)
    brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        provider="openai",
        model="gpt-4.1",
        openai_api_key="sk-test-fake-key",  # hygiene: allow
        transport=transport,
        web_transport=transport,
    )

    async def _run_committed():
        gate = asyncio.Event()
        task = asyncio.create_task(brain.respond("Text me the link now.", commit_gate=gate))
        await asyncio.sleep(0.05)
        assert sms_requests == []
        gate.set()
        return await task

    reply = asyncio.run(_run_committed())
    assert reply.text == "I sent the link."
    assert len(sms_requests) == 1
    assert [t.role for t in brain.turns] == ["user", "assistant"]
    assert brain.turns[1].tool_notes
    assert "send_connect_link" in brain.turns[1].tool_notes[0]
