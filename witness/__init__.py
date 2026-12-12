"""Held History Witness: single-writer salted SHA-256 commit chain with selective disclosure and OpenTimestamps."""
from .store import WitnessStore, canonical_json, sha256_hex
from .disclosure import export_disclosure
from .verify import VerificationError, verify_bundle

__all__ = [
    "WitnessStore",
    "VerificationError",
    "canonical_json",
    "sha256_hex",
    "export_disclosure",
    "verify_bundle",
]
