"""Unit tests for native OpenAI-compatible tool calling in PersonalFaceBrain."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from outsides.face.brain import PersonalFaceBrain


def test_openai_tool_call_executes_real_tool_and_returns_grounded_reply(tmp_path: Path):
    calls: list[dict] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if len(calls) == 1:
            return httpx.Response(200, json={
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "tc-1",
                            "type": "function",
                            "function": {
                                "name": "manage_contacts",
                                "arguments": json.dumps({"action": "add", "name": "Pat", "relationship": "friend"}),
                            },
                        }],
                    }
                }]
            })
        # Second round must contain the real tool execution result
        tool_msgs = [m for m in body["messages"] if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert "Pat" in tool_msgs[0]["content"]
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "Added Pat as a friend."}}]
        })

    brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        openai_api_key="test-key",
        provider="openai",
        transport=httpx.MockTransport(llm_handler),
    )
    reply = asyncio.run(brain.respond("Add Pat as a friend."))
    assert reply.text == "Added Pat as a friend."
    assert len(calls) == 2
    assert any("manage_contacts" in note for note in brain.turns[-1].tool_notes)
    assert any(c["name"] == "Pat" for c in brain.tools.contacts)


def test_unauthenticated_tool_schemas_expose_zero_tools(tmp_path: Path):
    brain = PersonalFaceBrain(memory_dir=tmp_path, openai_api_key="test-key", provider="openai")
    unauth = [t["function"]["name"] for t in brain._openai_tool_schemas(is_owner=False)]
    owner = [t["function"]["name"] for t in brain._openai_tool_schemas(is_owner=True)]
    assert unauth == []
    assert "web_research" in owner
    assert "manage_contacts" in owner
    assert "recall_memory" in owner
