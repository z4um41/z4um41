"""Regression tests: secrets and owner PII are absent from unauthenticated LLM context by construction."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from outsides.face.brain import BrainTurn, PersonalFaceBrain


class _StubVoiceController:
    def voice_config(self) -> dict[str, object]:
        return {"voice_id": "CANARY_VOICE_ID", "voice_name": "CANARY_VOICE_NAME", "model_id": "eleven_flash_v2_5"}


@pytest.mark.parametrize("auth_level", ["unknown", "known_contact", "likely_owner"])
def test_non_owner_prompt_excludes_all_canary_secrets(tmp_path: Path, auth_level: str):
    brain = PersonalFaceBrain(memory_dir=tmp_path, openai_api_key="test-key", provider="openai")
    brain.attach_voice_controller(_StubVoiceController())

    # Plant owner data everywhere the model could possibly read it.
    brain.facts.append({"kind": "secret", "value": "CANARY_FACT_VALUE"})
    brain.dossier.fields["email"] = {"value": "canary@example.invalid", "status": "confirmed"}
    brain.turns.append(
        BrainTurn(
            turn_id="t_owner_1",
            role="user",
            text="CANARY_OWNER_TURN_TEXT",
            timestamp="2026-12-28T00:00:00Z",
        )
    )
    brain.turns.append(
        BrainTurn(
            turn_id="t_owner_2",
            role="assistant",
            text="CANARY_ASSISTANT_REPLY",
            timestamp="2026-12-28T00:00:05Z",
            tool_notes=["CANARY_TOOL_NOTE"],
        )
    )
    brain.inside.build_context_sections = lambda: ["CANARY_INSIDE_CONTEXT"]  # type: ignore[method-assign]

    prompt = brain._build_system_prompt(
        ["CANARY_PASSIVE_RECALL"],
        auth_level=auth_level,
    )

    for canary in (
        "CANARY_FACT_VALUE",
        "canary@example.invalid",
        "CANARY_OWNER_TURN_TEXT",
        "CANARY_ASSISTANT_REPLY",
        "CANARY_TOOL_NOTE",
        "CANARY_PASSIVE_RECALL",
        "CANARY_INSIDE_CONTEXT",
        "CANARY_VOICE_ID",
        "CANARY_VOICE_NAME",
    ):
        assert canary not in prompt, f"Leaked {canary} at auth_level={auth_level}"

    # Tool checklist must match reality: read_repo_file and voice tools are [ ] when not owner.
    assert "- [ ] read_repo_file(path):" in prompt
    assert "- [ ] list_voices():" in prompt
    assert "- [x] read_repo_file(path):" not in prompt
    assert "- [x] list_voices():" not in prompt

    # Message window only contains the current caller turn.
    brain.turns.append(
        BrainTurn(
            turn_id="t_stranger",
            role="user",
            text="Who is this?",
            timestamp="2026-12-28T01:00:00Z",
        )
    )
    recent = brain._recent_messages("t_stranger", is_owner=False)
    assert recent == [{"role": "user", "content": "Who is this?"}]

    # Zero OpenAI tools handed over when not owner.
    assert brain._openai_tool_schemas(is_owner=False) == []

    # Owner still sees their own context.
    owner_prompt = brain._build_system_prompt(["CANARY_PASSIVE_RECALL"], auth_level="owner_verified")
    assert "CANARY_FACT_VALUE" in owner_prompt
    assert "CANARY_PASSIVE_RECALL" in owner_prompt
    assert "CANARY_INSIDE_CONTEXT" in owner_prompt
    assert "CANARY_VOICE_ID" in owner_prompt
    assert "- [x] read_repo_file(path):" in owner_prompt


def test_unauthenticated_anthropic_omits_tools_key(tmp_path: Path):
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "Locked."}],
                "usage": {"input_tokens": 10, "output_tokens": 2},
            },
        )

    brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        anthropic_api_key="test-key",
        provider="anthropic",
        transport=httpx.MockTransport(handler),
    )
    reply = asyncio.run(
        brain._call_anthropic("system", [{"role": "user", "content": "hi"}], is_owner=False)
    )
    assert reply == "Locked."
    assert len(captured) == 1
    assert "tools" not in captured[0]
