"""Held History Witness: single-writer salted SHA-256 commit chain with selective disclosure and OpenTimestamps."""
from .auth_mail import (
    AUTH_MAIL_JUDGMENT_KIND,
    judge_mail,
    record_auth_mail_judgment,
    verify_auth_mail_receipt,
)
from .disclosure import export_disclosure
from .ots import confirm_proof, submit_commit, upgrade_pending_proofs, upgrade_proof
from .provenance import (
    MEMORY_PROVENANCE_KIND,
    ProvenanceMemoryIndex,
    link_memory_to_witness,
    verify_memory_provenance,
)
from .store import WitnessStore, canonical_json, sha256_hex
from .verify import VerificationError, verify_bundle

__all__ = [
    "AUTH_MAIL_JUDGMENT_KIND",
    "MEMORY_PROVENANCE_KIND",
    "ProvenanceMemoryIndex",
    "WitnessStore",
    "VerificationError",
    "canonical_json",
    "confirm_proof",
    "export_disclosure",
    "judge_mail",
    "link_memory_to_witness",
    "record_auth_mail_judgment",
    "sha256_hex",
    "submit_commit",
    "upgrade_pending_proofs",
    "upgrade_proof",
    "verify_auth_mail_receipt",
    "verify_bundle",
    "verify_memory_provenance",
]
