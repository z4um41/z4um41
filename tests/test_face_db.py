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
