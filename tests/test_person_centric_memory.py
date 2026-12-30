"""Tests for #155 Slice 1: uniform person-centric memory, co-owned scopes, and continuum claims."""
from __future__ import annotations

import pytest

from outsides.face.db import (
    FaceDB,
    private_scope_id,
    scope_allows_viewer,
    shared_scope_id,
)


def test_shared_scope_id_is_order_independent():
    assert shared_scope_id("owner_a", "guest_b") == shared_scope_id("guest_b", "owner_a")
    assert shared_scope_id("owner_a", "guest_b") == "shared:guest_b:owner_a"
    assert private_scope_id("owner_a") == "private:owner_a"


def test_participant_scopes_enforce_data_absence_structurally(tmp_path):
    db = FaceDB(memory_dir=tmp_path)
    p_owner = private_scope_id("owner")
    p_guest = private_scope_id("guest_1")
    s_pair = shared_scope_id("owner", "guest_1")

    db.append_scoped_turn(
        turn_id="t1",
        scope_id=p_owner,
        author_person_id="owner",
        role="user",
        text="Owner private secret.",
        timestamp="2026-12-30T10:00:00+00:00",
    )
    db.append_scoped_turn(
        turn_id="t2",
        scope_id=s_pair,
        author_person_id="guest_1",
        role="user",
        text="Bonjour, ça va?",
        timestamp="2026-12-30T10:01:00+00:00",
    )
    db.append_scoped_turn(
        turn_id="t3",
        scope_id=p_guest,
        author_person_id="guest_1",
        role="user",
        text="Guest provisional note.",
        timestamp="2026-12-30T10:02:00+00:00",
    )

    # Guest reads own private + shared co-owned turns, NEVER owner's private scope.
    assert [t["text"] for t in db.list_scoped_turns(p_guest, viewer_person_id="guest_1")] == [
        "Guest provisional note."
    ]
    assert [t["text"] for t in db.list_scoped_turns(s_pair, viewer_person_id="guest_1")] == [
        "Bonjour, ça va?"
    ]
    assert [t["text"] for t in db.list_scoped_turns(s_pair, viewer_person_id="owner")] == [
        "Bonjour, ça va?"
    ]
    with pytest.raises(PermissionError):
        db.list_scoped_turns(p_owner, viewer_person_id="guest_1")

    # Third party is structurally excluded from all three scopes.
    for scope in (p_owner, p_guest, s_pair):
        assert scope_allows_viewer(scope, "stranger_9") is False
        with pytest.raises(PermissionError):
            db.list_scoped_turns(scope, viewer_person_id="stranger_9")

    # Non-participant cannot write into another pair's scope.
    with pytest.raises(PermissionError):
        db.append_scoped_turn(
            turn_id="t4",
            scope_id=s_pair,
            author_person_id="stranger_9",
            role="user",
            text="spoofed",
        )


def test_person_graduates_in_place_across_auth_continuum(tmp_path):
    db = FaceDB(memory_dir=tmp_path)
    created = db.upsert_person(
        "person_fr",
        "Camille",
        phone_norm="+15550198888",
        claim_status="provisional",
        preferred_language="fr-CA",
    )
    assert created["claim_status"] == "provisional"
    assert created["preferred_language"] == "fr-CA"
    assert created["key_binding_id"] == ""

    s_pair = shared_scope_id("owner", "person_fr")
    db.append_scoped_turn(
        turn_id="t_pre_claim",
        scope_id=s_pair,
        author_person_id="person_fr",
        role="user",
        text="Allo!",
    )

    claimed = db.claim_person("person_fr", key_binding_id="passkey:abc123", claim_status="claimed")
    assert claimed["person_id"] == "person_fr"
    assert claimed["claim_status"] == "claimed"
    assert claimed["preferred_language"] == "fr-CA"
    assert claimed["key_binding_id"] == "passkey:abc123"

    indep = db.claim_person("person_fr", key_binding_id="did:key:z6MkExample", claim_status="independent")
    assert indep["claim_status"] == "independent"
    assert indep["preferred_language"] == "fr-CA"
    assert indep["key_binding_id"] == "did:key:z6MkExample"

    # Prior co-owned history remains intact with zero migration.
    assert [t["turn_id"] for t in db.list_scoped_turns(s_pair, viewer_person_id="person_fr")] == ["t_pre_claim"]
