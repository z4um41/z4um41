"""Deterministic offline tests for Provenance Memory linking and offline verification."""
from __future__ import annotations

import copy
import json
import subprocess
import sys

import httpx
import pytest

from witness import (
    ProvenanceMemoryIndex,
    VerificationError,
    WitnessStore,
    link_memory_to_witness,
    sha256_hex,
    verify_bundle,
    verify_memory_provenance,
)
from witness.ots import submit_commit, upgrade_pending_proofs


def test_link_and_verify_memory_provenance_offline(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    summary_text = "User confirmed weekly backup schedule for Sundays at 03:00 UTC."

    linked = link_memory_to_witness(
        store,
        memory_id="mem-summary-001",
        content=summary_text,
        created_at="2026-12-12T01:00:00+00:00",
        source_kind="summary",
        source_refs=["$ev-101", "$ev-102"],
        metadata={"being": "prime"},
    )
    assert linked["memory_id"] == "mem-summary-001"
    assert linked["content_sha256"] == sha256_hex(summary_text)
    assert linked["source_kind"] == "summary"

    # Offline verification via verify_memory_provenance and raw verify_bundle
    verified = verify_memory_provenance(
        linked["bundle"],
        expected_memory_id="mem-summary-001",
        expected_content=summary_text,
        expected_source_kind="summary",
    )
    assert verified["verified"] is True
    assert verified["memory_id"] == "mem-summary-001"
    assert verified["content_sha256"] == sha256_hex(summary_text)
    assert verified["source_refs"] == ["$ev-101", "$ev-102"]

    raw_verified = verify_bundle(linked["bundle"])
    assert raw_verified["verified"] is True
    assert raw_verified["entry_kind"] == "memory_provenance"

    # Tampering with claimed content fails verification
    with pytest.raises(VerificationError, match="SHA-256 mismatch"):
        verify_memory_provenance(linked["bundle"], expected_content="Altered summary text.")

    # Tampering with bundle payload fails cryptographic Merkle/signature check
    tampered = copy.deepcopy(linked["bundle"])
    tampered["entry"]["body"]["source_kind"] = "fabricated"
    with pytest.raises(VerificationError):
        verify_memory_provenance(tampered)

    # Standalone CLI offline verification works directly on the exported bundle
    bundle_path = tmp_path / "memory_bundle.json"
    bundle_path.write_text(json.dumps(linked["bundle"]), encoding="utf-8")
    cli = subprocess.run(
        [sys.executable, "-m", "witness.verify", str(bundle_path)],
        capture_output=True,
        text=True,
    )
    assert cli.returncode == 0, cli.stderr
    assert json.loads(cli.stdout)["verified"] is True


def test_provenance_memory_index_persistence_batching_and_ots_upgrade(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=4)
    index = ProvenanceMemoryIndex(store)

    entries = [
        {
            "memory_id": f"chunk-{i}",
            "content": f"Dialogue chunk number {i}",
            "created_at": f"2026-12-12T02:0{i}:00+00:00",
            "source_kind": "dialogue_chunk" if i % 2 == 0 else "summary",
            "source_refs": [f"$dialogue-{i + 1}"],
        }
        for i in range(6)
    ]
    batch_results = index.link_batch(entries)
    assert len(batch_results) == 6
    # 6 items with 4 slots_per_tick -> spans 2 Witness commits
    commit_hashes = {r["commit_hash"] for r in batch_results}
    assert len(commit_hashes) == 2

    # Reload index from disk to verify persistence across restarts
    reloaded = ProvenanceMemoryIndex(store)
    assert len(reloaded.list_entries()) == 6
    assert len(reloaded.list_entries(source_kind="dialogue_chunk")) == 3
    assert len(reloaded.list_entries(source_kind="summary")) == 3

    target_hash = sha256_hex("Dialogue chunk number 3")
    found = reloaded.find_by_content_sha256(target_hash)
    assert [f["memory_id"] for f in found] == ["chunk-3"]

    # Attach OTS proof to chunk-3's commit, upgrade it, and verify require_confirmed=True
    chunk3_commit = reloaded.get("chunk-3")["commit_hash"]
    submit_t = httpx.MockTransport(lambda r: httpx.Response(200, content=b"ots-mem-pending"))
    proofs = submit_commit(
        chunk3_commit,
        ("https://cal1.test/digest", "https://cal2.test/digest"),
        transport=submit_t,
    )
    store.save_ots_proofs(chunk3_commit, proofs)

    btc_height = 910000
    btc_hash = "0000000000000000000999999999999999999999999999999999999999999999"
    btc_headers = {btc_height: {"hash": btc_hash}}

    upgrade_t = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"btc_block_height": btc_height, "btc_block_hash": btc_hash})
    )
    upgrade_pending_proofs(store, transport=upgrade_t, btc_headers=btc_headers)

    verified = reloaded.verify(
        "chunk-3",
        expected_content="Dialogue chunk number 3",
        expected_source_kind="summary",
        btc_headers=btc_headers,
        require_confirmed=True,
    )
    assert verified["verified"] is True
    assert verified["ots_status"] == "confirmed"
    assert verified["memory_id"] == "chunk-3"

    # Mismatched content_sha256 on link raises ValueError
    with pytest.raises(ValueError, match="does not match"):
        reloaded.link(
            memory_id="bad-digest",
            content="hello",
            content_sha256="0" * 64,
        )
