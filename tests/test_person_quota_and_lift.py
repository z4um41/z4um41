"""Tests for per-person compute quotas and portable export/lift bundles (#155 Slice 4)."""
from __future__ import annotations

import pytest

from outsides.face.db import FaceDB, private_scope_id, shared_scope_id


def test_person_quota_allows_until_limit_reached(tmp_path):
    db = FaceDB(memory_dir=tmp_path)
    pid = "phone_15550105555"
    # No quota configured -> unlimited
    assert db.check_person_quota(pid, day="2026-12-30")["allowed"] is True

    db.set_person_quota(pid, max_turns_per_day=2, max_seconds_per_day=60.0)
    s1 = db.record_person_usage(pid, turns=1, seconds=25.0, day="2026-12-30")
    assert s1["allowed"] is True
    assert s1["turns_used"] == 1

    s2 = db.record_person_usage(pid, turns=1, seconds=10.0, day="2026-12-30")
    assert s2["allowed"] is False
    assert s2["turns_used"] == 2

    # Next day starts fresh
    assert db.check_person_quota(pid, day="2026-12-31")["allowed"] is True


def test_export_and_import_person_partition_lifts_only_authorized_scopes(tmp_path):
    src = FaceDB(memory_dir=tmp_path / "src")
    dst = FaceDB(memory_dir=tmp_path / "dst")
    friend = "phone_15550109999"
    src.upsert_person("owner", "Owner", claim_status="claimed")
    src.upsert_person(
        friend,
        "Friend",
        phone_norm="15550109999",
        claim_status="claimed",
        preferred_language="french",
        key_binding_id="passkey_1",
    )

    owner_scope = private_scope_id("owner")
    shared_scope = shared_scope_id("owner", friend)
    friend_scope = private_scope_id(friend)

    src.append_scoped_turn(turn_id="o1", scope_id=owner_scope, author_person_id="owner", role="user", text="top secret owner note")
    src.append_scoped_turn(turn_id="s1", scope_id=shared_scope, author_person_id=friend, role="user", text="bonjour")
    src.append_scoped_turn(turn_id="s2", scope_id=shared_scope, author_person_id="owner", role="assistant", text="salut")
    src.append_scoped_turn(turn_id="f1", scope_id=friend_scope, author_person_id=friend, role="user", text="my private note")

    bundle = src.export_person_partition(friend)
    assert "top secret owner note" not in str(bundle)
    assert sorted(bundle["scopes"]) == sorted([friend_scope, shared_scope])
    assert len(bundle["turns"]) == 3

    res = dst.import_person_partition(bundle, target_status="independent")
    assert res == {"person_id": friend, "claim_status": "independent", "turns_imported": 3}
    lifted = dst.get_person(friend)
    assert lifted is not None
    assert lifted["claim_status"] == "independent"
    assert lifted["preferred_language"] == "french"
    assert lifted["key_binding_id"] == "passkey_1"
    assert len(dst.list_scoped_turns(shared_scope, viewer_person_id=friend)) == 2
    assert len(dst.list_scoped_turns(friend_scope, viewer_person_id=friend)) == 1

    # Crafted bundle smuggling another person's private scope must fail closed.
    bad_bundle = {
        **bundle,
        "turns": [
            {
                "turn_id": "smuggled",
                "scope_id": owner_scope,
                "author_person_id": "owner",
                "role": "user",
                "text": "should be rejected",
            }
        ],
    }
    with pytest.raises(PermissionError, match="unauthorized scope"):
        dst.import_person_partition(bad_bundle)
