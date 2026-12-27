"""Unit tests for pre-pickup predictive arrival engine."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from outsides.face.predictor import (
    MAX_PRE_AUTH_CONFIDENCE,
    predict_call_arrival,
    record_prediction_outcome,
)


def test_unknown_caller_gets_natural_zero_preamble_greeting_and_no_leak(tmp_path: Path):
    # Even if owner history exists, unknown callers never receive owner topics or pressing items.
    (tmp_path / "turns.jsonl").write_text(
        json.dumps({"role": "user", "text": "private passport renewal", "timestamp": "2026-12-27T04:00:00Z"}) + "\n",
        encoding="utf-8",
    )
    pred = predict_call_arrival(
        {"From": "+15550009999", "CallSid": "CA-unk"},
        owner_numbers=("+13235551234",),
        pressing_item="secret flight code",
        memory_dir=tmp_path,
    )
    assert pred.predicted_caller_tier == "unknown"
    assert pred.confidence == 0.0
    assert pred.greeting == "Hey, what's up?"
    assert "passport" not in " ".join(pred.predicted_topics)
    assert pred.pressing_item is None


def test_owner_caller_id_never_reaches_full_auth_confidence(tmp_path: Path):
    pred = predict_call_arrival(
        {
            "From": "+13235551234",
            "CallSid": "CA-own",
            "StirVerstat": "TN-Validation-Passed-A",
            "FromState": "CA",
        },
        owner_numbers=("+13235551234",),
        expected_region="CA",
        pressing_item="private email update",
        auth_verified=False,
        memory_dir=tmp_path,
    )
    assert pred.predicted_caller_tier == "likely_owner"
    assert pred.confidence <= MAX_PRE_AUTH_CONFIDENCE
    assert pred.confidence == pytest.approx(0.73, abs=0.01)
    assert pred.greeting == "Hey."
    assert pred.pressing_item is None  # withheld before auth


def test_prediction_outcome_scoring_writes_brier_error(tmp_path: Path):
    pred = predict_call_arrival(
        {"From": "+13235551234", "CallSid": "CA-score", "StirVerstat": "TN-Validation-Passed-A"},
        owner_numbers=("+13235551234",),
        memory_dir=tmp_path,
    )
    scored = record_prediction_outcome(
        pred.prediction_id,
        actual_caller_tier="likely_owner",
        actual_topic="check_in",
        memory_dir=tmp_path,
    )
    assert scored["outcome"]["caller_hit"] is True
    assert scored["outcome"]["brier_error"] == pytest.approx((pred.confidence - 1.0) ** 2, abs=1e-4)
