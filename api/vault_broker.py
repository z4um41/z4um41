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
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Protocol, runtime_checkable
from urllib.parse import quote
import uuid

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


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class PersistedVaultGrant:
    """Persisted per-connector grant record (opaque metadata only — never secrets)."""

    grant_id: str
    connector_id: str
    item_ref: str
    allowed_actions: tuple[str, ...]
    step_up_actions: tuple[str, ...]
    granted_by: str
    status: str  # "active" | "revoked"
    created_at: str
    revoked_at: str | None = None

    def to_grant(self) -> VaultGrant:
        return VaultGrant(
            connector_id=self.connector_id,
            item_ref=self.item_ref,
            allowed_actions=self.allowed_actions,
        )


@dataclass(frozen=True)
class VaultAuditEntry:
    """Secret-free audit trail row recording every vault resolution attempt."""

    audit_id: int
    grant_id: str
    connector_id: str
    item_ref: str
    action: str
    outcome: str  # "allowed" | "denied" | "error"
    reason: str
    ts: str


class VaultGrantStore:
    """SQLite-backed store for per-item vault grants, step-up checks, and audit logs.

    Never stores raw secrets, passwords, or vault API tokens.
    """

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS vault_grants (
                    grant_id TEXT PRIMARY KEY,
                    connector_id TEXT NOT NULL,
                    item_ref TEXT NOT NULL,
                    allowed_actions_json TEXT NOT NULL,
                    step_up_actions_json TEXT NOT NULL,
                    granted_by TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    revoked_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_vault_grants_connector
                    ON vault_grants (connector_id, status);
                CREATE TABLE IF NOT EXISTS vault_audit_log (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    grant_id TEXT NOT NULL,
                    connector_id TEXT NOT NULL,
                    item_ref TEXT NOT NULL,
                    action TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    ts TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_vault_audit_grant
                    ON vault_audit_log (grant_id, audit_id);
                """
            )

    @staticmethod
    def _row_to_grant(row: sqlite3.Row) -> PersistedVaultGrant:
        return PersistedVaultGrant(
            grant_id=str(row["grant_id"]),
            connector_id=str(row["connector_id"]),
            item_ref=str(row["item_ref"]),
            allowed_actions=tuple(json.loads(row["allowed_actions_json"])),
            step_up_actions=tuple(json.loads(row["step_up_actions_json"])),
            granted_by=str(row["granted_by"]),
            status=str(row["status"]),
            created_at=str(row["created_at"]),
            revoked_at=str(row["revoked_at"]) if row["revoked_at"] is not None else None,
        )

    def grant_access(
        self,
        *,
        connector_id: str,
        item_ref: str,
        allowed_actions: Iterable[str],
        granted_by: str,
        step_up_actions: Iterable[str] = (),
    ) -> PersistedVaultGrant:
        cid = (connector_id or "").strip()
        ref = (item_ref or "").strip()
        actor = (granted_by or "").strip()
        allowed = tuple(dict.fromkeys(a.strip() for a in allowed_actions if a and a.strip()))
        step_up = tuple(dict.fromkeys(a.strip() for a in step_up_actions if a and a.strip()))
        if not cid or not ref or not actor:
            raise VaultError("connector_id, item_ref, and granted_by are required")
        if not allowed:
            raise VaultError("allowed_actions must be non-empty")
        parse_op_ref(ref)
        grant_id = f"vg_{uuid.uuid4().hex[:16]}"
        created_at = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO vault_grants (
                    grant_id, connector_id, item_ref, allowed_actions_json,
                    step_up_actions_json, granted_by, status, created_at, revoked_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, NULL)
                """,
                (
                    grant_id,
                    cid,
                    ref,
                    json.dumps(list(allowed)),
                    json.dumps(list(step_up)),
                    actor,
                    created_at,
                ),
            )
        return PersistedVaultGrant(
            grant_id=grant_id,
            connector_id=cid,
            item_ref=ref,
            allowed_actions=allowed,
            step_up_actions=step_up,
            granted_by=actor,
            status="active",
            created_at=created_at,
        )

    def get_grant(self, grant_id: str) -> PersistedVaultGrant | None:
        gid = (grant_id or "").strip()
        if not gid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM vault_grants WHERE grant_id = ?", (gid,)
            ).fetchone()
        return self._row_to_grant(row) if row is not None else None

    def list_grants(
        self,
        *,
        connector_id: str | None = None,
        active_only: bool = True,
    ) -> list[PersistedVaultGrant]:
        clauses: list[str] = []
        params: list[Any] = []
        if connector_id is not None:
            clauses.append("connector_id = ?")
            params.append(connector_id.strip())
        if active_only:
            clauses.append("status = 'active'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM vault_grants {where} ORDER BY created_at ASC", params
            ).fetchall()
        return [self._row_to_grant(r) for r in rows]

    def revoke_grant(self, grant_id: str) -> bool:
        gid = (grant_id or "").strip()
        if not gid:
            return False
        revoked_at = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE vault_grants SET status = 'revoked', revoked_at = ? WHERE grant_id = ? AND status = 'active'",
                (revoked_at, gid),
            )
        return cur.rowcount > 0

    def _record_audit(
        self,
        *,
        grant_id: str,
        connector_id: str,
        item_ref: str,
        action: str,
        outcome: str,
        reason: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO vault_audit_log (
                    grant_id, connector_id, item_ref, action, outcome, reason, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (grant_id, connector_id, item_ref, action, outcome, reason, _utc_now_iso()),
            )

    def list_audit(self, *, grant_id: str | None = None, limit: int = 100) -> list[VaultAuditEntry]:
        params: list[Any] = []
        where = ""
        if grant_id is not None:
            where = "WHERE grant_id = ?"
            params.append(grant_id.strip())
        params.append(max(1, min(int(limit), 500)))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM vault_audit_log {where} ORDER BY audit_id DESC LIMIT ?",
                params,
            ).fetchall()
        return [
            VaultAuditEntry(
                audit_id=int(r["audit_id"]),
                grant_id=str(r["grant_id"]),
                connector_id=str(r["connector_id"]),
                item_ref=str(r["item_ref"]),
                action=str(r["action"]),
                outcome=str(r["outcome"]),
                reason=str(r["reason"]),
                ts=str(r["ts"]),
            )
            for r in rows
        ]

    async def resolve_with_grant(
        self,
        broker: VaultBroker,
        grant_id: str,
        *,
        requested_ref: str,
        action: str,
        owner_approved: bool,
        step_up_confirmed: bool = False,
    ) -> SecretValue:
        """Resolve a secret through a persisted grant with step-up gating and audit logging."""
        gid = (grant_id or "").strip()
        req_ref = (requested_ref or "").strip()
        act = (action or "").strip()
        record = self.get_grant(gid)
        if record is None:
            self._record_audit(
                grant_id=gid,
                connector_id="",
                item_ref=req_ref,
                action=act,
                outcome="denied",
                reason="grant_not_found",
            )
            raise VaultAccessDenied("Vault access denied: grant not found")
        if record.status != "active":
            self._record_audit(
                grant_id=record.grant_id,
                connector_id=record.connector_id,
                item_ref=req_ref,
                action=act,
                outcome="denied",
                reason="grant_revoked",
            )
            raise VaultAccessDenied("Vault access denied: grant revoked")
        if act in record.step_up_actions and not step_up_confirmed:
            self._record_audit(
                grant_id=record.grant_id,
                connector_id=record.connector_id,
                item_ref=req_ref,
                action=act,
                outcome="denied",
                reason="step_up_required",
            )
            raise VaultAccessDenied(
                f"Vault access denied: step-up approval required for action '{act}'"
            )
        try:
            secret = await broker.resolve_secret(
                record.to_grant(),
                requested_ref=req_ref,
                action=act,
                owner_approved=owner_approved,
            )
        except VaultAccessDenied as exc:
            self._record_audit(
                grant_id=record.grant_id,
                connector_id=record.connector_id,
                item_ref=req_ref,
                action=act,
                outcome="denied",
                reason=str(exc),
            )
            raise
        except VaultError as exc:
            self._record_audit(
                grant_id=record.grant_id,
                connector_id=record.connector_id,
                item_ref=req_ref,
                action=act,
                outcome="error",
                reason=type(exc).__name__,
            )
            raise
        self._record_audit(
            grant_id=record.grant_id,
            connector_id=record.connector_id,
            item_ref=req_ref,
            action=act,
            outcome="allowed",
            reason="ok",
        )
        return secret
