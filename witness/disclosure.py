"""Selective disclosure exporter: reveals one entry, its salt, and its Merkle path without leaking sibling content."""
from __future__ import annotations

import json
from typing import Any

from .store import WitnessStore


def export_disclosure(store: WitnessStore, kind: str, record_id: str) -> dict[str, Any]:
    key = f"{kind}__{record_id}".replace("/", "_")
    rec_path = store.records_dir / f"{key}.json"
    if not rec_path.is_file():
        raise FileNotFoundError(f"No witnessed record for {kind}:{record_id}")
    meta = json.loads(rec_path.read_text(encoding="utf-8"))
    commit = store.read_commit(meta["commit_hash"])
    ots_proofs = store.load_ots_proofs().get(meta["commit_hash"], [])
    return {
        "version": 1,
        "entry": meta["entry"],
        "salt": meta["salt"],
        "slot_index": meta["slot_index"],
        "tree_path": meta["tree_path"],
        "commit_hash": commit["commit_hash"],
        "commit_body": commit["commit_body"],
        "signature_b64": commit["signature_b64"],
        "witness_pubkey_pem": commit["witness_pubkey_pem"],
        "ots_proofs": ots_proofs,
    }
