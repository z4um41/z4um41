"""Unit tests for Checkpoints & Rewind (api/checkpoints.py)."""
from __future__ import annotations

import json
from pathlib import Path

from api.checkpoints import list_checkpoints, restore_checkpoint, save_checkpoint
from witness.pinch import pinch_self
from witness.store import WitnessStore


def test_save_list_and_restore_checkpoint_with_append_only_3d(tmp_path: Path):
    data_dir = tmp_path / "data"
    face_mem = data_dir / "face_memory"
    inside_state = data_dir / "inside_state"
    face_mem.mkdir(parents=True)
    inside_state.mkdir(parents=True)

    (face_mem / "turns.jsonl").write_text('{"role":"user","text":"hello blank slate"}\n', encoding="utf-8")
    (inside_state / "face.json").write_text(
        json.dumps({"being": "face", "room": "!face:test", "last_event_id": "$e1"}),
        encoding="utf-8",
    )

    witness = WitnessStore(data_dir / "witness", slots_per_tick=4)

    # 1. Save blank-slate checkpoint
    meta = save_checkpoint(data_dir, "blank-slate", note="initial trial", witness_store=witness)
    assert meta["label"] == "blank-slate"
    assert meta["watermarks"]["face"]["last_event_id"] == "$e1"
    assert meta["witness_commit_hash"]

    # 2. Simulate conversation going somewhere unwanted
    (face_mem / "turns.jsonl").write_text('{"role":"user","text":"secret I regret sharing"}\n', encoding="utf-8")
    (inside_state / "face.json").write_text(
        json.dumps({"being": "face", "room": "!face:test", "last_event_id": "$e99"}),
        encoding="utf-8",
    )

    # 3. Restore blank-slate (auto-stashes regretted branch & records in 3d)
    res = restore_checkpoint(data_dir, "blank-slate", witness_store=witness)
    assert res["restored"] == "blank-slate"
    assert res["stashed_as"] is not None
    assert "hello blank slate" in (face_mem / "turns.jsonl").read_text(encoding="utf-8")
    assert res["watermarks"]["face"]["last_event_id"] == "$e1"

    # 4. Auto-stashed branch is preserved and listable
    ckpts = list_checkpoints(data_dir)
    labels = {c["label"] for c in ckpts}
    assert "blank-slate" in labels
    assert res["stashed_as"] in labels

    # 5. 3d witness remained strictly append-only (saved + auto-stash + restored = 3 records)
    pinch = pinch_self(data_dir / "witness", limit=5)
    assert pinch["real"] is True
    assert pinch["total_records"] == 3
    assert pinch["verified_count"] == 3
