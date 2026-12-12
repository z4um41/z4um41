"""Short-lived Ed25519 JWT-SVID minter for standalone outside processes."""
from __future__ import annotations

import time
import jwt


def mint_local_jwt(
    private_key_pem: str,
    *,
    issuer: str,
    subject: str,
    audience: str,
    ttl_s: int = 120,
    now: int | None = None,
) -> str:
    """Mint a short-lived EdDSA JWT-SVID for Zaum API outside authentication."""
    if ttl_s <= 0:
        raise ValueError("ttl_s must be positive")
    ts = int(time.time()) if now is None else now
    claims = {"iss": issuer, "sub": subject, "aud": [audience], "iat": ts, "exp": ts + ttl_s}
    return jwt.encode(claims, private_key_pem, algorithm="EdDSA")
