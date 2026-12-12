"""ЗАУМ tokens for outsides (internal-dialogue, ratified by the human 2026-11-15; tasks 3.2 and 3.3).

One definition for both halves: the host broker issues a token, and every service checks it, with the factors the
ratified spec requires on every call.

- The token is a compact JWS signed with the broker's Ed25519 key. It names the outside, its being, the grants the
  registry gave it at issue time, the context it was issued for (host, unit, Unix user) and the thumbprint of the
  session key the outside generated for it (`cnf.jkt`). It lasts LIFETIME_S (decision 1: 10 minutes).
- Each request carries a fresh DPoP proof (RFC 9449) signed by that session key: method, URL, time, a nonce, and the
  token's hash. A copied token without the key fails, and that is an identity signal: the token is revoked.
- Context: the token is accepted only by a service on the host whose broker issued it (outsides elsewhere wait for
  decision 4).
- Grant: the call's (service, operation) must be one the token carries.
- The deny list is asked first, by token id and by outside.

`Refused` says why, and whether the reason is an identity signal that revokes the token at once (decision 3).
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

LIFETIME_S = 600
PROOF_WINDOW_S = 60


class Refused(PermissionError):
    def __init__(self, reason: str, *, cause: str, revoke: bool = False) -> None:
        super().__init__(reason)
        self.reason, self.cause, self.revoke = reason, cause, revoke


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def jwk(public_key: Ed25519PublicKey) -> dict:
    return {"kty": "OKP", "crv": "Ed25519", "x": b64u(public_key.public_bytes(Encoding.Raw, PublicFormat.Raw))}


def thumbprint(key: dict) -> str:
    """RFC 7638: the SHA-256 of the key's required members, in order, without whitespace."""
    if not isinstance(key, dict) or key.get("kty") != "OKP" or key.get("crv") != "Ed25519" or not isinstance(key.get("x"), str):
        raise Refused("the proof key is not an Ed25519 JWK", revoke=True, cause="malformed")
    canonical = json.dumps({"crv": key["crv"], "kty": key["kty"], "x": key["x"]}, separators=(",", ":"),
                           sort_keys=True)
    return b64u(hashlib.sha256(canonical.encode()).digest())


def _public(key: dict) -> Ed25519PublicKey:
    thumbprint(key)
    try:
        return Ed25519PublicKey.from_public_bytes(unb64u(key["x"]))
    except ValueError as e:
        raise Refused(f"the proof key is not an Ed25519 public key: {e}", revoke=True, cause="malformed")


