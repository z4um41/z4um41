"""Platform outside identity verification (SPIRE, local Ed25519/RSA JWT, or OIDC JWKS), then DB registration."""
import asyncio
import json
import time
from typing import Literal
from urllib.parse import urlsplit

import asyncpg
import httpx
import jwt
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .problems import Failure

ALLOWED_OIDC_ALGS = frozenset({'RS256', 'RS384', 'RS512', 'ES256', 'ES384', 'EdDSA'})


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    verifier: Literal['spire', 'local_jwt', 'oidc'] = 'spire'
    socket: str | None = None
    public_key_pem: str | None = None
    jwks_url: str | None = None
    issuer: str
    trust_domain: str
    audience: str
    max_remaining_s: int = Field(gt=0)
    timeout_s: float = Field(gt=0)

    @model_validator(mode='after')
    def explicit(self):
        if not self.audience or not self.issuer:
            raise ValueError('Explicit issuer and audience required')
        if self.verifier == 'spire':
            if not self.socket or not self.socket.startswith('unix:///'):
                raise ValueError('Explicit Unix Workload API socket required for spire verifier')
        elif self.verifier == 'local_jwt':
            if not self.public_key_pem:
                raise ValueError('Explicit public_key_pem required for local_jwt verifier')
        elif self.verifier == 'oidc':
            if not self.jwks_url or not self.jwks_url.startswith(('https://', 'http://')):
                raise ValueError('Explicit jwks_url required for oidc verifier')
        domain = urlsplit('spiffe://' + self.trust_domain)
        if not self.trust_domain or domain.netloc != self.trust_domain or domain.path or domain.query or domain.fragment:
            raise ValueError('Explicit SPIFFE trust domain required')
        return self


