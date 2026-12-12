"""Signed requests between a being's sides and its API (docs/BEINGS.md, "The internal dialogue").

A request carries the caller's public key, a timestamp, a one-time nonce, and an Ed25519 signature over
the method, the path with its query, the timestamp, the nonce, and the SHA-256 of the body.

A side is known to the API in one of two ways:
- by a registered Ed25519 key, used directly (the inside host, its key in Secret Manager); or
- by a registered device key that certifies a short-lived session key. The device key (ECDSA P-256, kept
  where it cannot be exported, such as a TPM) signs a certificate naming the being, the side, the session key
  and its validity, at most MAX_CERT_S. The session key lives only in memory and signs the requests.
Anything else is refused.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import (Encoding, PublicFormat, load_der_public_key,
                                                          load_pem_private_key)

KEY, TIME, NONCE, SIGNATURE = "x-zaum-key", "x-zaum-time", "x-zaum-nonce", "x-zaum-signature"
DEVICE, CERT, CERT_SIGNATURE = "x-zaum-device", "x-zaum-cert", "x-zaum-cert-signature"
MAX_SKEW_S = 60
MAX_CERT_S = 24 * 3600


class Refused(Exception):
    """The request is not signed by a known key, or its signature, time or nonce is wrong. `cause` is one of
    apis.refusals.CAUSES, counted for every refusal (private-api-edge 2.1)."""

    def __init__(self, message: str, *, cause: str) -> None:
        super().__init__(message)
        self.cause = cause


def canonical(method: str, target: str, timestamp: str, nonce: str, body: bytes) -> bytes:
    return "\n".join([method.upper(), target, timestamp, nonce, hashlib.sha256(body).hexdigest()]).encode()


def public_b64(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def load_private_key(pem: bytes) -> Ed25519PrivateKey:
    key = load_pem_private_key(pem, None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("not an Ed25519 private key")
    return key


def sign(key: Ed25519PrivateKey, method: str, target: str, body: bytes, now: float | None = None) -> dict[str, str]:
    timestamp = str(int(time.time() if now is None else now))
    nonce = secrets.token_urlsafe(18)
    signature = key.sign(canonical(method, target, timestamp, nonce, body))
    return {KEY: public_b64(key), TIME: timestamp, NONCE: nonce, SIGNATURE: base64.b64encode(signature).decode()}


def certificate_bytes(being: str, side: str, session_key_b64: str, not_before: int, not_after: int) -> bytes:
    return json.dumps({"being": being, "side": side, "session_key": session_key_b64, "not_before": not_before,
                       "not_after": not_after}, sort_keys=True, separators=(",", ":")).encode()


def p1363_to_der(signature: bytes) -> bytes:
    """Windows CNG and most TPM APIs return ECDSA signatures as r||s; cryptography verifies DER."""
    if len(signature) != 64:
        raise ValueError("expected a 64-byte P-256 signature")
    return utils.encode_dss_signature(int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big"))


class SessionCredential:
    """A side's in-memory session key, certified by its device key and renewed before it expires.

    `device_sign(message) -> r||s` signs with the device key wherever it lives (e.g., in the TPM)."""

    def __init__(self, being: str, side: str, device_spki_b64: str, device_sign: Callable[[bytes], bytes],
                 lifetime_s: int = 12 * 3600, renew_before_s: int = 3600) -> None:
        if not 0 < lifetime_s <= MAX_CERT_S:
            raise ValueError(f"lifetime must be between 1 and {MAX_CERT_S} s")
        self.being, self.side, self.device = being, side, device_spki_b64
        self.device_sign, self.lifetime_s, self.renew_before_s = device_sign, lifetime_s, renew_before_s
        self._key: Ed25519PrivateKey | None = None
        self._headers: dict[str, str] = {}
        self._not_after = 0

    def _renew(self, now: float) -> None:
        key = Ed25519PrivateKey.generate()
        not_before = int(now) - MAX_SKEW_S
        not_after = int(now) + self.lifetime_s
        cert = certificate_bytes(self.being, self.side, public_b64(key), not_before, not_after)
        self._key, self._not_after = key, not_after
        self._headers = {DEVICE: self.device, CERT: base64.b64encode(cert).decode(),
                         CERT_SIGNATURE: base64.b64encode(self.device_sign(cert)).decode()}

    def sign(self, method: str, target: str, body: bytes, now: float | None = None) -> dict[str, str]:
        now = time.time() if now is None else now
        if self._key is None or now > self._not_after - self.renew_before_s:
            self._renew(now)
        return {**sign(self._key, method, target, body, now), **self._headers}


@dataclass
class Verifier:
    """Knows each side by its public key or by a registered device that certifies its session keys, and
    remembers nonces for twice the allowed clock skew."""
    sides: dict[str, str]  # Ed25519 public key (base64) -> side
    being: str = ""
    devices: dict[str, str] = field(default_factory=dict)  # device P-256 SubjectPublicKeyInfo (base64) -> side
    _seen: dict[str, float] = field(default_factory=dict)

    def _certified_side(self, headers, key: str, now: float) -> str:
        try:
            device, cert_b64, cert_sig = (headers[h] for h in (DEVICE, CERT, CERT_SIGNATURE))
        except KeyError as missing:
            raise Refused(f"missing header {missing}", cause="malformed") from None
        side = self.devices.get(device)
        if side is None:
            raise Refused("unknown or removed device", cause="unknown_key")
        try:
            cert_bytes = base64.b64decode(cert_b64)
            cert = json.loads(cert_bytes)
            public = load_der_public_key(base64.b64decode(device))
            if not isinstance(public, ec.EllipticCurvePublicKey) or not isinstance(public.curve, ec.SECP256R1):
                raise Refused("device key is not P-256", cause="malformed")
            public.verify(p1363_to_der(base64.b64decode(cert_sig)), cert_bytes, ec.ECDSA(hashes.SHA256()))
        except Refused:
            raise
        except (InvalidSignature, ValueError):
            raise Refused("bad certificate signature", cause="bad_signature") from None
        if cert_bytes != certificate_bytes(cert.get("being", ""), cert.get("side", ""), cert.get("session_key", ""),
                                           cert.get("not_before", 0), cert.get("not_after", 0)):
            raise Refused("certificate is not in canonical form", cause="malformed")
        if cert["being"] != self.being or cert["side"] != side:
            raise Refused(f"certificate is for {cert['being']}'s {cert['side']}, not this device's {side}",
                          cause="bad_signature")
        if cert["session_key"] != key:
            raise Refused("request is not signed by the certified session key", cause="bad_signature")
        if cert["not_after"] - cert["not_before"] > MAX_CERT_S:
            raise Refused(f"certificate is valid for more than {MAX_CERT_S} s", cause="malformed")
        if not cert["not_before"] <= now <= cert["not_after"]:
            raise Refused("certificate is not valid now", cause="stale_timestamp")
        return side

    def verify(self, headers, method: str, target: str, body: bytes, now: float | None = None) -> str:
        now = time.time() if now is None else now
        try:
            key, timestamp, nonce, signature = (headers[h] for h in (KEY, TIME, NONCE, SIGNATURE))
        except KeyError as missing:
            raise Refused(f"missing header {missing}", cause="malformed") from None
        side = self.sides.get(key)
        if side is None:
            if CERT not in headers:
                raise Refused("unknown key", cause="unknown_key")
            side = self._certified_side(headers, key, now)
        try:
            skew = abs(now - int(timestamp))
        except ValueError:
            raise Refused("timestamp is not an integer", cause="malformed") from None
        if skew > MAX_SKEW_S:
            raise Refused(f"timestamp is {skew:.0f} s from the server's clock; the limit is {MAX_SKEW_S} s",
                          cause="stale_timestamp")
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(
                base64.b64decode(signature), canonical(method, target, timestamp, nonce, body))
        except (InvalidSignature, ValueError):
            raise Refused("bad signature", cause="bad_signature") from None
        for old in [n for n, expiry in self._seen.items() if expiry < now]:
            del self._seen[old]
        if nonce in self._seen:
            raise Refused("nonce already used", cause="replayed_nonce")
        self._seen[nonce] = now + 2 * MAX_SKEW_S
        return side
