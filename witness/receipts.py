"""Signed third-party sign-in receipt storage and offline verification (Task 1.1).

Stores raw third-party signed auth tokens (e.g. Ed25519/EdDSA OIDC tokens or structured signed
receipts) and their verifying public keys privately on the person's side, while committing only
the SHA-256 hash and non-secret metadata into 3d (`WitnessStore`).
"""
from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .disclosure import export_disclosure
from .store import WitnessStore, canonical_json, sha256_hex
from .verify import VerificationError, verify_bundle

SIGNIN_RECEIPT_KIND = "signin_receipt"
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    if not isinstance(text, str) or not text:
        raise VerificationError("Expected non-empty base64url segment")
    padding = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode((text + padding).encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise VerificationError(f"Invalid base64url encoding: {exc}") from None


def _load_ed25519_public_key(pem: str) -> Ed25519PublicKey:
    if not isinstance(pem, str) or not pem.strip():
        raise VerificationError("Verifying public key PEM must be a non-empty string")
    try:
        pub = serialization.load_pem_public_key(pem.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise VerificationError(f"Failed to parse verifying public key PEM: {exc}") from None
    if not isinstance(pub, Ed25519PublicKey):
        raise VerificationError("Verifying public key must be Ed25519")
    return pub


def token_digest(signed_token: str | dict[str, Any]) -> str:
    """Return deterministic SHA-256 hex digest of a compact JWS string or structured receipt dict."""
    if isinstance(signed_token, str):
        if not signed_token.strip():
            raise ValueError("signed_token must be non-empty")
        return sha256_hex(signed_token)
    if isinstance(signed_token, dict):
        return sha256_hex(canonical_json(signed_token))
    raise ValueError("signed_token must be a compact JWS string or a structured dict")


def sign_oidc_receipt_token(
    private_key_pem: str,
    claims: dict[str, Any],
    *,
    key_id: str | None = None,
) -> str:
    """Create a compact EdDSA (Ed25519) JWS/OIDC token for sign-in receipt issuance and testing."""
    priv = serialization.load_pem_private_key(private_key_pem.encode("ascii"), password=None)
    if not isinstance(priv, Ed25519PrivateKey):
        raise ValueError("Signing key must be Ed25519")
    if not isinstance(claims, dict):
        raise ValueError("claims must be a dict")
    header: dict[str, Any] = {"alg": "EdDSA", "typ": "JWT"}
    if key_id is not None:
        header["kid"] = key_id
    header_b64 = _b64url_encode(canonical_json(header).encode("utf-8"))
    payload_b64 = _b64url_encode(canonical_json(claims).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig_b64 = _b64url_encode(priv.sign(signing_input))
    return f"{header_b64}.{payload_b64}.{sig_b64}"


def verify_signed_token(
    signed_token: str | dict[str, Any],
    verifying_pubkey_pem: str,
) -> tuple[dict[str, Any], str | None]:
    """Verify an Ed25519-signed compact JWS/OIDC token or structured receipt dict.

    Returns (claims_dict, key_id_or_none). Raises VerificationError on any invalid signature or format.
    """
    pub = _load_ed25519_public_key(verifying_pubkey_pem)

    if isinstance(signed_token, str):
        parts = signed_token.split(".")
        if len(parts) != 3:
            raise VerificationError("Compact signed token must have 3 dot-separated JWS segments")
        header_b64, payload_b64, sig_b64 = parts
        try:
            header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
            claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise VerificationError(f"Signed token header/payload is not valid UTF-8 JSON: {exc}") from None
        if not isinstance(header, dict) or header.get("alg") != "EdDSA":
            raise VerificationError("Signed token JWS header must declare alg='EdDSA'")
        if not isinstance(claims, dict):
            raise VerificationError("Signed token payload must be a JSON object")
        sig = _b64url_decode(sig_b64)
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        try:
            pub.verify(sig, signing_input)
        except InvalidSignature as exc:
            raise VerificationError(f"Third-party Ed25519 token signature invalid: {exc}") from None
        kid = header.get("kid")
        return claims, (kid if isinstance(kid, str) and kid else None)

    if isinstance(signed_token, dict):
        payload = signed_token.get("payload")
        sig_b64 = signed_token.get("signature_b64")
        if not isinstance(payload, dict) or not isinstance(sig_b64, str) or not sig_b64:
            raise VerificationError("Structured signed receipt must contain 'payload' dict and 'signature_b64'")
        try:
            sig = base64.b64decode(sig_b64, validate=True)
            pub.verify(sig, canonical_json(payload).encode("utf-8"))
        except (ValueError, InvalidSignature) as exc:
            raise VerificationError(f"Third-party Ed25519 receipt signature invalid: {exc}") from None
        kid = signed_token.get("key_id")
        return payload, (kid if isinstance(kid, str) and kid else None)

    raise VerificationError("signed_token must be a compact JWS string or structured dict")


class SignInReceiptStore:
    """Private person-side store for third-party signed auth tokens and their verifying public keys."""

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.receipts_dir = self.root / "receipts"
        self.keys_dir = self.root / "keys"
        self.receipts_dir.mkdir(parents=True, exist_ok=True)
        self.keys_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.receipts_dir, 0o700)
        os.chmod(self.keys_dir, 0o700)

    def _safe_id(self, receipt_id: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9._:-]+", "_", receipt_id).strip("_")
        if not safe:
            raise ValueError("receipt_id must contain at least one valid identifier character")
        return safe.replace("/", "_")

    def save_receipt(
        self,
        *,
        receipt_id: str,
        signed_token: str | dict[str, Any],
        verifying_pubkey_pem: str,
        metadata: dict[str, Any],
    ) -> Path:
        pubkey_sha = sha256_hex(verifying_pubkey_pem)
        key_path = self.keys_dir / f"{pubkey_sha}.pem"
        if not key_path.is_file():
            key_path.write_text(verifying_pubkey_pem, encoding="ascii")
            os.chmod(key_path, 0o600)

        record = {
            "receipt_id": receipt_id,
            "signed_token": signed_token,
            "verifying_pubkey_pem": verifying_pubkey_pem,
            "pubkey_sha256": pubkey_sha,
            "metadata": metadata,
        }
        rec_path = self.receipts_dir / f"{self._safe_id(receipt_id)}.json"
        rec_path.write_text(canonical_json(record), encoding="utf-8")
        os.chmod(rec_path, 0o600)
        return rec_path

    def load_receipt(self, receipt_id: str) -> dict[str, Any]:
        rec_path = self.receipts_dir / f"{self._safe_id(receipt_id)}.json"
        if not rec_path.is_file():
            raise FileNotFoundError(f"No stored sign-in receipt for {receipt_id!r}")
        return json.loads(rec_path.read_text(encoding="utf-8"))

    def load_verifying_key(self, pubkey_sha256: str) -> str:
        if not _SHA256_RE.match(pubkey_sha256):
            raise ValueError("pubkey_sha256 must be a 64-char lowercase hex SHA-256 digest")
        key_path = self.keys_dir / f"{pubkey_sha256}.pem"
        if not key_path.is_file():
            raise FileNotFoundError(f"No stored verifying key for {pubkey_sha256}")
        return key_path.read_text(encoding="ascii")

    def list_receipt_ids(self) -> list[str]:
        ids: list[str] = []
        for path in sorted(self.receipts_dir.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            rid = data.get("receipt_id")
            if isinstance(rid, str):
                ids.append(rid)
        return ids


def record_signin_receipt(
    store: WitnessStore,
    receipt_store: SignInReceiptStore,
    *,
    signed_token: str | dict[str, Any],
    verifying_pubkey_pem: str,
    receipt_id: str | None = None,
    key_id: str | None = None,
    latest_commit_hash: str | None = None,
    prev_btc_hash: str | None = None,
    recorded_at: datetime | None = None,
) -> dict[str, Any]:
    """Verify and store a third-party signed auth receipt privately, committing only its SHA-256 hash to 3d."""
    claims, token_kid = verify_signed_token(signed_token, verifying_pubkey_pem)

    issuer = claims.get("iss")
    if not isinstance(issuer, str) or not issuer.strip():
        raise VerificationError("Signed auth receipt claims must include a non-empty 'iss' (issuer)")
    issuer = issuer.strip()

    if latest_commit_hash is not None and not _SHA256_RE.match(latest_commit_hash):
        raise ValueError("latest_commit_hash must be a 64-char lowercase hex SHA-256 digest")

    tok_sha = token_digest(signed_token)
    pub_sha = sha256_hex(verifying_pubkey_pem)
    resolved_id = (receipt_id or f"{issuer}:{tok_sha[:16]}").strip()
    if not resolved_id:
        raise ValueError("receipt_id must be non-empty")
    resolved_kid = key_id or token_kid
    ts = (recorded_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()

    committed_body: dict[str, Any] = {
        "receipt_id": resolved_id,
        "issuer": issuer,
        "subject": claims.get("sub"),
        "audience": claims.get("aud"),
        "issued_at": claims.get("iat"),
        "expires_at": claims.get("exp"),
        "token_sha256": tok_sha,
        "pubkey_sha256": pub_sha,
        "key_id": resolved_kid,
        "latest_commit_hash": latest_commit_hash,
        "recorded_at": ts,
    }

    receipt_store.save_receipt(
        receipt_id=resolved_id,
        signed_token=signed_token,
        verifying_pubkey_pem=verifying_pubkey_pem,
        metadata=committed_body,
    )

    record = {
        "kind": SIGNIN_RECEIPT_KIND,
        "id": resolved_id,
        "body": committed_body,
    }
    commit, overflow = store.commit_tick([record], prev_btc_hash=prev_btc_hash)
    if overflow:
        raise RuntimeError("Unexpected overflow committing single signin_receipt record")

    bundle = export_disclosure(
        store,
        SIGNIN_RECEIPT_KIND,
        resolved_id,
        attestation={"tier": "third_party", "attester": issuer},
    )
    return {
        "receipt_id": resolved_id,
        "issuer": issuer,
        "token_sha256": tok_sha,
        "pubkey_sha256": pub_sha,
        "latest_commit_hash": latest_commit_hash,
        "commit_hash": commit["commit_hash"],
        "seq": commit["commit_body"]["seq"],
        "bundle": bundle,
    }


def verify_signin_receipt(
    bundle: dict[str, Any],
    *,
    signed_token: str | dict[str, Any] | None = None,
    verifying_pubkey_pem: str | None = None,
    expected_issuer: str | None = None,
    expected_latest_commit_hash: str | None = None,
    btc_headers: dict[int, dict[str, Any]] | None = None,
    require_confirmed: bool = False,
) -> dict[str, Any]:
    """Verify a `signin_receipt` disclosure bundle (and optionally the raw third-party signed token) offline."""
    summary = verify_bundle(
        bundle,
        btc_headers=btc_headers,
        require_confirmed=require_confirmed,
    )
    entry = bundle.get("entry")
    if not isinstance(entry, dict) or entry.get("kind") != SIGNIN_RECEIPT_KIND:
        raise VerificationError("Bundle is not a signin_receipt disclosure")
    body = entry.get("body")
    if not isinstance(body, dict):
        raise VerificationError("signin_receipt entry is missing body")

    issuer = body.get("issuer")
    tok_sha = body.get("token_sha256")
    pub_sha = body.get("pubkey_sha256")
    if not isinstance(issuer, str) or not issuer.strip():
        raise VerificationError("signin_receipt is missing valid issuer")
    if not isinstance(tok_sha, str) or not _SHA256_RE.match(tok_sha):
        raise VerificationError("signin_receipt is missing valid token_sha256")
    if not isinstance(pub_sha, str) or not _SHA256_RE.match(pub_sha):
        raise VerificationError("signin_receipt is missing valid pubkey_sha256")

    att = summary.get("attestation") or {}
    if att.get("tier") != "third_party" or att.get("attester") != issuer:
        raise VerificationError("signin_receipt attestation must be third_party matching the receipt issuer")

    if expected_issuer is not None and issuer != expected_issuer:
        raise VerificationError(f"Issuer mismatch: expected {expected_issuer!r}, got {issuer!r}")
    if expected_latest_commit_hash is not None and body.get("latest_commit_hash") != expected_latest_commit_hash:
        raise VerificationError(
            f"latest_commit_hash mismatch: expected {expected_latest_commit_hash!r}, got {body.get('latest_commit_hash')!r}"
        )

    token_signature_verified: bool | None = None
    if (signed_token is None) != (verifying_pubkey_pem is None):
        raise VerificationError("Provide both signed_token and verifying_pubkey_pem to verify third-party signature")
    if signed_token is not None and verifying_pubkey_pem is not None:
        if token_digest(signed_token) != tok_sha:
            raise VerificationError("signed_token SHA-256 does not match committed token_sha256")
        if sha256_hex(verifying_pubkey_pem) != pub_sha:
            raise VerificationError("verifying_pubkey_pem SHA-256 does not match committed pubkey_sha256")
        claims, _ = verify_signed_token(signed_token, verifying_pubkey_pem)
        if claims.get("iss") != issuer:
            raise VerificationError("Signed token 'iss' claim does not match committed issuer")
        token_signature_verified = True

    return {
        **summary,
        "receipt_id": body.get("receipt_id"),
        "issuer": issuer,
        "token_sha256": tok_sha,
        "pubkey_sha256": pub_sha,
        "latest_commit_hash": body.get("latest_commit_hash"),
        "token_signature_verified": token_signature_verified,
    }
