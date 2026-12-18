"""Keyless authentication for Face Outside Custom LLM & voice transport.

Zero static bearer secrets to store or rotate:
  1. Ephemeral in-RAM Ed25519 per-conversation JWTs (`VoiceSessionAuthority`)
     passed via ElevenLabs `custom_llm_extra_body.zaum_session_token` (or Bearer).
  2. Service-to-service OAuth 2.0 / OIDC / Private-Key JWT verification against
     an asymmetric JWKS endpoint (`OIDCJWKSVerifier`).
  3. Optional mTLS client-certificate verification forwarded by Caddy
     (`X-Client-Cert-Subject` populated from `{http.request.tls.client.subject}`).
"""
from __future__ import annotations

import base64
import os
import time
import uuid
from typing import Any, Callable, Mapping

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class VoiceAuthError(Exception):
    """Raised when keyless Custom LLM / voice transport authentication fails."""

    def __init__(self, detail: str, *, status: int = 401) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class VoiceSessionAuthority:
    """In-RAM ephemeral Ed25519 authority for short-lived per-conversation JWTs.

    The private key exists only in process memory — never persisted to disk,
    Secret Manager, or any third-party voice vendor. Every restart rotates it.
    """

    ISSUER = "zaum-face-outside"
    AUDIENCE = "zaum-face-custom-llm"

    def __init__(self, *, private_key: Ed25519PrivateKey | None = None) -> None:
        self._private_key = private_key or Ed25519PrivateKey.generate()
        self._public_key = self._private_key.public_key()
        self.kid = f"ephem-{uuid.uuid4().hex[:12]}"

    def jwks(self) -> dict[str, Any]:
        raw_pub = self._public_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return {
            "keys": [
                {
                    "kty": "OKP",
                    "crv": "Ed25519",
                    "use": "sig",
                    "alg": "EdDSA",
                    "kid": self.kid,
                    "x": _b64url(raw_pub),
                }
            ]
        }

    def mint_session_token(
        self,
        *,
        subject: str,
        ttl_seconds: int = 900,
        now: int | None = None,
    ) -> dict[str, Any]:
        ttl = max(30, min(int(ttl_seconds), 3600))
        ts = int(time.time()) if now is None else int(now)
        claims = {
            "iss": self.ISSUER,
            "aud": self.AUDIENCE,
            "sub": subject,
            "iat": ts,
            "exp": ts + ttl,
            "jti": uuid.uuid4().hex,
        }
        token = jwt.encode(
            claims,
            self._private_key,
            algorithm="EdDSA",
            headers={"kid": self.kid},
        )
        return {
            "token": token,
            "token_type": "Bearer",
            "subject": subject,
            "expires_in": ttl,
            "custom_llm_extra_body": {"zaum_session_token": token},
        }

    def verify_session_token(self, token: str) -> dict[str, Any]:
        clean = (token or "").strip()
        if not clean:
            raise VoiceAuthError("Missing ephemeral voice session token")
        try:
            claims = jwt.decode(
                clean,
                self._public_key,
                algorithms=["EdDSA"],
                audience=self.AUDIENCE,
                issuer=self.ISSUER,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
        except jwt.PyJWTError as exc:
            raise VoiceAuthError(f"Invalid or expired voice session token: {exc}") from None
        if not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
            raise VoiceAuthError("Voice session token missing subject")
        return claims


class OIDCJWKSVerifier:
    """Asymmetric OAuth 2.0 / OIDC / Private-Key JWT verifier via JWKS.

    Verifies RS256 / ES256 / EdDSA bearer tokens presented by a voice gateway
    (e.g. ElevenLabs Workspace Auth Connections) with zero static secrets.
    """

    ALGORITHMS = ["RS256", "ES256", "EdDSA"]

    def __init__(
        self,
        *,
        jwks_url: str | None = None,
        issuer: str | None = None,
        audience: str | None = None,
        jwk_client: Any = None,
    ) -> None:
        self.jwks_url = (jwks_url or "").strip()
        self.issuer = (issuer or "").strip() or None
        self.audience = (audience or "").strip() or None
        self._jwk_client = jwk_client

    @classmethod
    def from_env(cls) -> OIDCJWKSVerifier | None:
        jwks_url = os.environ.get("ZAUM_CUSTOM_LLM_JWKS_URL", "").strip()
        if not jwks_url:
            return None
        return cls(
            jwks_url=jwks_url,
            issuer=os.environ.get("ZAUM_CUSTOM_LLM_ISSUER", "").strip() or None,
            audience=os.environ.get("ZAUM_CUSTOM_LLM_AUDIENCE", "").strip() or None,
        )

    def _client(self) -> Any:
        if self._jwk_client is None:
            self._jwk_client = jwt.PyJWKClient(
                self.jwks_url,
                cache_jwk_set=True,
                lifespan=300,
            )
        return self._jwk_client

    def verify_bearer(self, token: str) -> dict[str, Any]:
        clean = (token or "").strip()
        if not clean:
            raise VoiceAuthError("Missing OIDC/JWKS bearer token")
        try:
            signing_key = self._client().get_signing_key_from_jwt(clean)
            options = {"require": ["exp"]}
            kwargs: dict[str, Any] = {
                "algorithms": self.ALGORITHMS,
                "options": options,
            }
            if self.issuer:
                kwargs["issuer"] = self.issuer
            if self.audience:
                kwargs["audience"] = self.audience
            else:
                options["verify_aud"] = False
            return jwt.decode(clean, signing_key.key, **kwargs)
        except jwt.PyJWTError as exc:
            raise VoiceAuthError(f"Invalid OIDC/JWKS bearer token: {exc}") from None


def verify_mtls_headers(
    headers: Mapping[str, str],
    *,
    require_mtls: bool | None = None,
    allowed_subjects: tuple[str, ...] | None = None,
) -> str | None:
    """Verify Caddy-forwarded mTLS client certificate headers when required.

    Caddy strips any untrusted X-Client-Cert-Subject header and populates it
    from `{http.request.tls.client.subject}` when a client certificate validates
    against the configured trusted CA.
    """
    if require_mtls is None:
        require_mtls = os.environ.get("ZAUM_CUSTOM_LLM_REQUIRE_MTLS", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
    if allowed_subjects is None:
        raw_allowed = os.environ.get("ZAUM_CUSTOM_LLM_MTLS_ALLOWED_SUBJECTS", "").strip()
        allowed_subjects = tuple(s.strip() for s in raw_allowed.split(",") if s.strip())

    subject = (headers.get("x-client-cert-subject") or "").strip()
    if not require_mtls and not allowed_subjects:
        return subject or None

    if not subject:
        raise VoiceAuthError("Client certificate (mTLS) required")
    if allowed_subjects and subject not in allowed_subjects:
        raise VoiceAuthError("Client certificate subject is not authorized", status=403)
    return subject


def extract_bearer_token(headers: Mapping[str, str]) -> str:
    auth = (headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


OwnerVerifier = Callable[[Mapping[str, str]], Any]
