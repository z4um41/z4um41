"""Tests for pluggable owner authentication and outside platform identity verifiers."""
import asyncio
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from api.auth import Authentication
from api.local_identity import generate_keypair, mint_outside_jwt
from api.outside_identity import OutsideAuthentication, Settings
from api.problems import Failure


class _FakeRegistry:
    def __init__(self, rows=None):
        self.rows = rows or {}

    async def identities(self):
        return {"@prime:zaum.local": "prime"}

    @asynccontextmanager
    async def acquire(self, **kwargs):
        yield self

    async def fetchrow(self, query, issuer, subject, **kwargs):
        return self.rows.get((issuer, subject))


class _Headers:
    def __init__(self, auth=None):
        self._auth = auth

    def getlist(self, name):
        return [self._auth] if name.lower() == "authorization" and self._auth is not None else []


def test_owner_bearer_token_and_insecure_local_homeserver():
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(ValueError):
        Authentication(matrix_http=http, homeserver="http://synapse:8008", insides=_FakeRegistry(),
                       owner_login="owner", hs_token="hs", timeout_s=1.0,
                       owner_auth_mode="bearer_token", owner_token="secret-owner")

    auth = Authentication(matrix_http=http, homeserver="http://synapse:8008", insides=_FakeRegistry(),
                          owner_login="owner", hs_token="hs-secret", timeout_s=1.0,
                          allow_insecure_local_homeserver=True,
                          owner_auth_mode="bearer_token", owner_token="owner-secret")

    async def run():
        p = await auth.authenticate(SimpleNamespace(headers=_Headers("Bearer owner-secret"), client=None))
        assert p.kind == "owner" and p.subject == "owner"
        hs = await auth.authenticate(SimpleNamespace(headers=_Headers("Bearer hs-secret"), client=None))
        assert hs.kind == "homeserver"
        with pytest.raises(Failure) as err:
            await auth.authenticate(SimpleNamespace(headers=_Headers(None), client=None))
        assert err.value.status == 401
        with pytest.raises(Failure) as err2:
            await auth.authenticate(SimpleNamespace(headers=_Headers("Bearer wrong-token"), client=None))
        assert err2.value.status == 401

    asyncio.run(run())


def test_local_jwt_outside_verifier_enforces_expiry_and_revocation():
    priv_pem, pub_pem = generate_keypair()
    issuer = "spiffe://zaum.local"
    subject = "spiffe://zaum.local/outside/null"
    reg = _FakeRegistry({(issuer, subject): {"being": "null", "revoked_at": None}})
    settings = Settings(verifier="local_jwt", public_key_pem=pub_pem, issuer=issuer,
                        trust_domain="zaum.local", audience="zaum-api", max_remaining_s=300, timeout_s=1.0)
    auth = OutsideAuthentication(settings, reg)

    tok = mint_outside_jwt(priv_pem, issuer=issuer, subject=subject, audience="zaum-api", ttl_s=120)
    other_priv, _ = generate_keypair()
    bad_sig = mint_outside_jwt(other_priv, issuer=issuer, subject=subject, audience="zaum-api", ttl_s=120)
    expired = mint_outside_jwt(priv_pem, issuer=issuer, subject=subject, audience="zaum-api", ttl_s=10, now=int(time.time()) - 100)

    async def run():
        p = await auth.authenticate(tok)
        assert p.kind == "outside" and p.being == "null" and p.subject == subject
        with pytest.raises(Failure) as e1:
            await auth.authenticate(bad_sig)
        assert e1.value.status == 401
        with pytest.raises(Failure) as e2:
            await auth.authenticate(expired)
        assert e2.value.status == 401
        reg.rows[(issuer, subject)]["revoked_at"] = "2026-12-10T00:00:00Z"
        with pytest.raises(Failure) as e3:
            await auth.authenticate(tok)
        assert e3.value.status == 401 and e3.value.cause == "revoked_token"

    asyncio.run(run())


def test_oidc_jwks_verifier():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_pub = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk_pub["kid"] = "k1"
    jwk_pub["alg"] = "RS256"
    jwks_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"keys": [jwk_pub]})))

    issuer = "https://accounts.google.com"
    subject = "spiffe://zaum.local/outside/cloud"
    reg = _FakeRegistry({(issuer, subject): {"being": "cloud", "revoked_at": None}})
    settings = Settings(verifier="oidc", jwks_url="https://idp.example/.well-known/jwks.json",
                        issuer=issuer, trust_domain="zaum.local", audience="zaum-api",
                        max_remaining_s=300, timeout_s=1.0)
    auth = OutsideAuthentication(settings, reg, http=jwks_client)

    pem = private_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    token = jwt.encode({"iss": issuer, "sub": subject, "aud": "zaum-api", "exp": int(time.time()) + 120},
                       pem, algorithm="RS256", headers={"kid": "k1"})

    async def run():
        p = await auth.authenticate(token)
        assert p.being == "cloud"

        # Disallowed algorithm (HS256 / none) in token header refused cleanly 401
        jwk_no_alg = {k: v for k, v in jwk_pub.items() if k != "alg"}
        jwks_no_alg_client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"keys": [jwk_no_alg]}))
        )
        auth_no_alg = OutsideAuthentication(settings, reg, http=jwks_no_alg_client)
        hs_token = jwt.encode(
            {"iss": issuer, "sub": subject, "aud": "zaum-api", "exp": int(time.time()) + 120},
            "symmetric-secret",
            algorithm="HS256",
            headers={"kid": "k1"},
        )
        with pytest.raises(Failure) as bad_alg:
            await auth_no_alg.authenticate(hs_token)
        assert bad_alg.value.status == 401

    asyncio.run(run())
