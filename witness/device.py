"""Hardware-key observation signing & offline verification (Layer 1 of Dual-Anchor Witness)."""
from __future__ import annotations

import base64
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .store import canonical_json, sha256_hex


def generate_device_keypair() -> tuple[str, str]:
    """Generate an Ed25519 (private_pem, public_pem) pair modeling a device hardware key."""
    priv = Ed25519PrivateKey.generate()
    priv_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    pub_pem = priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return priv_pem, pub_pem


def sign_observation(private_key_pem: str, observation: dict[str, Any]) -> dict[str, Any]:
    """Sign one observation window cleanly with the device Ed25519 private key."""
    priv = serialization.load_pem_private_key(private_key_pem.encode("ascii"), password=None)
    if not isinstance(priv, Ed25519PrivateKey):
        raise ValueError("Device signing key must be Ed25519")
    canon = canonical_json(observation)
    obs_hash = sha256_hex(canon)
    sig_b64 = base64.b64encode(priv.sign(canon.encode("utf-8"))).decode("ascii")
    pub_pem = priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return {
        "device_pubkey_pem": pub_pem,
        "observation": observation,
        "observation_hash": obs_hash,
        "device_signature_b64": sig_b64,
    }


def verify_device_observation(signed_obs: dict[str, Any]) -> str:
    """Verify Layer-1 hardware signature and hash of a signed observation; return observation_hash."""
    required = {"device_pubkey_pem", "observation", "observation_hash", "device_signature_b64"}
    if not isinstance(signed_obs, dict) or not required <= set(signed_obs):
        raise ValueError("Signed observation is missing required hardware signature fields")
    canon = canonical_json(signed_obs["observation"])
    expected_hash = sha256_hex(canon)
    if expected_hash != signed_obs["observation_hash"]:
        raise ValueError("Observation hash mismatch: observation payload was modified")
    try:
        pub = serialization.load_pem_public_key(str(signed_obs["device_pubkey_pem"]).encode("ascii"))
        if not isinstance(pub, Ed25519PublicKey):
            raise ValueError("Device public key must be Ed25519")
        sig = base64.b64decode(signed_obs["device_signature_b64"], validate=True)
        pub.verify(sig, canon.encode("utf-8"))
    except (ValueError, InvalidSignature, UnicodeEncodeError) as exc:
        raise ValueError(f"Hardware device signature invalid: {exc}") from None
    return expected_hash
