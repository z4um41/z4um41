"""Tests for uniform Pulse schema, global situational awareness, and pinch_self (3d witness)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from outsides.common.pulse import load_pulses, make_pulse, render_situational_awareness, save_pulse_atomic
from witness.pinch import pinch_self
from witness.store import WitnessStore


def test_pulse_schema_and_situational_awareness(tmp_path: Path):
    state_dir = tmp_path / "inside_state"
    now = datetime(2026, 12, 24, 21, 0, 0, tzinfo=timezone.utc)
    pulse = make_pulse(
        being="google",
        side="outside",
        status="awake",
        cadence_s=60.0,
        ticks=12,
        started_at="2026-12-24T20:00:00+00:00",
        last_tick_at="2026-12-24T20:59:42+00:00",
        last_sync_at="2026-12-24T20:59:42+00:00",
        summary="owner@example.com",
        reports_since_wake=3,
        now=now,
    )
    assert pulse["schema"] == "zaum.pulse/v1"
    assert pulse["world"]["lag_s"] == 18.0
    save_pulse_atomic(state_dir / "google_outside.json", pulse)

    # Also drop a legacy flat JSON to prove backwards compatibility.
    (state_dir / "prime.json").write_text(
        json.dumps({"being": "prime", "status": "awake", "ticks": 5, "last_tick_at": "2026-12-24T20:59:50+00:00"}),
        encoding="utf-8",
    )

    loaded = load_pulses(state_dir)
    assert {f"{p['being']}-{p['side']}" for p in loaded} == {"google-outside", "prime-inside"}

    text = render_situational_awareness(
        being="face",
        side="outside",
        user_timezone="America/Los_Angeles",
        host="app.example.test",
        state_dir=state_dir,
        now=now,
    )
    assert "1:00 PM PST" in text
    assert "`google-outside`: status=awake" in text
    assert "sync_lag=18s" in text
    assert "`prime-inside`: status=awake" in text
    assert "pinch_self" in text
    assert "OpenTimestamps" in text
    assert "### System Overview (from `README.md`)" in text
    assert "Core Architectural Invariants" in text
    assert "## Quickstart" not in text

    inside_text = render_situational_awareness(
        being="google",
        side="inside",
        user_timezone="America/Los_Angeles",
        host="app.example.test",
        state_dir=state_dir,
        now=now,
        promised_outcomes=["auth_validation: ok (committed to 3d)"],
    )
    assert "Inside self-inquiry:" in inside_text
    assert "auth_validation: ok (committed to 3d)" in inside_text


def test_pinch_self_verifies_real_witness_commit(tmp_path: Path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=4)
    store.commit_tick(
        [{
            "id": "req-1",
            "kind": "action_receipt",
            "record_id": "req-1",
            "action": "gmail.send",
            "occurred_at": "2026-12-24T20:00:00+00:00",
        }],
    )
    res = pinch_self(tmp_path / "witness", kind="action_receipt", record_id="req-1")
    assert res["real"] is True
    assert res["total_records"] == 1
    assert res["verified_count"] == 1
    assert res["checks"][0]["verified"] is True
    assert "Ed25519" in res["explanation"]

    missing = pinch_self(tmp_path / "witness", kind="action_receipt", record_id="nope")
    assert missing["real"] is False
    assert missing["verified_count"] == 0