def sign(header: dict, claims: dict, private_key: Ed25519PrivateKey) -> str:
    head = b64u(json.dumps(header, separators=(",", ":"), sort_keys=True).encode())
    body = b64u(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    return f"{head}.{body}.{b64u(private_key.sign(f'{head}.{body}'.encode()))}"


def _parts(token: str) -> tuple[dict, dict, bytes, bytes]:
    if not isinstance(token, str) or token.count(".") != 2:
        raise Refused("not a compact JWS", cause="malformed")
    head, body, sig = token.split(".")
    try:
        header, claims, signature = json.loads(unb64u(head)), json.loads(unb64u(body)), unb64u(sig)
    except (ValueError, json.JSONDecodeError) as e:
        raise Refused(f"malformed JWS: {e}", cause="malformed")
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise Refused("malformed JWS: its header and claims must be JSON objects", cause="malformed")
    return header, claims, f"{head}.{body}".encode(), signature


def _shape(claims: dict) -> None:
    """A broker-signed token's claims have the types the checks read; anything else is refused, never guessed."""
    if not (isinstance(claims.get("ctx"), dict) and isinstance(claims.get("cnf"), dict)
            and isinstance(claims.get("grants"), list) and all(isinstance(g, dict) for g in claims["grants"])
            and isinstance(claims.get("jti"), str) and type(claims.get("outside_id")) is int
            and type(claims.get("iat")) is int and type(claims.get("exp")) is int):
        raise Refused("malformed token claims", cause="malformed")
    for g in claims["grants"]:
        if type(g.get("grant_id")) is not int or not isinstance(g.get("operations"), list) or not (
                g.get("expires_at") is None
                                                               or isinstance(g["expires_at"], str)):
            raise Refused("malformed token grant", cause="malformed")


def _verify(public_key: Ed25519PublicKey, signed: bytes, signature: bytes, what: str, revoke: bool) -> None:
    try:
        public_key.verify(signature, signed)
    except InvalidSignature:
        raise Refused(f"the {what} signature does not verify", revoke=revoke, cause="bad_signature")


def issue(broker_key: Ed25519PrivateKey, *, kid: str, host: str, vouched: dict, session_jwk: dict, now: int) -> str:
    """A token for the outside the registry vouched for (identity.registry.vouch), bound to its session key. It
    lasts exactly LIFETIME_S; the lifetime is fixed by the ratified contract, not chosen per token."""
    claims = {"iss": f"broker:{host}", "sub": f"outside:{vouched['outside_id']}", "being": vouched["being"],
              "outside_id": vouched["outside_id"], "grants": vouched["grants"],
              "ctx": {"host": host, "unit": vouched["unit"], "unix_user": vouched["unix_user"]},
              "cnf": {"jkt": thumbprint(session_jwk)}, "iat": now, "exp": now + LIFETIME_S,
              "jti": secrets.token_urlsafe(16)}
    return sign({"alg": "EdDSA", "typ": "at+jwt", "kid": kid}, claims, broker_key)


def proof(session_key: Ed25519PrivateKey, *, method: str, url: str, token: str, now: int) -> str:
    """The outside's DPoP proof for one request."""
    return sign({"alg": "EdDSA", "typ": "dpop+jwt", "jwk": jwk(session_key.public_key())},
                {"htm": method, "htu": url, "iat": now, "jti": secrets.token_urlsafe(16),
                 "ath": b64u(hashlib.sha256(token.encode()).digest())}, session_key)


@dataclass
class Brokers:
    """The brokers a service trusts: kid -> (host, public JWK), from deploy/broker_keys.json."""
    keys: dict

    @classmethod
    def load(cls, doc: dict) -> "Brokers":
        if not isinstance(doc, dict) or not all(isinstance(v, dict) and set(v) == {"host", "jwk"} for v in doc.values()):
            raise ValueError("broker keys map each kid to its host and public JWK")
        return cls({kid: (v["host"], _public(v["jwk"])) for kid, v in doc.items()})


def check(token: str, proof_jws: str, *, method: str, url: str, service: str, operation: str, service_host: str,
          brokers: Brokers, now: int, seen: Callable[[str, int], bool],
          denied: Callable[[str, int], Optional[str]]) -> dict:
    """The token's claims if every factor holds; otherwise Refused, with revoke=True for an identity signal.

    `seen(jti, until)` records a proof id and says whether it was already used; `denied(jti, outside_id)` returns
    the reason a token or outside is on the deny list, or None."""
    header, claims, signed, signature = _parts(token)
    if header.get("alg") != "EdDSA" or header.get("typ") != "at+jwt" or header.get("kid") not in brokers.keys:
        raise Refused("the token is not from a broker this service trusts", cause="unknown_token")
    host, key = brokers.keys[header["kid"]]
    _verify(key, signed, signature, "token", revoke=False)
    _shape(claims)
    reason = denied(claims["jti"], claims["outside_id"])
    if reason is not None:
        raise Refused(f"revoked: {reason}", cause="revoked_token")
    if claims["exp"] - claims["iat"] != LIFETIME_S:
        raise Refused(f"the token lasts {claims['exp'] - claims['iat']} s; a token lasts exactly {LIFETIME_S} s", cause="malformed")
    if now >= claims["exp"]:
        raise Refused("the token has expired", cause="expired_token")
    if claims.get("iss") != f"broker:{host}" or claims["ctx"].get("host") != host:
        raise Refused("the token's issuer and context disagree with its broker", revoke=True, cause="unknown_token")
    if host != service_host:
        raise Refused(f"the token was issued on {host}, and this service runs on {service_host}", revoke=True, cause="wrong_host")

    p_header, p_claims, p_signed, p_signature = _parts(proof_jws)
    if p_header.get("alg") != "EdDSA" or p_header.get("typ") != "dpop+jwt" or not isinstance(p_header.get("jwk"), dict):
        raise Refused("the request carries no valid proof of the session key", revoke=True, cause="bad_signature")
    if thumbprint(p_header["jwk"]) != claims["cnf"].get("jkt"):
        raise Refused("the proof is signed by another key than the token's session key", revoke=True, cause="bad_signature")
    _verify(_public(p_header["jwk"]), p_signed, p_signature, "proof", revoke=True)
    if p_claims.get("ath") != b64u(hashlib.sha256(token.encode()).digest()):
        raise Refused("the proof was made for another token", revoke=True, cause="bad_signature")
    if p_claims.get("htm") != method or p_claims.get("htu") != url:
        raise Refused("the proof was made for another request", cause="bad_signature")
    if not isinstance(p_claims.get("iat"), int) or abs(now - p_claims["iat"]) > PROOF_WINDOW_S:
        raise Refused("the proof is not fresh", cause="stale_timestamp")
    if not isinstance(p_claims.get("jti"), str) or seen(p_claims["jti"], p_claims["iat"] + PROOF_WINDOW_S):
        raise Refused("the proof was already used", cause="replayed_nonce")

    if not _granted(claims, service, operation, now):
        raise Refused(f"the token carries no grant for {service}/{operation}", cause="no_grant")
    return claims


def _granted(claims: dict, service: str, operation: str, now: int, live: Optional[set] = None) -> bool:
    """Whether one of the token's grants names this call and has not ended; with `live`, only grants still
    unrevoked in the registry count."""
    for grant in claims["grants"]:
        if grant.get("service") == service and operation in grant["operations"]:
            if live is not None and grant["grant_id"] not in live:
                continue  # revoked in the registry since the token was issued
            ends = grant.get("expires_at")
            try:
                ended = ends is not None and datetime.fromisoformat(ends).timestamp() <= now
            except ValueError:
                raise Refused(f"malformed token grant: expires_at {ends!r}", cause="malformed")
            if ended:
                continue  # a grant that ended inside the token's lifetime no longer counts
            return True
    return False


# Each service's routes as (service, operation): what a token's grant must name for the call. A route not listed
# here cannot be called with a token at all.
OPERATIONS = {
    "being": [
        ("POST", r"/dialogue", "dialogue.send"),
        ("GET", r"/dialogue(/\d+)?", "dialogue.read"),
        ("POST", r"/queue", "queue.add"),
        ("POST", r"/work/claim", "work.claim"),
        ("POST", r"/work/\d+/append", "work.append"),
        ("POST", r"/work/\d+/finish", "work.finish"),
        ("GET", r"/work/\d+", "work.read"),
        ("POST", r"/loop_turns", "loop_turns.add"),
        ("GET", r"/summaries", "summaries.read"),
        ("POST", r"/summaries", "summaries.add"),
        ("POST", r"/archive/items", "archive.add"),
        ("GET", r"/archive/items/[^/]+", "archive.read"),
        ("PUT", r"/archive/blobs/[^/]+", "archive.add"),
        ("GET", r"/archive/blobs/[^/]+", "archive.read"),
        ("POST", r"/archive/(search|find)", "archive.search"),
    ],
    # The model API's calls an outside makes for its own work. Request allowances are the inside's; pointers,
    # records, replays and probes are the owner's and the doctor's: no token reaches them.
    "model": [
        ("POST", r"/chat", "chat"),
        ("POST", r"/quote", "quote"),
        ("POST", r"/tools/(admit|start|finish|status)", "tools"),
        ("GET", r"/analysis/kinds", "analysis.read"),
        ("POST", r"/analyze", "analyze"),
        ("GET", r"/spend", "spend.read"),
        ("POST", r"/(image|speech|sound|hear|video|assemble)", "media"),
        ("GET", r"/(image/routes|video/routes|voices)", "media.read"),
    ],
}


def operation(service: str, method: str, path: str) -> str:
    import re
    for m, pattern, op in OPERATIONS.get(service, []):
        if m == method and re.fullmatch(pattern, path):
            return op
    raise Refused(f"{method} {path} cannot be called with an outside token", cause="no_grant")


class Replays:
    """Proof ids seen within their window, in this process."""

    def __init__(self) -> None:
        self.until: dict[str, int] = {}

    def seen(self, jti: str, until: int) -> bool:
        import time
        now = int(time.time())
        for k in [k for k, v in self.until.items() if v < now]:
            del self.until[k]
        hit = jti in self.until
        self.until[jti] = max(until, self.until.get(jti, 0))
        return hit


class DenyFile:
    """An append-only deny list in one JSON Lines file, read on every check, so a revocation holds from the next
    call in every process that reads it. Each line names a token (`jti`) or a whole outside (`outside_id`), with
    the reason the outside is told. The evaluator (task 3.4) may replace this store; the check asks only `denied`."""

    def __init__(self, path) -> None:
        from pathlib import Path
        self.path = Path(path)

    def _lines(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def denied(self, jti, outside_id) -> Optional[str]:
        for line in self._lines():
            if (line.get("jti") is not None and line["jti"] == jti) or \
                    (line.get("outside_id") is not None and line["outside_id"] == outside_id):
                return line["reason"]
        return None

    def revoke(self, *, reason: str, jti: Optional[str] = None, outside_id: Optional[int] = None) -> None:
        import os
        from datetime import timezone
        if (jti is None) == (outside_id is None):
            raise ValueError("a revocation names a token or an outside")
        line = {"jti": jti, "outside_id": outside_id, "reason": reason,
                "at": datetime.now(timezone.utc).isoformat()}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
            f.flush()
            os.fsync(f.fileno())


def load_config(path) -> dict:
    """A service's token settings: {"host", "broker_keys", "deny_list", "registry_dsn"}. `registry_dsn` reaches
    zaum_models as a role that may read the outside registry (zaum_token_service), so every call sees the grants as
    they are now, not as they were when the token was issued."""
    from pathlib import Path
    from identity.registry import LiveGrants
    doc = json.loads(Path(path).read_text())
    if not isinstance(doc, dict) or set(doc) != {"host", "broker_keys", "deny_list", "registry_dsn"}:
        raise ValueError(f"{path} needs exactly host, broker_keys, deny_list and registry_dsn")
    return {"host": doc["host"], "brokers": Brokers.load(doc["broker_keys"]), "deny": DenyFile(doc["deny_list"]),
            "replays": Replays(), "live_grants": LiveGrants(doc["registry_dsn"])}


async def authorize(config: dict, *, service: str, method: str, url: str, path: str, authorization: str,
                    proof_jws: str, now: int, being: Optional[str] = None) -> dict:
    """Every factor for one HTTP call with `Authorization: DPoP <token>`; the claims, or Refused. An identity signal
    puts the token on the deny list before refusing, once its own signature has verified (a forged token cannot get
    another token denied). `being`, when given, is the only being this service serves. The grant must still be live
    in the registry: a grant revoked, or an outside deregistered, since the token was issued stops it on the next
    call; using a token after its outside was deregistered is an identity signal."""
    token = authorization[len("DPoP "):] if authorization.startswith("DPoP ") else ""
    try:
        op = operation(service, method, path)
        claims = check(token, proof_jws, method=method, url=url, service=service, operation=op,
                       service_host=config["host"], brokers=config["brokers"], now=now, seen=config["replays"].seen,
                       denied=config["deny"].denied)
        if being is not None and claims.get("being") != being:
            raise Refused(f"the token is for {claims.get('being')}, not {being}", revoke=True, cause="no_grant")
        live = await config["live_grants"](claims["outside_id"])
        if live is None:
            raise Refused(f"outside {claims['outside_id']} is no longer registered", revoke=True, cause="revoked_token")
        if not _granted(claims, service, op, now, live):
            raise Refused(f"the grant for {service}/{op} was revoked in the registry", cause="no_grant")
        return claims
    except Refused as e:
        if e.revoke:
            try:
                jti = _parts(token)[1].get("jti")
            except Refused:
                jti = None
            if isinstance(jti, str):
                config["deny"].revoke(jti=jti, reason=e.reason)
        raise
