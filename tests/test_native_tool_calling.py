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
    assert "create_github_issue" in owner
    assert "update_owner_dossier" in owner
    assert "pinch_self" in owner
    assert "recent_reports" in owner
    assert "read_repo_file" in owner


def test_voice_tools_exposed_to_openai_when_controller_attached(tmp_path: Path):
    brain = PersonalFaceBrain(memory_dir=tmp_path, openai_api_key="test-key", provider="openai")
    brain.attach_voice_controller(object())
    assert brain._openai_tool_schemas(is_owner=False) == []
    owner = [t["function"]["name"] for t in brain._openai_tool_schemas(is_owner=True)]
    for name in ("list_voices", "configure_voice", "design_voice", "clone_owner_voice"):
        assert name in owner


def test_anthropic_and_openai_tool_schemas_have_exact_parity(tmp_path: Path):
    brain = PersonalFaceBrain(memory_dir=tmp_path, openai_api_key="test-key", provider="openai")
    brain.attach_voice_controller(object())
    o_names = {t["function"]["name"] for t in brain._openai_tool_schemas(is_owner=True)}
    a_names = {t["name"] for t in brain._anthropic_tool_schemas(is_owner=True)}
    assert o_names == a_names
    assert len(o_names) == 20
    assert brain._anthropic_tool_schemas(is_owner=False) == []
    assert brain._openai_tool_schemas(is_owner=False) == []


def test_whisper_confidence_filter_keeps_real_speech_and_drops_silence():
    from outsides.face.brain import _extract_confident_transcript
    from outsides.face.twilio import has_enough_speech

    # Real human saying "Thank you, bye!" with high confidence MUST pass through.
    real = {"segments": [{"text": "Thank you, bye!", "no_speech_prob": 0.02, "avg_logprob": -0.18}]}
    assert _extract_confident_transcript(real) == "Thank you, bye!"

    # Low-confidence silence hallucination MUST be dropped by signal, not word list.
    ghost = {"segments": [{"text": "Thank you. Bye. Bye.", "no_speech_prob": 0.91, "avg_logprob": -1.4}]}
    assert _extract_confident_transcript(ghost) == ""

    # Pre-STT speech ratio gate rejects silent μ-law buffer (0xFF is digital silence in μ-law).
    assert has_enough_speech(b"\xff" * 4000, rms_threshold=400) is False
