"""Tests for signed sign-in receipt storage and offline verification (Task 1.1)."""
from __future__ import annotations

import base64
import copy
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from witness import (
    SIGNIN_RECEIPT_KIND,
    SignInReceiptStore,
    VerificationError,
    WitnessStore,
    canonical_json,
    record_signin_receipt,
    sha256_hex,
    sign_oidc_receipt_token,
    verify_signin_receipt,
)
from witness.device import generate_device_keypair


def test_oidc_signin_receipt_stored_privately_and_committed_by_hash(tmp_path):
    witness = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    receipts = SignInReceiptStore(tmp_path / "signin_receipts")

    # Seed an initial commit so we can bind latest_commit_hash
    c0, _ = witness.commit_tick([{"kind": "boot", "id": "1", "body": {"ok": True}}])
    prior_head = c0["commit_hash"]

    idp_priv_pem, idp_pub_pem = generate_device_keypair()
    claims = {
        "iss": "https://idp.example.org",
        "sub": "user-12345",
        "aud": "zaum-outside-workplace",
        "iat": 1765520000,
        "exp": 1765523600,
        "nonce": "bearer-secret-nonce-xyz987",
    }
    token = sign_oidc_receipt_token(idp_priv_pem, claims, key_id="idp-key-2026")

    recorded = record_signin_receipt(
        witness,
        receipts,
        signed_token=token,
        verifying_pubkey_pem=idp_pub_pem,
        receipt_id="oidc-workplace-1",
        latest_commit_hash=prior_head,
    )
    assert recorded["issuer"] == "https://idp.example.org"
    assert recorded["token_sha256"] == sha256_hex(token)
    assert recorded["pubkey_sha256"] == sha256_hex(idp_pub_pem)
    assert recorded["latest_commit_hash"] == prior_head

    # Raw bearer token MUST NEVER appear in the witness commit or selective disclosure bundle
    bundle = recorded["bundle"]
    bundle_json = json.dumps(bundle)
    assert token not in bundle_json
    assert "bearer-secret-nonce-xyz987" not in bundle_json
    assert bundle["entry"]["kind"] == SIGNIN_RECEIPT_KIND
    assert bundle["attestation"] == {"tier": "third_party", "attester": "https://idp.example.org"}

    # Person-side store retains full signed token and verifying key with 0600 permissions
    stored = receipts.load_receipt("oidc-workplace-1")
    assert stored["signed_token"] == token
    assert stored["verifying_pubkey_pem"] == idp_pub_pem
    assert receipts.load_verifying_key(recorded["pubkey_sha256"]) == idp_pub_pem
    assert receipts.list_receipt_ids() == ["oidc-workplace-1"]

    # Offline verification without raw token verifies witness commit + third-party attestation
    summary_hash_only = verify_signin_receipt(
        bundle,
        expected_issuer="https://idp.example.org",
        expected_latest_commit_hash=prior_head,
    )
    assert summary_hash_only["verified"] is True
    assert summary_hash_only["token_signature_verified"] is None
    assert summary_hash_only["latest_commit_hash"] == prior_head

    # Full offline verification with stored signed token + verifying key checks Ed25519 signature too
    summary_full = verify_signin_receipt(
        bundle,
        signed_token=stored["signed_token"],
        verifying_pubkey_pem=stored["verifying_pubkey_pem"],
        expected_issuer="https://idp.example.org",
        expected_latest_commit_hash=prior_head,
    )
    assert summary_full["verified"] is True
    assert summary_full["token_signature_verified"] is True


def test_structured_signin_receipt_and_tamper_rejections(tmp_path):
    witness = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    receipts = SignInReceiptStore(tmp_path / "signin_receipts")

    idp_priv = Ed25519PrivateKey.generate()
    idp_pub_pem = idp_priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    payload = {
        "iss": "https://auth.partner.example",
        "sub": "acct-99",
        "iat": 1765521000,
    }
    sig_b64 = base64.b64encode(idp_priv.sign(canonical_json(payload).encode("utf-8"))).decode("ascii")
    structured = {"payload": payload, "signature_b64": sig_b64, "key_id": "k1"}

    recorded = record_signin_receipt(
        witness,
        receipts,
        signed_token=structured,
        verifying_pubkey_pem=idp_pub_pem,
    )
    bundle = recorded["bundle"]
    res = verify_signin_receipt(
        bundle,
        signed_token=structured,
        verifying_pubkey_pem=idp_pub_pem,
    )
    assert res["token_signature_verified"] is True

    # Tampered token rejected on record and verify
    tampered = copy.deepcopy(structured)
    tampered["payload"]["sub"] = "acct-evil"
    with pytest.raises(VerificationError):
        record_signin_receipt(witness, receipts, signed_token=tampered, verifying_pubkey_pem=idp_pub_pem)
    with pytest.raises(VerificationError, match="SHA-256"):
        verify_signin_receipt(bundle, signed_token=tampered, verifying_pubkey_pem=idp_pub_pem)

    # Wrong verifying key rejected
    _, other_pub_pem = generate_device_keypair()
    with pytest.raises(VerificationError, match="verifying_pubkey_pem"):
        verify_signin_receipt(bundle, signed_token=structured, verifying_pubkey_pem=other_pub_pem)

    # Wrong expected_latest_commit_hash rejected
    with pytest.raises(VerificationError, match="latest_commit_hash"):
        verify_signin_receipt(bundle, expected_latest_commit_hash="0" * 64)
