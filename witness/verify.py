"""Standalone offline verifier for ed (the witness) selective disclosure bundles."""
from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .device import verify_device_observation
from .ots import confirm_proof
from .store import canonical_json, leaf_hash, sha256_hex, verify_merkle_path


class VerificationError(Exception):
    pass


def verify_bundle(
    bundle: dict[str, Any],
    *,
    btc_headers: dict[int, dict[str, Any]] | None = None,
    require_confirmed: bool = False,
) -> dict[str, Any]:
    """Cryptographically verify a selective disclosure bundle completely offline.

    Raises VerificationError on any tampered byte or invalid signature/path.
    """
    required = {"version", "entry", "salt", "slot_index", "tree_path",
                "commit_hash", "commit_body", "signature_b64", "witness_pubkey_pem"}
    if not isinstance(bundle, dict) or not required <= set(bundle):
        raise VerificationError("Bundle is missing required verification fields")

    commit_body = bundle["commit_body"]
    canon_commit = canonical_json(commit_body)
    computed_commit_hash = sha256_hex(canon_commit)
    if computed_commit_hash != bundle["commit_hash"]:
        raise VerificationError("Commit hash mismatch: commit_body was modified")

    try:
        pub = serialization.load_pem_public_key(bundle["witness_pubkey_pem"].encode("ascii"))
        if not isinstance(pub, Ed25519PublicKey):
            raise VerificationError("Witness public key must be Ed25519")
        sig = base64.b64decode(bundle["signature_b64"], validate=True)
        pub.verify(sig, canon_commit.encode("utf-8"))
    except (ValueError, InvalidSignature, UnicodeEncodeError) as exc:
        raise VerificationError(f"Witness Ed25519 signature verification failed: {exc}") from None

    slot_index = bundle["slot_index"]
    slots = commit_body.get("slots") or []
    if type(slot_index) is not int or not (0 <= slot_index < len(slots)):
        raise VerificationError("Invalid slot_index for commit slots")

    computed_leaf = leaf_hash(bundle["salt"], bundle["entry"])
    if slots[slot_index] != computed_leaf:
        raise VerificationError("Salted entry leaf hash does not match committed slot")

    if not verify_merkle_path(computed_leaf, bundle["tree_path"], commit_body["merkle_root"]):
        raise VerificationError("Merkle inclusion path failed against commit merkle_root")

    ots_proofs = bundle.get("ots_proofs") or []
    lookup = (lambda h: btc_headers.get(h)) if btc_headers is not None else None
    confirmed = [confirm_proof(p, bundle["commit_hash"], btc_header_lookup=lookup) for p in ots_proofs]
    ots_confirmed = any(p["verified_confirmed"] for p in confirmed)
    if require_confirmed and not ots_confirmed:
        raise VerificationError("Bitcoin OpenTimestamps confirmation required, but proof is pending or unconfirmed")

    device_verified: bool | None = None
    entry = bundle["entry"]
    if entry.get("kind") == "soma_observation":
        body = entry.get("body")
        if not isinstance(body, dict) or "device_signature_b64" not in body:
            raise VerificationError("soma_observation disclosure is missing hardware device signature")
        try:
            verify_device_observation(body)
        except ValueError as exc:
            raise VerificationError(f"Hardware device verification failed: {exc}") from None
        device_verified = True

    return {
        "verified": True,
        "commit_hash": bundle["commit_hash"],
        "seq": commit_body["seq"],
        "timestamp_utc": commit_body["timestamp_utc"],
        "entry_kind": entry.get("kind"),
        "entry_id": entry.get("id"),
        "device_verified": device_verified,
        "ots_status": "confirmed" if ots_confirmed else ("pending" if ots_proofs else "none"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a ZAUM ed (witness) disclosure bundle offline.")
    parser.add_argument("bundle", type=Path, help="Path to disclosure JSON bundle")
    parser.add_argument("--btc-headers", type=Path, default=None, help="Optional JSON map of Bitcoin block height -> {hash}")
    parser.add_argument("--require-confirmed", action="store_true", help="Fail unless an OTS proof is Bitcoin-confirmed")
    args = parser.parse_args(argv)
    try:
        bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
        headers = None
        if args.btc_headers is not None:
            raw_headers = json.loads(args.btc_headers.read_text(encoding="utf-8"))
            headers = {int(k): v for k, v in raw_headers.items()}
        summary = verify_bundle(bundle, btc_headers=headers, require_confirmed=args.require_confirmed)
        print(json.dumps(summary, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"verified": False, "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
