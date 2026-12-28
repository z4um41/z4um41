"""Unit tests for the unified auth-level-gated context builder."""
from __future__ import annotations

from pathlib import Path

from outsides.face.brain import PersonalFaceBrain


def test_unified_context_shares_structure_and_gates_private_fields(tmp_path: Path):
    brain = PersonalFaceBrain(memory_dir=tmp_path, openai_api_key="test-key", provider="openai")
    brain._save_bio("self", "secret internal reflection xyz")
    brain.dossier.update_field("name", "Alice", status="confirmed")

    owner_ctx = brain._build_system_prompt([], auth_level="owner_verified")
    unauth_ctx = brain._build_system_prompt(
        [],
        auth_level="unknown",
        arrival_prediction={"predicted_caller_tier": "unknown", "confidence": 0.0, "signals": {}, "predicted_topics": []},
    )

    # Same top-level structure for both rounds
    for heading in ("System & Role:", "Startup constitution", "Matrix bio", "Self-bio", "Tools", "Situational awareness:", "Living Owner Dossier:"):
        assert heading in owner_ctx
        assert heading in unauth_ctx

    # Owner sees private fields; unknown does NOT
    assert "secret internal reflection xyz" in owner_ctx
    assert "Alice" in owner_ctx
    assert "secret internal reflection xyz" not in unauth_ctx
    assert "Alice" not in unauth_ctx
    assert "Incoming call prediction:" in unauth_ctx
    assert "locked — auth_level=unknown" in unauth_ctx
    assert "Owner lock: unlocked (no owner verified yet)" in unauth_ctx
    assert "Sibling pulses & private sources:** locked" in unauth_ctx
    assert "- [ ] search_memory" in unauth_ctx
    assert "- [ ] update_owner_dossier" in unauth_ctx


def test_bootstrap_passphrase_unlocks_with_spoken_filler(tmp_path: Path):
    import json
    from outsides.face.tools import hash_passphrase

    rec = hash_passphrase("silver cedar")
    (tmp_path / "passphrase.json").write_text(json.dumps(rec), encoding="utf-8")
    brain = PersonalFaceBrain(memory_dir=tmp_path, openai_api_key="test-key", provider="openai")
    assert brain._owner_unlocked is False
    assert brain._try_bootstrap_unlock("wrong phrase") is False
    assert brain._owner_unlocked is False
    assert brain._try_bootstrap_unlock("Uh, yeah, silver cedar.") is True
    assert brain._owner_unlocked is True
    assert (tmp_path / "unlock_state.json").is_file()
