"""Scoped credential broker for external password vaults (no secrets in LLM context).

Design invariants:
- Models, prompts, transcripts, and logs only ever see opaque `VaultItemRef` metadata.
- Raw secrets are returned solely as `SecretValue` instances whose `__str__` and
  `__repr__` are permanently redacted; callers invoke `.reveal()` strictly inside
  deterministic execution handlers.
- Every secret resolution fails closed unless `owner_approved=True`, the requested
  `action` is explicitly allowed by the `VaultGrant`, and the target `item_ref`
  matches the grant.
- Errors never echo vault API tokens or raw secret values.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Protocol, runtime_checkable
from urllib.parse import quote

import httpx

REDACTED = "<REDACTED>"


class VaultError(RuntimeError):
    """Base error for vault broker operations (messages never contain secrets)."""


class VaultAccessDenied(VaultError):
    """Raised when a secret resolution fails authorization or scope checks."""


class SecretValue:
    """Opaque container for a resolved secret whose str/repr are always redacted."""

    __slots__ = ("_raw",)

    def __init__(self, raw: str) -> None:
        if not raw:
            raise ValueError("SecretValue requires a non-empty string")
        self._raw = raw

    def reveal(self) -> str:
        """Return the raw secret for immediate use inside a deterministic handler."""
        return self._raw

    def __repr__(self) -> str:
        return REDACTED

    def __str__(self) -> str:
        return REDACTED


@dataclass(frozen=True)
class VaultItemRef:
    """Opaque, secret-free metadata describing a vault item."""

    provider: str
    ref: str
    vault_id: str
    item_id: str
    label: str
    category: str = ""
    field: str = "password"


@dataclass(frozen=True)
class VaultGrant:
    """Explicit authorization binding a connector to one vault item and action scopes."""

    connector_id: str
    item_ref: str
    allowed_actions: tuple[str, ...]


def parse_op_ref(ref: str) -> tuple[str, str, str]:
    """Parse an `op://<vault>/<item>/<field>` reference into `(vault, item, field)`."""
    raw = (ref or "").strip()
    if not raw.startswith("op://"):
        raise VaultError("Invalid 1Password reference: must start with 'op://'")
    parts = [p for p in raw[len("op://") :].split("/") if p]
    if len(parts) < 3:
        raise VaultError(
            "Invalid 1Password reference: expected 'op://<vault>/<item>/<field>'"
        )
    vault = parts[0].strip()
    item = parts[1].strip()
    field = "/".join(parts[2:]).strip()
    if not vault or not item or not field:
        raise VaultError("Invalid 1Password reference: empty path segment")
    return vault, item, field


def redact_secrets(text: str, secrets: Iterable[str]) -> str:
    """Replace any non-empty secret substrings in `text` with `<REDACTED>`."""
    out = text
    for secret in secrets:
        if secret and secret in out:
            out = out.replace(secret, REDACTED)
    return out


def verify_grant(
    grant: VaultGrant,
    *,
    requested_ref: str,
    action: str,
    owner_approved: bool,
) -> None:
    """Fail-closed authorization gate for resolving a credential."""
    if not owner_approved:
        raise VaultAccessDenied("Vault access denied: owner approval required")
    req_ref = (requested_ref or "").strip()
    if not req_ref or req_ref != grant.item_ref.strip():
        raise VaultAccessDenied("Vault access denied: item reference not covered by grant")
    act = (action or "").strip()
    if not act or act not in grant.allowed_actions:
        raise VaultAccessDenied(
            f"Vault access denied: action '{act or 'unknown'}' not allowed by grant"
        )


@runtime_checkable
class VaultBroker(Protocol):
    """Uniform protocol implemented by external vault backends (1Password, Bitwarden, etc.)."""

    async def list_items(self, vault_id: str) -> list[VaultItemRef]:
        """List opaque metadata for items in a vault without returning secret values."""
        ...

    async def resolve_secret(
        self,
        grant: VaultGrant,
        *,
        requested_ref: str,
        action: str,
        owner_approved: bool,
    ) -> SecretValue:
        """Resolve a single scoped secret only after passing fail-closed checks."""
        ...


class OnePasswordConnectBroker:
    """1Password Connect REST API adapter implementing `VaultBroker`."""

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 15.0,
    ) -> None:
        cleaned_url = (base_url or "").strip().rstrip("/")
        cleaned_token = (token or "").strip()
        if not cleaned_url:
            raise ValueError("OnePasswordConnectBroker requires base_url")
        if not cleaned_token:
            raise ValueError("OnePasswordConnectBroker requires token")
        self._base_url = cleaned_url
        self._token = cleaned_token
        self._transport = transport
        self._timeout_s = timeout_s

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }

    async def _get_json(self, path: str) -> Any:
        url = f"{self._base_url}{path}"
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout_s
            ) as client:
                resp = await client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise VaultError(
                redact_secrets(
                    f"1Password Connect request failed ({type(exc).__name__})",
                    (self._token,),
                )
            ) from None
        if resp.status_code >= 400:
            raise VaultError(f"1Password Connect returned HTTP {resp.status_code}")
        try:
            return resp.json()
        except ValueError:
            raise VaultError("1Password Connect returned invalid JSON") from None

    async def list_items(self, vault_id: str) -> list[VaultItemRef]:
        vid = (vault_id or "").strip()
        if not vid:
            raise VaultError("vault_id is required")
        payload = await self._get_json(f"/v1/vaults/{quote(vid, safe='')}/items")
        if not isinstance(payload, list):
            raise VaultError("1Password Connect items response must be a list")
        refs: list[VaultItemRef] = []
        for entry in payload:
            if not isinstance(entry, dict):
                continue
            item_id = str(entry.get("id") or "").strip()
            title = str(entry.get("title") or item_id).strip()
            category = str(entry.get("category") or "").strip()
            if not item_id:
                continue
            refs.append(
                VaultItemRef(
                    provider="1password",
                    ref=f"op://{vid}/{item_id}/password",
                    vault_id=vid,
                    item_id=item_id,
                    label=title,
                    category=category,
                )
            )
        return refs

    async def resolve_secret(
        self,
        grant: VaultGrant,
        *,
        requested_ref: str,
        action: str,
        owner_approved: bool,
    ) -> SecretValue:
        verify_grant(
            grant,
            requested_ref=requested_ref,
            action=action,
            owner_approved=owner_approved,
        )
        vault_id, item_id, field_name = parse_op_ref(requested_ref)
        payload = await self._get_json(
            f"/v1/vaults/{quote(vault_id, safe='')}/items/{quote(item_id, safe='')}"
        )
        if not isinstance(payload, dict):
            raise VaultError("1Password Connect item response must be an object")
        fields = payload.get("fields")
        if not isinstance(fields, list):
            raise VaultError("1Password Connect item has no fields list")
        target_lower = field_name.lower()
        for entry in fields:
            if not isinstance(entry, dict):
                continue
            fid = str(entry.get("id") or "").strip().lower()
            flabel = str(entry.get("label") or "").strip().lower()
            if target_lower in (fid, flabel):
                value = str(entry.get("value") or "")
                if not value:
                    raise VaultError(f"1Password field '{field_name}' is empty")
                return SecretValue(value)
        raise VaultError(f"1Password field '{field_name}' not found on item")
