"""Tests for CostFloorDial (apis/model/dial.py) and birth dial/dossier extensions (inside/birth.py)."""
from __future__ import annotations

import asyncio
import json
import pytest

from apis.model.dial import (
    CostFloorDial,
    DialExhaustedError,
    DialOutcome,
    DialRung,
    EscalationNeeded,
)
from inside.birth import (
    DEFINITION,
    EXTENDED_DEFINITION,
    BirthRequest,
    BirthSettings,
    build_matrix_profile_dossier,
)


def test_deterministic_rung_zero_skips_inference_and_never_calls_models():
    called: list[str] = []

    def rung0(payload):
        called.append("regex_router")
        if payload.get("text") == "ping":
            return "pong"
        raise EscalationNeeded("not a ping")

    async def rung1(payload):
        called.append("micro")
        return "model_reply"

    # Intentionally pass rungs out of order to verify strict ascending cost ordering.
    dial = CostFloorDial([
        DialRung(
            name="micro",
            kind="micro_model",
            provider="openai",
            model="gpt-4o-mini",
            estimated_cost_usd_per_call=0.00015,
            handler=rung1,
        ),
        DialRung(
            name="regex_router",
            kind="deterministic",
            estimated_cost_usd_per_call=0.0,
            handler=rung0,
        ),
    ])

    outcome = asyncio.run(dial.resolve({"text": "ping"}))
    assert isinstance(outcome, DialOutcome)
    assert outcome.value == "pong"
    assert outcome.rung_name == "regex_router"
    assert outcome.rung_kind == "deterministic"
    assert outcome.provider is None
    assert outcome.model is None
    assert outcome.escalated_from == []
    assert outcome.inference_skipped is True
    assert called == ["regex_router"]


def test_explicit_escalation_chain_rung0_to_rung1_to_rung2_mixed_sync_async():
    called: list[str] = []

    def rung0(payload):
        called.append("rules")
        raise EscalationNeeded("ambiguous intent")

    async def rung1(payload):
        called.append("local_qwen")
        raise EscalationNeeded("low confidence on multi-step synthesis")

    async def rung2(payload):
        called.append("mid_claude")
        return {"answer": f"resolved:{payload['task']}"}

    dial = CostFloorDial([
        DialRung(
            name="mid_claude",
            kind="mid_model",
            provider="anthropic",
            model="claude-sonnet",
            estimated_cost_usd_per_call=0.003,
            handler=rung2,
        ),
        DialRung(
            name="local_qwen",
            kind="local_model",
            provider="ollama",
            model="qwen2.5:7b",
            estimated_cost_usd_per_call=0.0,
            handler=rung1,
        ),
        DialRung(
            name="rules",
            kind="deterministic",
            estimated_cost_usd_per_call=0.0,
            handler=rung0,
        ),
    ])

    # Even though local_model also costs 0.0, deterministic MUST run first.
    assert [r.name for r in dial.rungs] == ["rules", "local_qwen", "mid_claude"]

    outcome = asyncio.run(dial.resolve({"task": "summarize"}))
    assert outcome.value == {"answer": "resolved:summarize"}
    assert outcome.rung_name == "mid_claude"
    assert outcome.rung_kind == "mid_model"
    assert outcome.provider == "anthropic"
    assert outcome.model == "claude-sonnet"
    assert outcome.escalated_from == ["rules", "local_qwen"]
    assert outcome.escalation_reasons == {
        "rules": "ambiguous intent",
        "local_qwen": "low confidence on multi-step synthesis",
    }
    assert outcome.inference_skipped is False
    assert called == ["rules", "local_qwen", "mid_claude"]


def test_non_escalation_error_propagates_without_skipping_rung():
    called: list[str] = []

    def broken_rung0(payload):
        called.append("rules")
        raise ValueError("malformed payload")

    def rung1(payload):
        called.append("frontier")
        return "should_not_run"

    dial = CostFloorDial([
        DialRung(name="rules", kind="deterministic", handler=broken_rung0),
        DialRung(
            name="frontier",
            kind="frontier_model",
            provider="anthropic",
            model="claude-opus",
            estimated_cost_usd_per_call=0.015,
            handler=rung1,
        ),
    ])

    with pytest.raises(ValueError, match="malformed payload"):
        dial.resolve_sync({"bad": True})
    assert called == ["rules"]


