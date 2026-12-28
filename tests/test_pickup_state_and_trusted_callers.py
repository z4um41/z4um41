"""Regression tests for 3-state pickup greeting and runtime trusted_callers.json store."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from outsides.face.brain import PersonalFaceBrain
from outsides.face.trusted_callers import load_owner_numbers, save_owner_numbers


def test_trusted_callers_store_merges_with_env_without_touching_unlock_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("ZAUM_OWNER_PHONE_NUMBERS", "+1 (555) 222-3333")
    saved = save_owner_numbers(["(310) 497-5112", "310-497-5112"], memory_dir=tmp_path)
    assert saved == ("3104975112",)
    assert not (tmp_path / "unlock_state.json").exists()
    assert load_owner_numbers(tmp_path) == ("3104975112", "5552223333")


def test_pickup_greeting_never_asks_for_setup_phrase_when_already_unlocked(tmp_path: Path):
    (tmp_path / "passphrase.json").write_text(json.dumps({"salt": "aa", "digest": "bb"}), encoding="utf-8")
    seen_cues: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_cues.append(body["messages"][-1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "Hey, who is calling?"}}]})

    # 1. Locked / unpaired: asks for setup secret phrase.
    locked_brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        openai_api_key="test-key",
        provider="openai",
        transport=httpx.MockTransport(handler),
    )
    asyncio.run(
        locked_brain.compose_pickup_greeting(
            arrival_prediction={"predicted_caller_tier": "unknown", "auth_verified": False},
            call_metadata={"From": "+15550001111"},
        )
    )
    assert "not yet been unlocked" in seen_cues[-1]
    assert "secret phrase" in seen_cues[-1]

    # 2. Already unlocked, unknown caller: neutral greeting, NEVER asks for setup passphrase.
    (tmp_path / "unlock_state.json").write_text(json.dumps({"owner_unlocked": True}), encoding="utf-8")
    unlocked_brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        openai_api_key="test-key",
        provider="openai",
        transport=httpx.MockTransport(handler),
    )
    asyncio.run(
        unlocked_brain.compose_pickup_greeting(
            arrival_prediction={"predicted_caller_tier": "unknown", "auth_verified": False},
            call_metadata={"From": "+15550009999"},
        )
    )
    assert "already unlocked" in seen_cues[-1]
    assert "Do NOT ask for the initial setup" in seen_cues[-1]
