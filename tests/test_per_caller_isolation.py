"""End-to-end tests for per-caller isolation after owner unlock."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from outsides.face.brain import BrainTurn, PersonalFaceBrain
from outsides.face.trusted_callers import save_owner_numbers


def test_per_caller_isolation_on_unlocked_instance(tmp_path: Path):
    (tmp_path / "passphrase.json").write_text(json.dumps({"salt": "aa", "digest": "bb"}), encoding="utf-8")
    (tmp_path / "unlock_state.json").write_text(json.dumps({"owner_unlocked": True}), encoding="utf-8")
    save_owner_numbers(["+1 (555) 111-0000"], memory_dir=tmp_path)

    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "Hi there."}}]})

    brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        openai_api_key="test-key",
        provider="openai",
        transport=httpx.MockTransport(handler),
    )
    brain.facts.append({"kind": "secret", "value": "CANARY_OWNER_SECRET"})
    brain.turns.append(
        BrainTurn(turn_id="t1", role="user", text="CANARY_OWNER_HISTORY", timestamp="2026-12-28T00:00:00Z")
    )
    brain.tools.contacts.append({"name": "Alex", "phone": "+15550199112", "relationship": "friend"})

    # 1. Owner calls in: owner_verified, sees secrets and tools, NEVER sees unverified carrier CNAM.
    brain.last_arrival_context = {"From": "+15551110000", "CallerName": "STALE_CARRIER_CNAM"}
    assert brain._resolve_turn_auth_level() == "owner_verified"
    asyncio.run(brain.respond("Hey."))
    owner_req = captured[-1]
    assert "CANARY_OWNER_SECRET" in owner_req["messages"][0]["content"]  # type: ignore[index]
    assert "STALE_CARRIER_CNAM" not in owner_req["messages"][0]["content"]  # type: ignore[index]
    assert len(owner_req.get("tools") or []) >= 10  # type: ignore[arg-type]

    # 2. Ryan calls in on the SAME unlocked instance: known_contact, ZERO secrets, ZERO owner turns, ZERO tools.
    brain.last_arrival_context = {"From": "+15550199112"}
    assert brain._resolve_turn_auth_level() == "known_contact"
    asyncio.run(brain.respond("Hey, it's Ryan."))
    ryan_req = captured[-1]
    ryan_sys = ryan_req["messages"][0]["content"]  # type: ignore[index]
    assert "CANARY_OWNER_SECRET" not in ryan_sys
    assert "CANARY_OWNER_HISTORY" not in str(ryan_req["messages"])
    assert not ryan_req.get("tools")

    # 3. Unknown stranger calls in: unknown, ZERO secrets, ZERO tools.
    brain.last_arrival_context = {"From": "+19998887777"}
    assert brain._resolve_turn_auth_level() == "unknown"

    # 4. Outbound call (even with owner's number or empty owner_numbers): NEVER owner_verified.
    brain.last_arrival_context = {"From": "+15550199112", "Direction": "outbound-api", "recipient_name": "Alex"}
    assert brain._resolve_turn_auth_level() == "known_contact"
    asyncio.run(
        brain.compose_pickup_greeting(
            arrival_prediction={"predicted_caller_tier": "known_contact", "auth_verified": False},
            call_metadata=brain.last_arrival_context,
        )
    )
    out_req = captured[-1]
    assert "OUTBOUND_CALL_PICKUP" in out_req["messages"][-1]["content"]  # type: ignore[index]
    assert "CANARY_OWNER_SECRET" not in out_req["messages"][0]["content"]  # type: ignore[index]