def test_missing_handler_never_silently_skips_cheaper_rung():
    called: list[str] = []

    def rung1(payload):
        called.append("micro")
        return "skipped?"

    dial = CostFloorDial([
        DialRung(name="rules", kind="deterministic", handler=None),
        DialRung(
            name="micro",
            kind="micro_model",
            provider="openai",
            model="gpt-4o-mini",
            estimated_cost_usd_per_call=0.0002,
            handler=rung1,
        ),
    ])

    with pytest.raises(RuntimeError, match="cannot be silently skipped"):
        dial.resolve_sync({"hello": "world"})
    assert called == []


def test_dial_exhausted_error_reports_every_declined_rung():
    def r0(payload):
        raise EscalationNeeded("no deterministic match")

    async def r1(payload):
        raise EscalationNeeded("outside local model scope")

    dial = CostFloorDial([
        DialRung(name="r0", kind="deterministic", handler=r0),
        DialRung(
            name="r1",
            kind="local_model",
            provider="local",
            model="llama3",
            estimated_cost_usd_per_call=0.0,
            handler=r1,
        ),
    ])

    with pytest.raises(DialExhaustedError) as exc_info:
        asyncio.run(dial.resolve("hard question"))

    err = exc_info.value
    assert err.reasons == (
        ("r0", "no deterministic match"),
        ("r1", "outside local model scope"),
    )
    assert "r0: no deterministic match" in str(err)
    assert "r1: outside local model scope" in str(err)


def test_rung_and_dial_validation():
    with pytest.raises(ValueError, match="at least one"):
        CostFloorDial([])
    with pytest.raises(ValueError, match="0.0"):
        DialRung(name="bad_det", kind="deterministic", estimated_cost_usd_per_call=0.01)
    with pytest.raises(ValueError, match="finite and >= 0.0"):
        DialRung(name="neg", kind="micro_model", estimated_cost_usd_per_call=-0.1)
    with pytest.raises(ValueError, match="DialRung.kind"):
        DialRung(name="bad_kind", kind="quantum_model")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Duplicate"):
        CostFloorDial([
            DialRung(name="dup", kind="deterministic"),
            DialRung(name="dup", kind="micro_model", estimated_cost_usd_per_call=0.001),
        ])


def test_profile_label_and_spec_round_trip():
    original = CostFloorDial([
        DialRung(name="exact_rules", kind="deterministic"),
        DialRung(
            name="local_fast",
            kind="local_model",
            provider="ollama",
            model="qwen2.5:7b",
            estimated_cost_usd_per_call=0.0,
        ),
        DialRung(
            name="router_haiku",
            kind="micro_model",
            provider="openrouter",
            model="anthropic/claude-3.5-haiku",
            estimated_cost_usd_per_call=0.00025,
        ),
        DialRung(
            name="frontier_deep",
            kind="frontier_model",
            provider="anthropic",
            model="claude-opus",
            estimated_cost_usd_per_call=0.015,
        ),
    ])

    label = original.to_profile_label()
    assert label == (
        "deterministic:exact_rules -> "
        "local_model:local_fast=ollama/qwen2.5:7b@0 -> "
        "micro_model:router_haiku=openrouter/anthropic/claude-3.5-haiku@0.00025 -> "
        "frontier_model:frontier_deep=anthropic/claude-opus@0.015"
    )

    from_label = CostFloorDial.from_profile_spec(label)
    assert from_label.rungs == original.rungs
    assert from_label.to_profile_label() == label

    spec = original.to_profile_spec()
    assert spec["has_deterministic_floor"] is True
    assert spec["min_cost_usd_per_call"] == 0.0
    assert spec["max_cost_usd_per_call"] == 0.015
    assert json.loads(json.dumps(spec)) == spec

    from_spec = CostFloorDial.from_profile_spec(
        spec,
        handlers={"exact_rules": lambda p: f"det:{p}"},
    )
    assert from_spec.rungs == original.rungs
    outcome = from_spec.resolve_sync("ok")
    assert outcome.value == "det:ok"
    assert outcome.inference_skipped is True


