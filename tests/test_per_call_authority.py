"""Tests for #157: fail-closed handler authority, per-call metadata isolation, and safe voice samples."""
from __future__ import annotations

import asyncio
import json

import pytest

from outsides.face.brain import PersonalFaceBrain
from outsides.face.trusted_callers import save_owner_numbers


@pytest.mark.parametrize(
    "tool_name",
    [
        "search_memory",
        "update_bio",
        "read_repo_file",
        "update_owner_dossier",
        "place_outbound_call",
        "create_github_issue",
        "pinch_self",
        "recent_reports",
        "list_voices",
        "configure_voice",
        "design_voice",
        "clone_owner_voice",
    ],
)
def test_execute_tool_denies_owner_only_tools_without_authority(tmp_path, tool_name):
    brain = PersonalFaceBrain(memory_dir=tmp_path)
    res = asyncio.run(brain._execute_tool(tool_name, {}, owner_approved=False))
    assert res["status"] == "error"
    assert res["error"] == "owner_authority_required"


def test_per_call_metadata_resolves_independently_for_concurrent_owner_and_guest(tmp_path):
    save_owner_numbers(["5550190001"], memory_dir=tmp_path)
    (tmp_path / "unlock_state.json").write_text(
        json.dumps({"owner_unlocked": True, "unlocked_at": "2026-12-30T00:00:00Z"}),
        encoding="utf-8",
    )
    brain = PersonalFaceBrain(memory_dir=tmp_path)
    # Simulate another call having mutated shared last_arrival_context.
    brain.last_arrival_context = {"From": "+15550190001"}

    owner_auth = brain._resolve_turn_auth_level({"From": "+15550190001"})
    guest_auth = brain._resolve_turn_auth_level({"From": "+15550199999"})
    outbound_auth = brain._resolve_turn_auth_level({"From": "+15550190001", "Direction": "outbound-api"})

    assert owner_auth == "owner_verified"
    assert guest_auth == "unknown"
    assert outbound_auth == "known_contact"


def test_authorized_owner_can_still_execute_permitted_tool(tmp_path):
    brain = PersonalFaceBrain(memory_dir=tmp_path)
    res = asyncio.run(brain._execute_tool("read_repo_file", {"path": "README.md"}, owner_approved=True))
    assert res.get("error") != "owner_authority_required"
    assert "content" in res or "path" in res
