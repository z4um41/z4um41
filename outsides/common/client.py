"""Async HTTP client for severable ZAUM outsides (no imports from api.* or inside.*)."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx

from .jwt_auth import mint_local_jwt


@dataclass
class ZaumAPIError(Exception):
    status: int
    code: str
    detail: str
    body: dict[str, Any] | None = None

    def __str__(self) -> str:
        return f"ZaumAPIError({self.status}, {self.code}): {self.detail}"


TokenSupplier = Callable[[], str | Awaitable[str]]


class ZaumOutsideClient:
    """Typed async client for all outside interactions with Zaum API."""

    def __init__(
        self,
        base_url: str,
        *,
        private_key_pem: str | None = None,
        issuer: str | None = None,
        subject: str | None = None,
        audience: str = "zaum-api",
        ttl_s: int = 120,
        token_supplier: TokenSupplier | None = None,
        http: httpx.AsyncClient | None = None,
        timeout_s: float = 35.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.private_key_pem = private_key_pem
        self.issuer = issuer
        self.subject = subject
        self.audience = audience
        self.ttl_s = ttl_s
        self.token_supplier = token_supplier
        self._owns_http = http is None
        self._http = http or httpx.AsyncClient(base_url=self.base_url, trust_env=False, timeout=timeout_s)
        self._cached_token: str | None = None
        self._cached_exp: float = 0.0

    async def __aenter__(self) -> ZaumOutsideClient:
        return self

    async def __aexit__(self, *args) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def _auth_header(self) -> str:
        if self.token_supplier is not None:
            raw = self.token_supplier()
            if hasattr(raw, "__await__"):
                raw = await raw
            tok = str(raw)
            return tok if tok.startswith(("Bearer ", "SPIFFE ")) else f"SPIFFE {tok}"
        if self.private_key_pem and self.issuer and self.subject:
            now = time.time()
            if not self._cached_token or now >= self._cached_exp - 15:
                self._cached_token = mint_local_jwt(
                    self.private_key_pem,
                    issuer=self.issuer,
                    subject=self.subject,
                    audience=self.audience,
                    ttl_s=self.ttl_s,
                    now=int(now),
                )
                self._cached_exp = now + self.ttl_s
            return f"SPIFFE {self._cached_token}"
        raise ValueError("ZaumOutsideClient requires either token_supplier or local JWT keypair + issuer + subject")

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        headers = {"Authorization": await self._auth_header()}
        if extra_headers:
            headers.update(extra_headers)
        res = await self._http.request(method, url, params=params, json=json_body, headers=headers)
        if res.status_code >= 400:
            code = f"http-{res.status_code}"
            detail = res.text
            parsed = None
            try:
                parsed = res.json()
                if isinstance(parsed, dict):
                    code = str(parsed.get("type") or parsed.get("code") or code).removeprefix("urn:zaum:problem:")
                    detail = str(parsed.get("detail") or parsed.get("error") or detail)
            except Exception:
                pass
            raise ZaumAPIError(status=res.status_code, code=code, detail=detail, body=parsed if isinstance(parsed, dict) else None)
        return res.json()

    async def get_identity(self) -> dict[str, Any]:
        return await self.request("GET", "/v1/identity")

    async def post_dialogue(self, body: str, *, transaction_id: str | None = None) -> dict[str, Any]:
        txn = transaction_id or f"out-{uuid.uuid4().hex}"
        return await self.request("POST", "/v1/dialogue", json_body={"transaction_id": txn, "body": body})

    async def poll_dialogue(self, *, wait_s: float = 0.0, after: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"wait_s": wait_s}
        if after is not None:
            params["after"] = after
        return await self.request("GET", "/v1/dialogue/events", params=params)

    async def put_credential(
        self,
        name: str,
        *,
        provider: str,
        kind: str,
        value: dict[str, Any],
        operation: str | None = None,
        expected_version: int | None = None,
        authorization: list[str] | None = None,
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "operation": operation or f"cred-{uuid.uuid4().hex}",
            "expected_version": expected_version,
            "provider": provider,
            "kind": kind,
            "value": value,
            "authorization": authorization or [],
        }
        if expires_at is not None:
            payload["expires_at"] = expires_at
        return await self.request("PUT", f"/v1/credentials/{name}", json_body=payload)

    async def list_credentials(self) -> list[dict[str, Any]]:
        return await self.request("GET", "/v1/credentials")

    async def release_credential(self, name: str, *, operation: str | None = None) -> dict[str, Any]:
        return await self.request(
            "POST",
            f"/v1/credentials/{name}/releases",
            json_body={"operation": operation or f"rel-{uuid.uuid4().hex}"},
        )

    async def request_action(
        self,
        *,
        request_event_id: str,
        action: str,
        arguments: dict[str, Any],
        credential: dict[str, Any] | None = None,
        operation: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "operation": operation or f"act-{uuid.uuid4().hex}",
            "request_event_id": request_event_id,
            "action": action,
            "arguments": arguments,
        }
        if credential is not None:
            payload["credential"] = credential
        return await self.request("POST", "/v1/outside/action-requests", json_body=payload)

    async def report_action(
        self,
        *,
        action: str,
        occurred_at: str,
        outcome: dict[str, Any] | str,
        request_id: str | None = None,
        credential: dict[str, Any] | None = None,
        authorization: list[str] | None = None,
        operation: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "operation": operation or f"rep-{uuid.uuid4().hex}",
            "action": action,
            "occurred_at": occurred_at,
            "outcome": outcome,
            "authorization": authorization or [],
        }
        if request_id is not None:
            payload["request_id"] = request_id
        if credential is not None:
            payload["credential"] = credential
        return await self.request("POST", "/v1/outside/actions", json_body=payload)

    async def call_model(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self.request("POST", "/v1/model-calls", json_body=payload)

    async def record_witness_receipt(
        self,
        *,
        record_id: str | None = None,
        kind: str = "auth_validation",
        outcome: str = "ok",
        provider: str = "",
        detail: str = "",
        occurred_at: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "record_id": record_id or f"auth-{uuid.uuid4().hex}",
            "kind": kind,
            "outcome": outcome,
            "provider": provider,
            "detail": detail,
        }
        if occurred_at is not None:
            payload["occurred_at"] = occurred_at
        return await self.request("POST", "/v1/witness/receipts", json_body=payload)

    async def pinch_self(
        self,
        *,
        kind: str | None = None,
        record_id: str | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if kind is not None:
            params["kind"] = kind
        if record_id is not None:
            params["record_id"] = record_id
        return await self.request("GET", "/v1/witness/pinch", params=params)
