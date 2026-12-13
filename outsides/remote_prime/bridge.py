"""Remote-prime outside bridge (strictly severed from api.* and inside.*).

Allows a person's Personal Prime to reach another install's Prime (e.g. a
workplace install) strictly as a revocable outside:
- Credentials are released on demand from local custody and never persisted here.
- Outbound operations are gated via ZaumOutsideClient.request_action / report_action.
- Remote HTTP 401/403 fails closed with RemotePrimeRevokedError, leaving the
  local install unaffected.
- Sign-in and session receipts are content-free (origin, timestamp, SHA-256
  digests only; never raw bearer secrets or remote content) and ready to commit
  into 3d.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from outsides.common import ZaumAPIError, ZaumOutsideClient


class RemotePrimeError(Exception):
    """Base error raised when interacting with a remote install's Prime."""

    def __init__(self, message: str, *, remote_origin: str, status: int | None = None):
        super().__init__(message)
        self.remote_origin = remote_origin
        self.status = status


class RemotePrimeRevokedError(RemotePrimeError):
    """Raised when the remote install refuses credentials (HTTP 401 or 403)."""


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_origin(url: str) -> str:
    parts = urlsplit(url.strip())
    if (
        parts.scheme not in ("http", "https")
        or not parts.netloc
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError("remote_url must be an explicit http(s) URL without embedded credentials")
    return f"{parts.scheme}://{parts.netloc}"


def _extract_token(value: dict[str, Any]) -> tuple[str, str, str | None]:
    """Return (Authorization header value, raw token, optional remote key digest)."""
    raw_token: str | None = None
    default_scheme = "Bearer"
    for key in ("bearer_token", "token", "access_token", "svid"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.strip():
            raw_token = candidate.strip()
            if key == "svid":
                default_scheme = "SPIFFE"
            break
    if not raw_token:
        raise ValueError("Released custody credential does not contain a usable remote token")

    scheme = value.get("auth_scheme")
    if isinstance(scheme, str) and scheme.strip():
        header = f"{scheme.strip()} {raw_token}"
    elif raw_token.startswith(("Bearer ", "SPIFFE ")):
        header = raw_token
        raw_token = raw_token.split(" ", 1)[1].strip()
    else:
        header = f"{default_scheme} {raw_token}"

    key_digest: str | None = None
    for key in ("remote_key_digest", "verifying_key_sha256"):
        if isinstance(value.get(key), str) and value[key].strip():
            key_digest = value[key].strip()
            break
    if key_digest is None:
        for key in ("remote_public_key", "verifying_key"):
            if isinstance(value.get(key), str) and value[key].strip():
                key_digest = _sha256_hex(value[key].strip())
                break

    return header, raw_token, key_digest


@dataclass(frozen=True)
class SignInReceipt:
    """Content-free sign-in / session receipt ready to commit into 3d."""

    remote_origin: str
    signed_in_at: str
    credential_name: str
    credential_version: int | None
    token_sha256: str
    remote_key_digest: str | None = None
    remote_subject: str | None = None
    remote_being: str | None = None
    signed_statement_sha256: str | None = None

    def to_3d_payload(self) -> dict[str, Any]:
        """Return a structured, secret-free dict suitable for 3d / witness commit."""
        digest = _sha256_hex(f"{self.remote_origin}:{self.signed_in_at}:{self.token_sha256}")[:16]
        return {
            "kind": "remote_prime_sign_in",
            "id": f"rprime-{digest}",
            "remote_origin": self.remote_origin,
            "signed_in_at": self.signed_in_at,
            "credential": {
                "name": self.credential_name,
                "version": self.credential_version,
            },
            "token_sha256": self.token_sha256,
            "remote_key_digest": self.remote_key_digest,
            "remote_subject": self.remote_subject,
            "remote_being": self.remote_being,
            "signed_statement_sha256": self.signed_statement_sha256,
        }


class RemotePrimeBridge:
    """Operate another install's Prime strictly as a revocable, action-gated outside."""

    def __init__(
        self,
        client: ZaumOutsideClient,
        *,
        remote_url: str,
        credential_name: str,
        remote_transport: httpx.AsyncBaseTransport | None = None,
        remote_http: httpx.AsyncClient | None = None,
        timeout_s: float = 30.0,
        wait_s: float = 20.0,
    ):
        self.client = client
        self.remote_origin = _normalize_origin(remote_url)
        self.credential_name = credential_name
        self.wait_s = wait_s
        self._owns_remote_http = remote_http is None
        self._remote_http = remote_http or httpx.AsyncClient(
            base_url=self.remote_origin,
            transport=remote_transport,
            trust_env=False,
            timeout=timeout_s,
        )
        self.credential_version: int | None = None
        self.revoked: bool = False
        self.last_sign_in_receipt: SignInReceipt | None = None
        self.inside_id: str | None = None
        self.after: str | None = None

    async def __aenter__(self) -> RemotePrimeBridge:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_remote_http:
            await self._remote_http.aclose()

    async def initialize(self) -> dict[str, Any]:
        identity = await self.client.get_identity()
        cfg = await self.client.request("GET", "/v1/dialogue")
        self.inside_id = cfg["inside_id"]
        return identity

    async def _release_credential(self, *, operation: str | None = None) -> tuple[str, str, int | None, str | None]:
        released = await self.client.release_credential(
            self.credential_name,
            operation=operation or f"rprime-rel-{uuid.uuid4().hex}",
        )
        version = released.get("version")
        if isinstance(version, int):
            self.credential_version = version
        val = released.get("value")
        if not isinstance(val, dict):
            raise ValueError("Custody release did not return a credential object")
        auth_header, raw_token, key_digest = _extract_token(val)
        return auth_header, raw_token, self.credential_version, key_digest

    def _build_receipt(
        self,
        *,
        raw_token: str,
        version: int | None,
        key_digest: str | None,
        remote_body: dict[str, Any] | None = None,
    ) -> SignInReceipt:
        body = remote_body if isinstance(remote_body, dict) else {}
        resolved_key_digest = key_digest
        if resolved_key_digest is None:
            for field in ("key_digest", "verifying_key_sha256", "key_id"):
                if isinstance(body.get(field), str) and body[field].strip():
                    resolved_key_digest = body[field].strip()
                    break
            if resolved_key_digest is None and isinstance(body.get("public_key"), str) and body["public_key"].strip():
                resolved_key_digest = _sha256_hex(body["public_key"].strip())

        signed_statement_sha256: str | None = None
        for field in ("signed_token", "signed_receipt", "signature"):
            if isinstance(body.get(field), str) and body[field].strip():
                signed_statement_sha256 = _sha256_hex(body[field].strip())
                break

        return SignInReceipt(
            remote_origin=self.remote_origin,
            signed_in_at=datetime.now(timezone.utc).isoformat(),
            credential_name=self.credential_name,
            credential_version=version,
            token_sha256=_sha256_hex(raw_token),
            remote_key_digest=resolved_key_digest,
            remote_subject=body.get("subject") if isinstance(body.get("subject"), str) else None,
            remote_being=body.get("being") if isinstance(body.get("being"), str) else None,
            signed_statement_sha256=signed_statement_sha256,
        )

    async def _remote_request(
        self,
        method: str,
        path: str,
        *,
        auth_header: str,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.remote_origin}{path}"
        res = await self._remote_http.request(
            method,
            url,
            json=json_body,
            headers={"Authorization": auth_header},
        )
        if res.status_code in (401, 403):
            self.revoked = True
            raise RemotePrimeRevokedError(
                f"Remote install {self.remote_origin} refused credentials (HTTP {res.status_code})",
                remote_origin=self.remote_origin,
                status=res.status_code,
            )
        if res.status_code >= 400:
            raise RemotePrimeError(
                f"Remote install {self.remote_origin} returned HTTP {res.status_code}",
                remote_origin=self.remote_origin,
                status=res.status_code,
            )
        self.revoked = False
        try:
            data = res.json()
        except Exception:
            data = {}
        return data if isinstance(data, dict) else {"result": data}

    async def sign_in(self, *, operation: str | None = None) -> SignInReceipt:
        """Verify remote session using custody-released credentials and return a 3d receipt."""
        auth_header, raw_token, version, key_digest = await self._release_credential(operation=operation)
        remote_identity = await self._remote_request("GET", "/v1/identity", auth_header=auth_header)
        receipt = self._build_receipt(
            raw_token=raw_token,
            version=version,
            key_digest=key_digest,
            remote_body=remote_identity,
        )
        self.last_sign_in_receipt = receipt
        return receipt

    async def send_prompt(
        self,
        *,
        request_event_id: str,
        prompt: str,
        operation: str | None = None,
        transaction_id: str | None = None,
    ) -> dict[str, Any]:
        """Gate an outbound prompt to the remote Prime, execute it, and report a content-free receipt."""
        action_name = "remote_prime.ask"
        cred_ref = (
            {"name": self.credential_name, "version": self.credential_version}
            if self.credential_version is not None
            else None
        )
        gate = await self.client.request_action(
            request_event_id=request_event_id,
            action=action_name,
            arguments={
                "remote_origin": self.remote_origin,
                "prompt_sha256": _sha256_hex(prompt),
                "prompt_bytes": len(prompt.encode("utf-8")),
            },
            credential=cred_ref,
            operation=operation,
        )
        if gate["decision"] != "allow":
            return {
                "status": gate["decision"],
                "request_id": gate["request_id"],
                "action": action_name,
            }

        auth_header, raw_token, version, key_digest = await self._release_credential()
        cred_ref = {"name": self.credential_name, "version": version} if version is not None else None
        txn = transaction_id or f"rprime-{gate['request_id']}"

        try:
            remote_resp = await self._remote_request(
                "POST",
                "/v1/dialogue",
                auth_header=auth_header,
                json_body={"transaction_id": txn, "body": prompt},
            )
        except RemotePrimeRevokedError as exc:
            try:
                await self.client.report_action(
                    request_id=gate["request_id"],
                    action=action_name,
                    occurred_at=datetime.now(timezone.utc).isoformat(),
                    credential=cred_ref,
                    authorization=[request_event_id],
                    outcome={
                        "status": "revoked",
                        "http_status": exc.status,
                        "remote_origin": self.remote_origin,
                        "token_sha256": _sha256_hex(raw_token),
                    },
                )
            except ZaumAPIError:
                pass
            raise

        receipt = self._build_receipt(
            raw_token=raw_token,
            version=version,
            key_digest=key_digest,
            remote_body=remote_resp,
        )
        self.last_sign_in_receipt = receipt
        receipt_payload = receipt.to_3d_payload()

        report = await self.client.report_action(
            request_id=gate["request_id"],
            action=action_name,
            occurred_at=receipt.signed_in_at,
            credential=cred_ref,
            authorization=[request_event_id],
            outcome={
                "status": "sent",
                "remote_origin": self.remote_origin,
                "remote_event_id": remote_resp.get("event_id"),
                "sign_in_receipt": receipt_payload,
            },
        )
        return {
            "status": "executed",
            "request_id": gate["request_id"],
            "remote_event_id": remote_resp.get("event_id"),
            "sign_in_receipt": receipt_payload,
            "report_receipt": report,
        }

    async def step(self) -> list[dict[str, Any]]:
        """Process one local dialogue poll cycle for remote-prime directives."""
        if self.inside_id is None:
            await self.initialize()
        page = await self.client.poll_dialogue(wait_s=self.wait_s, after=self.after)
        results: list[dict[str, Any]] = []
        for ev in page.get("events", []):
            if ev.get("sender") != self.inside_id:
                continue
            body_text = (ev.get("content") or {}).get("body") or ""
            try:
                directive = json.loads(body_text)
            except ValueError:
                continue
            if not isinstance(directive, dict) or "kind" not in directive:
                continue
            kind = directive.get("kind")
            try:
                if kind == "sign_in":
                    receipt = await self.sign_in()
                    res: dict[str, Any] = {"status": "signed_in", "sign_in_receipt": receipt.to_3d_payload()}
                elif kind == "ask" and isinstance(directive.get("prompt"), str):
                    res = await self.send_prompt(
                        request_event_id=ev["event_id"],
                        prompt=directive["prompt"],
                    )
                else:
                    continue
            except RemotePrimeRevokedError as exc:
                res = {
                    "status": "revoked",
                    "remote_origin": exc.remote_origin,
                    "http_status": exc.status,
                }
            await self.client.post_dialogue(
                json.dumps({"directive": kind, **res}, sort_keys=True),
                transaction_id=f"rprime-res-{ev['event_id']}",
            )
            results.append(res)
        if page.get("next_event_id") is not None:
            self.after = page["next_event_id"]
        return results
