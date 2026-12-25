"""Conformance tests against the golden `zaum.witness/v1` protocol vectors."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from witness.store import canonical_json, leaf_hash, sha256_hex, verify_merkle_path
from witness.verify import VerificationError, verify_bundle

ROOT = Path(__file__).resolve().parent.parent
VECTOR_PATH = ROOT / "tests" / "vectors" / "zaum_witness_v1.json"


def _load_vector() -> dict:
    return json.loads(VECTOR_PATH.read_text(encoding="utf-8"))


def test_protocol_doc_and_golden_vector_exist():
    doc = (ROOT / "docs" / "PROTOCOL.md").read_text(encoding="utf-8")
    assert "zaum.witness/v1" in doc
    assert "tests/vectors/zaum_witness_v1.json" in doc
    assert VECTOR_PATH.is_file()


def test_golden_vector_hashes_and_offline_verification():
    vec = _load_vector()
    bundle = vec["disclosure_bundle"]

    assert canonical_json(bundle["entry"]) == vec["expected_entry_canonical_json"]
    assert sha256_hex(vec["expected_entry_canonical_json"]) == vec["expected_entry_sha256"]
    assert leaf_hash(bundle["salt"], bundle["entry"]) == vec["expected_leaf_hash"]
    assert verify_merkle_path(
        vec["expected_leaf_hash"],
        bundle["tree_path"],
        bundle["commit_body"]["merkle_root"],
    )

    result = verify_bundle(bundle)
    assert result["verified"] is True
    assert result["commit_hash"] == vec["expected_commit_hash"]
    assert result["entry_kind"] == "identity_artifact"


@pytest.mark.parametrize("tamper", ["entry", "salt", "sibling", "signature"])
def test_golden_vector_rejects_any_tampering(tamper: str):
    bundle = copy.deepcopy(_load_vector()["disclosure_bundle"])
    if tamper == "entry":
        bundle["entry"]["note"] = "tampered"
    elif tamper == "salt":
        bundle["salt"] = "0" * len(bundle["salt"])
    elif tamper == "sibling":
        bundle["tree_path"][0]["hash"] = "f" * 64
    elif tamper == "signature":
        sig = bundle["signature_b64"]
        bundle["signature_b64"] = ("A" if sig[0] != "A" else "B") + sig[1:]

    with pytest.raises(VerificationError):
        verify_bundle(bundle)