def test_birth_settings_request_and_matrix_profile_dossier():
    inside_dial = CostFloorDial([
        DialRung(name="gate_rules", kind="deterministic"),
        DialRung(
            name="fast_inside",
            kind="micro_model",
            provider="anthropic",
            model="claude-haiku",
            estimated_cost_usd_per_call=0.00025,
        ),
    ])
    outside_dial = CostFloorDial([
        DialRung(name="tool_checks", kind="deterministic"),
        DialRung(
            name="worker_mid",
            kind="mid_model",
            provider="openai",
            model="gpt-4o",
            estimated_cost_usd_per_call=0.0025,
        ),
    ])

    settings = BirthSettings(
        inside_dial=inside_dial,
        outside_dial=outside_dial.to_profile_label(),
        role="watcher",
        cadence_s=30.0,
        can_birth=False,
    )
    assert settings.inside_dial.to_profile_label() == inside_dial.to_profile_label()
    assert settings.outside_dial.to_profile_label() == outside_dial.to_profile_label()
    assert settings.role == "watcher"
    assert settings.cadence_s == 30.0
    assert settings.can_birth is False

    req = BirthRequest.from_dict({
        "operation": "birth-scout-1",
        "being": "scout",
        "parent": "prime",
        "conversation": {"room_id": "!pair:zaum.local", "event_id": "$evt1"},
        "inside_dial": inside_dial.to_profile_label(),
        "outside_dial": outside_dial.to_profile_spec(),
        "role": "watcher",
        "cadence_s": 60,
        "can_birth": True,
    })

    # Legacy payload stays strictly compatible with DEFINITION (additionalProperties: False).
    legacy_payload = req.to_tool_payload()
    assert set(legacy_payload.keys()) == {"operation", "being", "parent", "run_mode", "conversation"}
    assert set(legacy_payload.keys()) <= set(DEFINITION["function"]["parameters"]["properties"].keys())

    # Extended payload includes the first-class birth settings.
    extended_payload = req.to_tool_payload(include_settings=True)
    assert extended_payload["inside_dial"] == inside_dial.to_profile_label()
    assert extended_payload["outside_dial"] == outside_dial.to_profile_label()
    assert extended_payload["role"] == "watcher"
    assert extended_payload["cadence_s"] == 60.0
    assert extended_payload["can_birth"] is True
    assert set(extended_payload.keys()) <= set(EXTENDED_DEFINITION["function"]["parameters"]["properties"].keys())

    dossier = build_matrix_profile_dossier(req, matrix_id="@zaum-child-scout:zaum.local")
    assert dossier["being"] == "scout"
    assert dossier["matrix_id"] == "@zaum-child-scout:zaum.local"
    assert dossier["parent"] == "prime"
    assert dossier["role"] == "watcher"
    assert dossier["cadence_s"] == 60.0
    assert dossier["can_birth"] is True
    assert dossier["inside_dial"] == inside_dial.to_profile_label()
    assert dossier["outside_dial"] == outside_dial.to_profile_label()
    assert "scout (watcher)" in dossier["displayname"]
    assert f"in: {inside_dial.to_profile_label()}" in dossier["displayname"]
    assert f"out: {outside_dial.to_profile_label()}" in dossier["displayname"]
    assert dossier["zaum.profile.dossier"]["schema"] == "zaum.being.profile.v1"
    assert dossier["zaum.profile.dossier"]["inside_dial"] == inside_dial.to_profile_label()
    assert dossier["zaum.profile.dossier"]["outside_dial"] == outside_dial.to_profile_label()

    # Dials embedded in the dossier round-trip cleanly back into CostFloorDial instances.
    assert CostFloorDial.from_profile_spec(dossier["dials"]["inside"]).rungs == inside_dial.rungs
    assert CostFloorDial.from_profile_spec(dossier["dials"]["outside"]).rungs == outside_dial.rungs
    assert json.loads(json.dumps(dossier)) == dossier


def test_birth_dossier_direct_kwargs_and_validation():
    dossier = build_matrix_profile_dossier(
        "archivist",
        matrix_id="@zaum-child-archivist:zaum.local",
        parent="prime",
        inside_dial="deterministic:index_rules -> micro_model:haiku=anthropic/claude-haiku@0.00025",
        role="archivist",
        cadence_s=120,
        can_birth=False,
    )
    assert dossier["being"] == "archivist"
    assert dossier["outside_dial"] is None
    assert dossier["dials"]["outside"] is None
    assert dossier["dials"]["inside"]["has_deterministic_floor"] is True
    assert "out:" not in dossier["displayname"]

    with pytest.raises(ValueError, match="cadence_s"):
        BirthSettings(cadence_s=0)
    with pytest.raises(ValueError, match="cadence_s"):
        BirthSettings(cadence_s=-5)