class OutsideAuthentication:
    def __init__(self, settings, pool, *, http: httpx.AsyncClient | None = None):
        self.settings, self.pool = settings, pool
        self._http = http

    def _verify_spire(self, token):
        import grpc
        from spiffe import WorkloadApiClient
        from spiffe.errors import PySpiffeError
        from spiffe.svid.errors import JwtSvidError, TokenExpiredError
        from spiffe.spiffe_id.spiffe_id import SpiffeIdError
        try:
            with WorkloadApiClient(socket_path=self.settings.socket,
                                   default_timeout=self.settings.timeout_s) as verifier:
                return str(verifier.validate_jwt_svid(token, self.settings.audience).spiffe_id)
        except PySpiffeError as error:
            cause = error.__cause__
            if isinstance(cause, TokenExpiredError):
                raise Failure(401, 'outside-token', 'JWT-SVID has expired', cause='expired_token') from None
            if isinstance(cause, (JwtSvidError, SpiffeIdError)):
                raise Failure(401, 'outside-token', 'Invalid JWT-SVID', cause='unknown_token') from None
            if isinstance(cause, grpc.RpcError) and cause.code() == grpc.StatusCode.INVALID_ARGUMENT:
                raise Failure(401, 'outside-token', 'SPIRE refused the JWT-SVID', cause='unknown_token') from None
            raise Failure(503, 'outside-verifier', 'SPIRE identity verification is unavailable') from None

    def _verify_local_jwt(self, token):
        try:
            claims = jwt.decode(
                token,
                self.settings.public_key_pem,
                algorithms=['EdDSA', 'RS256', 'ES256'],
                audience=self.settings.audience,
                issuer=self.settings.issuer,
                options={'require': ['exp', 'iss', 'sub', 'aud']},
            )
            return claims['sub']
        except jwt.ExpiredSignatureError:
            raise Failure(401, 'outside-token', 'JWT-SVID has expired', cause='expired_token') from None
        except jwt.PyJWTError:
            raise Failure(401, 'outside-token', 'Invalid local JWT-SVID', cause='unknown_token') from None

    async def _verify_oidc(self, token):
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise Failure(401, 'outside-token', 'Malformed OIDC JWT', cause='malformed') from None
        try:
            if self._http is not None:
                resp = await self._http.get(self.settings.jwks_url, timeout=self.settings.timeout_s)
            else:
                async with httpx.AsyncClient(trust_env=False) as client:
                    resp = await client.get(self.settings.jwks_url, timeout=self.settings.timeout_s)
            if resp.status_code != 200:
                raise Failure(503, 'outside-verifier', 'OIDC JWKS endpoint failed')
            jwks = resp.json()
        except httpx.HTTPError:
            raise Failure(503, 'outside-verifier', 'OIDC JWKS endpoint is unreachable') from None
        except ValueError:
            raise Failure(503, 'outside-verifier', 'OIDC JWKS returned invalid JSON') from None

        keys = jwks.get('keys') if isinstance(jwks, dict) else None
        if not isinstance(keys, list):
            raise Failure(503, 'outside-verifier', 'OIDC JWKS missing keys list')
        kid = header.get('kid')
        matched = [k for k in keys if not kid or k.get('kid') == kid]
        for jwk_dict in matched:
            try:
                alg = jwk_dict.get('alg') or header.get('alg') or 'RS256'
                if alg not in ALLOWED_OIDC_ALGS:
                    continue
                public_key = jwt.PyJWK.from_dict(jwk_dict).key
                claims = jwt.decode(
                    token,
                    public_key,
                    algorithms=[alg],
                    audience=self.settings.audience,
                    issuer=self.settings.issuer,
                    options={'require': ['exp', 'iss', 'sub', 'aud']},
                )
                return claims['sub']
            except jwt.ExpiredSignatureError:
                raise Failure(401, 'outside-token', 'OIDC token has expired', cause='expired_token') from None
            except jwt.PyJWTError:
                continue
        raise Failure(401, 'outside-token', 'Invalid OIDC token', cause='unknown_token')

    def verify(self, token):
        if self.settings.verifier == 'spire':
            return self._verify_spire(token)
        if self.settings.verifier == 'local_jwt':
            return self._verify_local_jwt(token)
        raise RuntimeError('oidc verification must be awaited')

    async def authenticate(self, token):
        from .auth import Principal
        try:
            claims = jwt.decode(token, options={'verify_signature': False})
        except jwt.PyJWTError:
            raise Failure(401, 'outside-token', 'Malformed JWT-SVID', cause='malformed') from None
        if claims.get('iss') != self.settings.issuer:
            raise Failure(401, 'outside-issuer', 'JWT-SVID issuer is not configured', cause='unknown_token')
        subject = claims.get('sub')
        try:
            parsed = urlsplit(subject) if isinstance(subject, str) else None
        except ValueError:
            parsed = None
        if parsed is None or parsed.scheme != 'spiffe' or parsed.netloc != self.settings.trust_domain:
            raise Failure(401, 'outside-subject', 'JWT-SVID subject is outside the configured trust domain', cause='unknown_token')
        expiry = claims.get('exp')
        if type(expiry) not in (int, float):
            raise Failure(401, 'outside-token', 'JWT-SVID needs a numeric expiry', cause='malformed')
        remaining = expiry - time.time()
        if remaining <= 0:
            raise Failure(401, 'outside-token', 'JWT-SVID has expired', cause='expired_token')
        if not 0 < remaining <= self.settings.max_remaining_s:
            raise Failure(401, 'outside-token', 'JWT-SVID exceeds the configured lifetime', cause='unknown_token')
        if self.settings.verifier == 'oidc':
            verified = await self._verify_oidc(token)
        else:
            verified = await asyncio.to_thread(self.verify, token)
        if verified != subject:
            raise Failure(503, 'outside-verifier', 'Verifier returned a different subject')
        try:
            async with self.pool.acquire(timeout=self.settings.timeout_s) as conn:
                row = await conn.fetchrow('SELECT being, revoked_at FROM api.outside_identities '
                    'WHERE issuer=$1 AND subject=$2', self.settings.issuer, verified, timeout=self.settings.timeout_s)
        except (asyncpg.PostgresError, TimeoutError, OSError):
            raise Failure(503, 'outside-registration', 'Outside registration store is unavailable') from None
        if row is None:
            raise Failure(403, 'outside-registration', 'Outside identity is not registered', cause='no_grant')
        if row['revoked_at'] is not None:
            raise Failure(401, 'outside-registration', 'Outside registration is revoked', cause='revoked_token')
        return Principal('outside', verified, row['being'], self.settings.issuer)
