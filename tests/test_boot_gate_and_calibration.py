"""Unit tests for 2-state boot-number gate and Pulse prediction calibration summary."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from outsides.common.pulse import render_prediction_calibration
from outsides.face.app import create_face_app


def test_unpaired_boot_gate_rejects_strangers_and_allows_preset_owner(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZAUM_FACE_MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("ZAUM_OWNER_PHONE_NUMBERS", "+13235550001")
    app = create_face_app()
    with TestClient(app) as tc:
        stranger = tc.post("/twilio/voice", data={"From": "+15559990000", "To": "+13233130132", "CallSid": "CA-str"})
        assert stranger.status_code == 200
        assert '<Reject reason="rejected"/>' in stranger.text
        assert "<Stream" not in stranger.text

        owner = tc.post("/twilio/voice", data={"From": "+1 (323) 555-0001", "To": "+13233130132", "CallSid": "CA-own"})
        assert owner.status_code == 200
        assert "<Stream" in owner.text

        # Once paired/unlocked, non-owner callers proceed to normal Doorman/predictor flow.
        (tmp_path / "unlock_state.json").write_text(json.dumps({"owner_unlocked": True}), encoding="utf-8")
        later = tc.post("/twilio/voice", data={"From": "+15559990000", "To": "+13233130132", "CallSid": "CA-lat"})
        assert later.status_code == 200
        assert "<Stream" in later.text


def test_render_prediction_calibration_math(tmp_path: Path):
    rows = [
        {"prediction_id": "p1", "outcome": {"caller_hit": True, "brier_error": 0.04}},
        {"prediction_id": "p2", "outcome": {"caller_hit": False, "brier_error": 0.36}},
        {"prediction_id": "p3", "outcome": None},
    ]
    (tmp_path / "predictions.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    summary = render_prediction_calibration(tmp_path)
    assert "n=3" in summary
    assert "scored=2" in summary
    assert "hit_rate=50.0%" in summary
    assert "mean_brier=0.2" in summary
