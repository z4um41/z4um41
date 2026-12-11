"""Tests for Held History Witness: constant slots, salted Merkle proofs, OTS pending vs confirmed, and offline CLI."""
import copy
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from witness import VerificationError, WitnessStore, export_disclosure, verify_bundle
from witness.ots import confirm_proof, submit_commit


def test_constant_slots_selective_disclosure_and_tamper_detection(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=16)
    records = [
        {"kind": "outside_receipt", "id": str(i), "body": {"being": "gmail", "action": f"read-{i}"}}
        for i in range(5)
    ]
    commit1, overflow = store.commit_tick(records, prev_btc_hash="00000000000000000002a7c4c1e48d76")
    assert overflow == []
    assert commit1["commit_body"]["slot_count"] == 16
    assert len(commit1["commit_body"]["slots"]) == 16

    # Empty tick has exact same slot count and indistinguishable slot hashes
    commit2, _ = store.commit_tick([])
    assert commit2["commit_body"]["slot_count"] == 16
    assert len(commit2["commit_body"]["slots"]) == 16
    assert commit2["commit_body"]["prev_commit"] == commit1["commit_hash"]
    assert len(commit2["commit_body"]["mmr_peaks"]) == 1  # two height-0 peaks merged into height-1!
    assert commit2["commit_body"]["mmr_peaks"][0]["height"] == 1

    bundle = export_disclosure(store, "outside_receipt", "2")
    verified = verify_bundle(bundle)
    assert verified["verified"] is True
    assert verified["entry_id"] == "2"

    # Sibling secrets are never present in disclosure bundle
    assert "read-0" not in json.dumps(bundle)

    # Single-byte tamper on entry, salt, or signature fails verification
    bad_entry = copy.deepcopy(bundle)
    bad_entry["entry"]["body"]["action"] = "read-X"
    with pytest.raises(VerificationError):
        verify_bundle(bad_entry)

    bad_salt = copy.deepcopy(bundle)
    bad_salt["salt"] = ("0" if bad_salt["salt"][0] != "0" else "1") + bad_salt["salt"][1:]
    with pytest.raises(VerificationError):
        verify_bundle(bad_salt)

    # Standalone offline CLI verification
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(bundle))
    ok = subprocess.run([sys.executable, "-m", "witness.verify", str(bundle_path)], capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["verified"] is True

    bad_path = tmp_path / "tampered.json"
    bad_path.write_text(json.dumps(bad_entry))
    fail = subprocess.run([sys.executable, "-m", "witness.verify", str(bad_path)], capture_output=True, text=True)
    assert fail.returncode != 0


def test_overflow_batches_and_ots_pending_vs_confirmed(tmp_path):
    store = WitnessStore(tmp_path / "w2", slots_per_tick=4)
    recs = [{"kind": "auth", "id": str(i), "body": {"n": i}} for i in range(6)]
    c1, overflow = store.commit_tick(recs)
    assert len(overflow) == 2
    assert len(c1["commit_body"]["slots"]) == 4
    c2, overflow2 = store.commit_tick(overflow)
    assert overflow2 == []
    assert len(c2["commit_body"]["slots"]) == 4

    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=b"\x00OTS_PROOF_BYTES"))
    proofs = submit_commit(c1["commit_hash"], ("https://cal1.test/digest", "https://cal2.test/digest"), transport=transport)
    assert len(proofs) == 2
    assert all(p["status"] == "pending" for p in proofs)
    store.save_ots_proofs(c1["commit_hash"], proofs)

    bundle = export_disclosure(store, "auth", "0")
    assert verify_bundle(bundle)["ots_status"] == "pending"
    with pytest.raises(VerificationError, match="pending"):
        verify_bundle(bundle, require_confirmed=True)

    # Confirmed proof against matching Bitcoin block header succeeds
    bundle["ots_proofs"][0]["status"] = "confirmed"
    bundle["ots_proofs"][0]["btc_block_height"] = 900000
    bundle["ots_proofs"][0]["btc_block_hash"] = "00000000000000000001abc"
    res = verify_bundle(bundle, btc_headers={900000: {"hash": "00000000000000000001abc"}}, require_confirmed=True)
    assert res["ots_status"] == "confirmed"
    assert confirm_proof(bundle["ots_proofs"][0], c1["commit_hash"], btc_header_lookup=lambda h: {"hash": "wrong"})["verified_confirmed"] is False
