"""Unit tests for the unified People + temporal Edge graph primitive."""
from __future__ import annotations

from pathlib import Path

from outsides.face.people import OWNER_PERSON_ID, PeopleGraph


def test_unified_owner_and_contact_nodes_with_crm_ref(tmp_path: Path):
    g = PeopleGraph(tmp_path)
    owner = g.upsert_person(person_id=OWNER_PERSON_ID, display_name="John", phone="+13235550001")
    alice = g.upsert_person(display_name="Alice", phone="+13105550101", email="Alice@Example.com")

    assert owner["person_id"] == "owner"
    assert g.find_by_phone("310-555-0101")["person_id"] == alice["person_id"]
    assert g.find_by_email("alice@example.com")["person_id"] == alice["person_id"]

    # Trust-but-verify: confirmed value is protected from silent overwrite by inferred candidate.
    g.set_field(alice["person_id"], "role", "Founder", status="confirmed", source="direct")
    updated = g.set_field(alice["person_id"], "role", "Advisor", status="inferred", source="email")
    assert updated["value"] == "Founder"
    assert updated["candidate_value"] == "Advisor"

    ref = g.link_external_ref(alice["person_id"], "hubspot", "hs-42")
    assert ref["system"] == "hubspot"
    assert ref["external_id"] == "hs-42"


def test_temporal_edges_and_path_relative_to_owner(tmp_path: Path):
    g = PeopleGraph(tmp_path)
    g.upsert_person(person_id=OWNER_PERSON_ID, display_name="Owner")
    alice = g.upsert_person(display_name="Alice")
    bob = g.upsert_person(display_name="Bob")

    e1 = g.add_edge(OWNER_PERSON_ID, alice["person_id"], "collaborates_with", strength=0.8)
    e2 = g.add_edge(alice["person_id"], bob["person_id"], "introduced_by", strength=0.6)

    assert len(g.list_edges()) == 2
    path = g.relative_to_owner(bob["person_id"])
    assert [e["edge_id"] for e in path] == [e1["edge_id"], e2["edge_id"]]
    assert g.relative_to_owner(OWNER_PERSON_ID) == []
