"""Unit tests for Face's own relational DB (`outsides/face/db.py`)."""
from __future__ import annotations

import json
from pathlib import Path

from outsides.face.db import FaceDB
from outsides.face.trusted_callers import load_owner_numbers, save_owner_numbers


def test_face_db_persists_owner_numbers_and_unlock_state(tmp_path: Path):
    db = FaceDB(memory_dir=tmp_path)
    assert db.backend == "sqlite"
    assert (tmp_path / "face.db").is_file()

    assert db.list_owner_numbers() == ()
    assert save_owner_numbers(["(555) 019-9112", "555-019-9112"], memory_dir=tmp_path) == ("5550199112",)
    assert load_owner_numbers(tmp_path) == ("5550199112",)

    # Fresh instance reads straight from face.db (no JSON file written).
    assert not (tmp_path / "trusted_callers.json").exists()
    assert FaceDB(memory_dir=tmp_path).list_owner_numbers() == ("5550199112",)

    state = db.set_unlock_state(owner_unlocked=True, unlocked_at="2026-12-28T22:00:00+00:00")
    assert state["owner_unlocked"] is True
    assert FaceDB(memory_dir=tmp_path).get_unlock_state()["owner_unlocked"] is True


def test_face_db_migrates_legacy_json_idempotently(tmp_path: Path):
    (tmp_path / "trusted_callers.json").write_text(
        json.dumps({"owner_numbers": ["+1 (555) 888-9999"]}), encoding="utf-8"
    )
    (tmp_path / "unlock_state.json").write_text(
        json.dumps({"owner_unlocked": True, "unlocked_at": "2026-12-28T20:00:00Z"}), encoding="utf-8"
    )
    db = FaceDB(memory_dir=tmp_path)
    assert db.list_owner_numbers() == ("5558889999",)
    assert db.get_unlock_state()["owner_unlocked"] is True


def test_face_db_persists_call_logs_and_ordered_call_events(tmp_path: Path):
    db = FaceDB(memory_dir=tmp_path)
    db.log_call(
        call_sid="CA_TEST_1",
        direction="inbound",
        from_norm="+1 (555) 111-2222",
        to_norm="+1 (555) 333-4444",
        caller_name_cnam="STALE_CNAM",
        stir_verstat="TN-Validation-Passed-A",
        decision="accept",
        raw_metadata={"CallSid": "CA_TEST_1", "CallerName": "STALE_CNAM", "StirVerstat": "TN-Validation-Passed-A"},
    )
    db.log_call_event(call_sid="CA_TEST_1", event_type="speech_start", ts_ms=1000)
    db.log_call_event(call_sid="CA_TEST_1", event_type="speech_end", ts_ms=2200, detail={"bytes": 9600})
    db.log_call_event(call_sid="CA_TEST_1", event_type="tts_first_byte", ts_ms=3100, detail={"chars": 42})
    db.log_call_event(call_sid="CA_TEST_1", event_type="overlap_detected", ts_ms=3500, detail={"is_backchannel": True})
    db.log_call_event(call_sid="CA_TEST_1", event_type="barge_in_clear", ts_ms=4200)

    events = db.list_call_events("CA_TEST_1")
    assert [e["event_type"] for e in events] == [
        "speech_start",
        "speech_end",
        "tts_first_byte",
        "overlap_detected",
        "barge_in_clear",
    ]
    assert events[3]["detail"]["is_backchannel"] is True
