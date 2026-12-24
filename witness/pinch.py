"""`pinch_self`: offline + OpenTimestamps verification against 3d (the witness).

Lets any being independently check whether its own witnessed auth, custody, and action
records are real (Ed25519 signature, salted SHA-256 leaf hash, Merkle inclusion path,
and Bitcoin OpenTimestamps proof confirmation) rather than blindly trusting prompt text.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .disclosure import export_disclosure
from .store import WitnessStore
from .verify import VerificationError, verify_bundle


def pinch_self(
    witness_dir: str | Path,
    *,
    kind: str | None = None,
    record_id: str | None = None,
    limit: int = 5,
    btc_headers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify one or more records stored in 3d (the witness).

    If `kind` and `record_id` are given, verifies that exact record. Otherwise verifies up
    to `limit` most recent witnessed records.
    """
    store = WitnessStore(witness_dir)
    records = store.list_private_records()
    total = len(records)

    if kind and record_id:
        targets = [r for r in records if r.get("kind") == kind and r.get("record_id") == record_id]
        if not targets:
            return {
                "real": False,
                "total_records": total,
                "verified_count": 0,
                "ots_confirmed_count": 0,
                "checks": [],
                "explanation": f"No witnessed record found in 3d for kind={kind!r}, record_id={record_id!r}.",
            }
    else:
        filtered = [r for r in records if (kind is None or r.get("kind") == kind)]
        targets = list(reversed(filtered))[: max(1, int(limit))]

    checks: list[dict[str, Any]] = []
    verified_count = 0
    ots_confirmed_count = 0

    for rec in targets:
        r_kind = str(rec.get("kind") or "")
        r_id = str(rec.get("record_id") or "")
        commit_hash = str(rec.get("commit_hash") or "")
        try:
            bundle = export_disclosure(store, r_kind, r_id)
            report = verify_bundle(bundle, btc_headers=btc_headers)
            ots_confirmed = bool(report.get("ots_confirmed"))
            ots_proofs = bundle.get("ots_proofs") or []
            verified_count += 1
            if ots_confirmed:
                ots_confirmed_count += 1
            checks.append({
                "kind": r_kind,
                "record_id": r_id,
                "commit_hash": commit_hash,
                "verified": True,
                "ots_confirmed": ots_confirmed,
                "ots_proof_count": len(ots_proofs),
                "error": None,
            })
        except (FileNotFoundError, VerificationError) as exc:
            checks.append({
                "kind": r_kind,
                "record_id": r_id,
                "commit_hash": commit_hash,
                "verified": False,
                "ots_confirmed": False,
                "ots_proof_count": 0,
                "error": str(exc),
            })

    if not targets:
        explanation = "3d witness store is reachable, but no records have been committed yet."
        real = True
    elif verified_count == len(targets) and ots_confirmed_count > 0:
        explanation = (
            f"Verified {verified_count}/{len(targets)} record(s) in 3d (Ed25519 signature, salted SHA-256 leaf, "
            f"Merkle path) with {ots_confirmed_count} Bitcoin OpenTimestamps proof(s) confirmed."
        )
        real = True
    elif verified_count == len(targets):
        explanation = (
            f"Verified {verified_count}/{len(targets)} record(s) in 3d (Ed25519 signature, salted SHA-256 leaf, "
            "Merkle path). OpenTimestamps Bitcoin anchoring is pending or no local BTC headers were supplied."
        )
        real = True
    else:
        explanation = f"Only {verified_count}/{len(targets)} record(s) passed 3d cryptographic verification."
        real = False

    return {
        "real": real,
        "total_records": total,
        "verified_count": verified_count,
        "ots_confirmed_count": ots_confirmed_count,
        "checks": checks,
        "explanation": explanation,
    }
