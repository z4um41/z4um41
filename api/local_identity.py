"""Local Ed25519 JWT-SVID keypair generator and short-lived outside token minter."""
from __future__ import annotations

import time
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def generate_keypair() -> tuple[str, str]:
    """Return (private_pem, public_pem) for local EdDSA JWT-SVID signing."""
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


def mint_outside_jwt(
    private_key_pem: str,
    *,
    issuer: str,
    subject: str,
    audience: str,
    ttl_s: int = 120,
    now: int | None = None,
) -> str:
    """Mint a short-lived EdDSA JWT-SVID for a local outside workload."""
    if ttl_s <= 0:
        raise ValueError("ttl_s must be positive")
    ts = int(time.time()) if now is None else now
    claims = {"iss": issuer, "sub": subject, "aud": [audience], "iat": ts, "exp": ts + ttl_s}
    return jwt.encode(claims, private_key_pem, algorithm="EdDSA")
