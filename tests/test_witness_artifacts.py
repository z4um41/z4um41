"""Tests for typed identity/credential artifact leaves and indexed witness record filtering."""
from __future__ import annotations

import hashlib
from pathlib import Path

from witness.disclosure import export_disclosure
from witness.store import WitnessStore
from witness.verify import verify_bundle


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def test_witness_artifact_index_filtering_and_single_leaf_disclosure(tmp_path: Path):
    store = WitnessStore(tmp_path / "witness")
    passport = {
        "id": "art-passport-001",
        "kind": "identity_artifact",
        "record_id": "art-passport-001",
        "artifact_type": "passport",
        "media_sha256": _sha("passport-photo-bytes"),
        "credential_digest": _sha("salt:passport-number"),
        "linked_artifact_ids": [],
        "issuer": "gov",
        "captured_at": "2026-12-20T12:00:00+00:00",
    }
    selfie = {
        "id": "art-selfie-001",
        "kind": "identity_artifact",
        "record_id": "art-selfie-001",
        "artifact_type": "selfie_with_document",
        "media_sha256": _sha("selfie-holding-passport"),
        "credential_digest": _sha("salt:passport-number"),
        "linked_observation_hash": _sha("soma-obs-border-crossing"),
        "linked_artifact_ids": ["art-passport-001"],
        "issuer": "self",
        "captured_at": "2026-12-22T15:30:00+00:00",
    }
    card = {
        "id": "art-card-001",
        "kind": "identity_artifact",
        "record_id": "art-card-001",
        "artifact_type": "card_activation",
        "media_sha256": _sha("mail-envelope-and-card"),
        "credential_digest": _sha("salt:card-activation"),
        "linked_artifact_ids": [],
        "issuer": "bank",
        "captured_at": "2026-12-24T10:00:00+00:00",
    }
    receipt = {
        "id": "rcpt-idme-001",
        "kind": "auth_validation",
        "record_id": "rcpt-idme-001",
        "provider": "id.me",
        "outcome": "ok",
        "occurred_at": "2026-12-24T11:00:00+00:00",
    }
    store.commit_tick([passport, selfie, card, receipt])

    # Unfiltered listing returns only (kind, record_id, commit_hash) — never salts or digests.
    all_recs = store.list_private_records()
    assert len(all_recs) == 4
    assert all(set(r.keys()) == {"kind", "record_id", "commit_hash"} for r in all_recs)

    # Filter by kind.
    auth_only = store.list_private_records(kind="auth_validation")
    assert [r["record_id"] for r in auth_only] == ["rcpt-idme-001"]

    # Filter by artifact_type.
    selfies = store.list_private_records(kind="identity_artifact", artifact_type="selfie_with_document")
    assert [r["record_id"] for r in selfies] == ["art-selfie-001"]

    # Filter by time window.
    window = store.list_private_records(since="2026-12-24T00:00:00+00:00", until="2026-12-24T10:30:00+00:00")
    assert [r["record_id"] for r in window] == ["art-card-001"]

    # Single-leaf selective disclosure verifies offline without exposing sibling leaves.
    bundle = export_disclosure(store, "identity_artifact", "art-selfie-001")
    result = verify_bundle(bundle)
    assert result["verified"] is True
    assert bundle["entry"]["linked_artifact_ids"] == ["art-passport-001"]
    assert bundle["entry"]["linked_observation_hash"] == _sha("soma-obs-border-crossing")
