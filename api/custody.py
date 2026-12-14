"""Outside credential custody, exact-action permission gates, sleep boundaries, and durable receipts."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import asyncpg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field

from .problems import Failure, event

SECRET_FORBIDDEN_KEYS = frozenset({
    "access_token", "refresh_token", "client_secret", "password", "secret", "private_key", "api_key", "value",
})


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class CredentialPut(Input):
    operation: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,200}$")
    expected_version: int | None = Field(default=None, gt=0, strict=True)
    provider: str = Field(min_length=1, max_length=128)
    kind: str = Field(min_length=1, max_length=128)
    value: dict[str, Any] = Field(min_length=1)
    authorization: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None


class CredentialReleaseRequest(Input):
    operation: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,200}$")


class CredentialRef(Input):
    name: str = Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")
    version: int = Field(gt=0, strict=True)


class ActionGateRequest(Input):
    operation: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,200}$")
    request_event_id: str = Field(pattern=r"^\$.+$")
    action: str = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(default_factory=dict)
    credential: CredentialRef | None = None


class ActionDecisionRequest(Input):
    operation: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,200}$")
    decision: Literal["allow", "deny"]
    grant_standing: bool = False
    argument_constraints: dict[str, Any] | None = None
    reason: str = Field(min_length=1)


class OutsideActionReport(Input):
    operation: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,200}$")
    request_id: str | None = None
    action: str = Field(min_length=1, max_length=200)
    occurred_at: datetime
    credential: CredentialRef | None = None
    authorization: list[str] = Field(default_factory=list)
    outcome: dict[str, Any] | str


class OutsideStateUpdate(Input):
    operation: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,200}$")
    state: Literal["awake", "asleep"]
    reason: str = Field(min_length=1)


def load_master_key(credentials_dir: Path | None = None) -> bytes:
    """Load the 32-byte AES-256-GCM custody master key from CREDENTIALS_DIRECTORY/custody-key."""
    directory = credentials_dir or (Path(os.environ["CREDENTIALS_DIRECTORY"]) if "CREDENTIALS_DIRECTORY" in os.environ else None)
    if directory is None:
        raise Failure(503, "custody-unavailable", "Custody credentials directory is not configured")
    path = directory / "custody-key"
    if not path.is_file():
        raise Failure(503, "custody-unavailable", "Custody master key is not installed")
    raw = path.read_bytes().strip()
    if len(raw) == 32:
        return raw
    text = raw.decode("ascii", errors="ignore").strip()
    if len(text) == 64:
        try:
            return bytes.fromhex(text)
        except ValueError:
            pass
    try:
        decoded = base64.b64decode(text, validate=True)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass
    raise Failure(503, "custody-unavailable", "Custody master key must be 32 bytes (raw, hex, or base64)")


def _contains_secret_key(obj: Any) -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in SECRET_FORBIDDEN_KEYS or _contains_secret_key(v):
                return True
    elif isinstance(obj, list):
        return any(_contains_secret_key(item) for item in obj)
    return False


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class CustodyStore:
    def __init__(self, pool: asyncpg.Pool, master_key: bytes, *, dialogue=None, receipt_writer=None):
        if len(master_key) != 32:
            raise ValueError("CustodyStore requires a 32-byte AES-256 master key")
        self.pool = pool
        self._aead = AESGCM(master_key)
        self.dialogue = dialogue
        self.receipt_writer = receipt_writer

    def _aad(self, being: str, name: str, version: int) -> bytes:
        return f"zaum:custody:v1:{being}:{name}:{version}".encode("utf-8")

    def encrypt(self, being: str, name: str, version: int, value: dict[str, Any]) -> tuple[str, str]:
        nonce = os.urandom(12)
        plaintext = _canon(value).encode("utf-8")
        ct = self._aead.encrypt(nonce, plaintext, self._aad(being, name, version))
        return base64.b64encode(ct).decode("ascii"), base64.b64encode(nonce).decode("ascii")

    def decrypt(self, being: str, name: str, version: int, ciphertext_b64: str, nonce_b64: str) -> dict[str, Any]:
        ct = base64.b64decode(ciphertext_b64)
        nonce = base64.b64decode(nonce_b64)
        plaintext = self._aead.decrypt(nonce, ct, self._aad(being, name, version))
        return json.loads(plaintext.decode("utf-8"))

    async def _write_receipt(self, conn: asyncpg.Connection, being: str, kind: str,
                             operation_id: str | None, payload: dict[str, Any]) -> str:
        if _contains_secret_key(payload):
            raise Failure(422, "custody-secret-leak", "Receipts and reports cannot carry credential fields")
        receipt_id = await conn.fetchval(
            "INSERT INTO api.outside_receipts (being, kind, operation_id, payload_json, matrix_event_id) "
            "VALUES ($1, $2, $3, $4::jsonb, $5) RETURNING receipt_id",
            being, kind, operation_id, _canon(payload), f"pending:{uuid.uuid4().hex}",
        )
        event_id = f"$receipt-{receipt_id}"
        if self.receipt_writer is not None:
            event_id = await self.receipt_writer(being, kind, payload, receipt_id)
        await conn.execute(
            "UPDATE api.outside_receipts SET matrix_event_id=$2 WHERE receipt_id=$1",
            receipt_id, event_id,
        )
        return event_id

    async def _lock_state(self, conn: asyncpg.Connection, being: str) -> str:
        await conn.execute(
            "INSERT INTO api.outside_state (being, state, reason, updated_by, operation_id, receipt_event_id) "
            "VALUES ($1, 'awake', 'Initial state', 'system', 'init:' || $1, '$init') "
            "ON CONFLICT (being) DO NOTHING",
            being,
        )
        row = await conn.fetchrow("SELECT state FROM api.outside_state WHERE being=$1 FOR UPDATE", being)
        return row["state"]

    async def is_asleep(self, being: str) -> bool:
        async with self.pool.acquire() as conn:
            state = await conn.fetchval("SELECT state FROM api.outside_state WHERE being=$1", being)
        return state == "asleep"

    async def put_credential(self, being: str, name: str, body: CredentialPut) -> dict[str, Any]:
        expires = body.expires_at.astimezone(timezone.utc) if body.expires_at is not None else None
        async with self.pool.acquire() as conn, conn.transaction():
            existing = await conn.fetchrow(
                "SELECT * FROM api.outside_credentials WHERE being=$1 AND name=$2 AND operation_id=$3",
                being, name, body.operation,
            )
            if existing is not None:
                prev_value = self.decrypt(being, name, existing["version"],
                                          existing["ciphertext_b64"], existing["nonce_b64"])
                prev_auth = json.loads(existing["authorization_events"]) if isinstance(existing["authorization_events"], str) else existing["authorization_events"]
                prev_exp = existing["expires_at"].astimezone(timezone.utc) if existing["expires_at"] else None
                if (existing["provider"] != body.provider or existing["kind"] != body.kind
                        or prev_auth != body.authorization or prev_exp != expires
                        or prev_value != body.value):
                    raise Failure(409, "custody-operation", "Operation reused with changed credential fields")
                return {
                    "name": name,
                    "version": existing["version"],
                    "receipt_event_id": existing["receipt_event_id"],
                }

            current_version = await conn.fetchval(
                "SELECT COALESCE(MAX(version), 0) FROM api.outside_credentials WHERE being=$1 AND name=$2",
                being, name,
            )
            if body.expected_version is None and current_version != 0:
                raise Failure(409, "custody-version", "Credential already exists; pass expected_version")
            if body.expected_version is not None and body.expected_version != current_version:
                raise Failure(409, "custody-version", f"expected_version {body.expected_version} != current {current_version}")

            new_version = current_version + 1
            ct_b64, nonce_b64 = self.encrypt(being, name, new_version, body.value)
            receipt_payload = {
                "being": being,
                "name": name,
                "version": new_version,
                "provider": body.provider,
                "kind": body.kind,
                "authorization": body.authorization,
                "expires_at": expires.isoformat() if expires else None,
            }
            receipt_event_id = await self._write_receipt(conn, being, "credential_put", body.operation, receipt_payload)
            await conn.execute(
                "INSERT INTO api.outside_credentials "
                "(being, name, version, provider, kind, ciphertext_b64, nonce_b64, expires_at, authorization_events, operation_id, receipt_event_id) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10,$11)",
                being, name, new_version, body.provider, body.kind, ct_b64, nonce_b64,
                expires, _canon(body.authorization), body.operation, receipt_event_id,
            )
        event("credential-declared", status=200, actor=being)
        return {"name": name, "version": new_version, "receipt_event_id": receipt_event_id}

    async def delete_credential(self, being: str, name: str, *, operation: str | None = None) -> bool:
        op = operation or f"revoke-{being}-{name}-{int(time.time() * 1000)}"
        async with self.pool.acquire() as conn, conn.transaction():
            deleted = await conn.execute(
                "DELETE FROM api.outside_credentials WHERE being=$1 AND name=$2",
                being, name,
            )
            count = int(deleted.split()[-1]) if deleted else 0
            if count > 0:
                await self._write_receipt(
                    conn, being, "credential_revoked", op,
                    {"being": being, "name": name, "deleted_versions": count},
                )
        if count > 0:
            event("credential-revoked", status=200, actor=being)
        return count > 0

    async def list_credentials(self, being: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT DISTINCT ON (being, name) being, name, version, provider, kind, expires_at, "
            "authorization_events, receipt_event_id, created_at "
            "FROM api.outside_credentials "
            + ("WHERE being=$1 " if being is not None else "")
            + "ORDER BY being, name, version DESC"
        )
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(query, *( [being] if being is not None else [] ))
        out = []
        for r in rows:
            auth = json.loads(r["authorization_events"]) if isinstance(r["authorization_events"], str) else r["authorization_events"]
            out.append({
                "being": r["being"],
                "name": r["name"],
                "version": r["version"],
                "provider": r["provider"],
                "kind": r["kind"],
                "expires_at": r["expires_at"].astimezone(timezone.utc).isoformat() if r["expires_at"] else None,
                "authorization": auth,
                "receipt_event_id": r["receipt_event_id"],
                "created_at": r["created_at"].astimezone(timezone.utc).isoformat(),
            })
        return out

    async def release_credential(self, being: str, name: str, body: CredentialReleaseRequest) -> dict[str, Any]:
        # Serialize against outside_state; refusal receipts persist even when releasing raises.
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                state = await self._lock_state(conn, being)
                prev = await conn.fetchrow(
                    "SELECT kind, payload_json, matrix_event_id FROM api.outside_receipts "
                    "WHERE being=$1 AND operation_id=$2 AND kind IN ('credential_release', 'credential_release_refused')",
                    being, body.operation,
                )
                if prev is not None:
                    prev_payload = json.loads(prev["payload_json"]) if isinstance(prev["payload_json"], str) else prev["payload_json"]
                    if prev["kind"] == "credential_release_refused" or prev_payload.get("name") != name:
                        raise Failure(409, "custody-operation", "Use a new operation after a refused or different release")
                if state == "asleep":
                    receipt_id = await self._write_receipt(
                        conn, being, "credential_release_refused", body.operation,
                        {"being": being, "name": name, "reason": "asleep"},
                    )
                    refused_event = receipt_id
                else:
                    refused_event = None
                    row = await conn.fetchrow(
                        "SELECT version, provider, kind, ciphertext_b64, nonce_b64, expires_at "
                        "FROM api.outside_credentials WHERE being=$1 AND name=$2 ORDER BY version DESC LIMIT 1",
                        being, name,
                    )
                    if row is None:
                        raise Failure(404, "custody-missing", f"No credential named {name!r} for {being}")
                    value = self.decrypt(being, name, row["version"], row["ciphertext_b64"], row["nonce_b64"])
                    receipt_event_id = await self._write_receipt(
                        conn, being, "credential_release", body.operation,
                        {"being": being, "name": name, "version": row["version"], "provider": row["provider"]},
                    )
                    event("credential-released", status=200, actor=being)
                    return {
                        "name": name,
                        "version": row["version"],
                        "value": value,
                        "receipt_event_id": receipt_event_id,
                    }
        raise Failure(403, "outside-asleep", f"Outside {being} is asleep; release refused ({refused_event})", cause="no_grant")

    async def _verify_pair_request_event(self, being: str, request_event_id: str) -> None:
        if self.dialogue is None:
            return
        pair = await self.dialogue.registry.pair(being)
        await self.dialogue.check(pair)
        from urllib.parse import quote
        ev = await self.dialogue.matrix(
            pair, "GET", "/rooms/" + quote(pair.room, safe="") + "/event/" + quote(request_event_id, safe=""),
        )
        if ev.get("event_id") != request_event_id or ev.get("room_id") != pair.room or ev.get("sender") != pair.inside:
            raise Failure(403, "action-provenance", "request_event_id must be a message from this outside's inside in their pair room", cause="no_grant")

    async def request_action(self, being: str, body: ActionGateRequest) -> dict[str, Any]:
        if _contains_secret_key(body.arguments):
            raise Failure(422, "custody-secret-leak", "Action arguments cannot carry credential fields")
        args_canon = _canon(body.arguments)
        cred_name = body.credential.name if body.credential else None
        cred_ver = body.credential.version if body.credential else None

        async with self.pool.acquire() as conn, conn.transaction():
            state = await self._lock_state(conn, being)
            if state == "asleep":
                raise Failure(403, "outside-asleep", f"Outside {being} is asleep; action requests refused", cause="no_grant")
            existing = await conn.fetchrow(
                "SELECT * FROM api.outside_action_requests WHERE being=$1 AND operation_id=$2",
                being, body.operation,
            )
            if existing is not None:
                prev_args = _canon(json.loads(existing["arguments_json"]) if isinstance(existing["arguments_json"], str) else existing["arguments_json"])
                if (existing["request_event_id"] != body.request_event_id
                        or existing["action"] != body.action
                        or prev_args != args_canon
                        or existing["credential_name"] != cred_name
                        or existing["credential_version"] != cred_ver):
                    raise Failure(409, "action-operation", "Action request operation reused with different parameters")
                return {
                    "request_id": existing["request_id"],
                    "decision": existing["decision"],
                    "receipt_event_id": existing["receipt_event_id"],
                }

        await self._verify_pair_request_event(being, body.request_event_id)

        async with self.pool.acquire() as conn, conn.transaction():
            state = await self._lock_state(conn, being)
            if state == "asleep":
                raise Failure(403, "outside-asleep", f"Outside {being} is asleep; action requests refused", cause="no_grant")
            if cred_name is not None:
                exists = await conn.fetchval(
                    "SELECT 1 FROM api.outside_credentials WHERE being=$1 AND name=$2 AND version=$3",
                    being, cred_name, cred_ver,
                )
                if not exists:
                    raise Failure(404, "custody-missing", "Referenced credential name/version does not exist")

            grants = await conn.fetch(
                "SELECT grant_id, argument_constraints_json FROM api.outside_standing_grants "
                "WHERE being=$1 AND action=$2 AND revoked_at IS NULL ORDER BY grant_id",
                being, body.action,
            )
            matched_grant = None
            for g in grants:
                constraints = (json.loads(g["argument_constraints_json"])
                               if isinstance(g["argument_constraints_json"], str) else g["argument_constraints_json"])
                if all(body.arguments.get(k) == v for k, v in constraints.items()):
                    matched_grant = g["grant_id"]
                    break

            decision = "allow" if matched_grant is not None else "pending"
            request_id = f"req_{uuid.uuid4().hex[:16]}"
            receipt_event_id = await self._write_receipt(
                conn, being, "action_request", body.operation,
                {
                    "request_id": request_id,
                    "being": being,
                    "request_event_id": body.request_event_id,
                    "action": body.action,
                    "arguments": body.arguments,
                    "credential": body.credential.model_dump() if body.credential else None,
                    "decision": decision,
                    "grant_id": matched_grant,
                },
            )
            await conn.execute(
                "INSERT INTO api.outside_action_requests "
                "(request_id, being, operation_id, request_event_id, action, arguments_json, credential_name, credential_version, "
                "decision, decision_grant_id, receipt_event_id) "
                "VALUES ($1,$2,$3,$4,$5,$6::jsonb,$7,$8,$9,$10,$11)",
                request_id, being, body.operation, body.request_event_id, body.action, args_canon,
                cred_name, cred_ver, decision, matched_grant, receipt_event_id,
            )
        return {"request_id": request_id, "decision": decision, "receipt_event_id": receipt_event_id}

    async def decide_action(self, request_id: str, actor: str, body: ActionDecisionRequest) -> dict[str, Any]:
        if not isinstance(actor, str) or not actor.startswith("owner:") or len(actor) <= len("owner:"):
            raise Failure(
                403,
                "action-decision",
                "Only the owner principal may decide outside action requests or issue standing grants",
                cause="no_grant",
            )
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow("SELECT * FROM api.outside_action_requests WHERE request_id=$1 FOR UPDATE", request_id)
            if row is None:
                raise Failure(404, "action-missing", "No action request with this request_id")
            if row["decision"] != "pending":
                if row["decision"] == body.decision and row["decided_by"] == actor:
                    return {
                        "request_id": request_id,
                        "decision": row["decision"],
                        "receipt_event_id": row["decision_event_id"] or row["receipt_event_id"],
                    }
                raise Failure(409, "action-decided", f"Action request already decided as {row['decision']}")
            grant_id = None
            if body.decision == "allow" and body.grant_standing:
                constraints = body.argument_constraints or {}
                grant_id = await conn.fetchval(
                    "INSERT INTO api.outside_standing_grants (being, action, argument_constraints_json, granted_by, reason) "
                    "VALUES ($1,$2,$3::jsonb,$4,$5) RETURNING grant_id",
                    row["being"], row["action"], _canon(constraints), actor, body.reason,
                )
            receipt_event_id = await self._write_receipt(
                conn, row["being"], "action_decision", body.operation,
                {
                    "request_id": request_id,
                    "being": row["being"],
                    "action": row["action"],
                    "decision": body.decision,
                    "decided_by": actor,
                    "grant_standing": body.grant_standing,
                    "grant_id": grant_id,
                    "reason": body.reason,
                },
            )
            await conn.execute(
                "UPDATE api.outside_action_requests "
                "SET decision=$2, decided_by=$3, decision_grant_id=$4, decision_event_id=$5, updated_at=clock_timestamp() "
                "WHERE request_id=$1",
                request_id, body.decision, actor, grant_id, receipt_event_id,
            )
        return {"request_id": request_id, "decision": body.decision, "receipt_event_id": receipt_event_id}

    async def report_action(self, being: str, body: OutsideActionReport) -> dict[str, Any]:
        if _contains_secret_key(body.outcome):
            raise Failure(422, "custody-secret-leak", "Action reports cannot carry credential fields")
        occurred = body.occurred_at.astimezone(timezone.utc)
        payload = {
            "being": being,
            "request_id": body.request_id,
            "action": body.action,
            "occurred_at": occurred.isoformat(),
            "credential": body.credential.model_dump() if body.credential else None,
            "authorization": body.authorization,
            "outcome": body.outcome,
        }
        canon_payload = _canon(payload)
        async with self.pool.acquire() as conn, conn.transaction():
            state = await self._lock_state(conn, being)
            if state == "asleep":
                raise Failure(403, "outside-asleep", f"Outside {being} is asleep; action report refused", cause="no_grant")
            prev = await conn.fetchrow(
                "SELECT payload_json, matrix_event_id FROM api.outside_receipts "
                "WHERE being=$1 AND kind='outside_action' AND operation_id=$2",
                being, body.operation,
            )
            if prev is not None:
                prev_canon = _canon(json.loads(prev["payload_json"]) if isinstance(prev["payload_json"], str) else prev["payload_json"])
                if prev_canon != canon_payload:
                    raise Failure(409, "action-operation", "Action report operation reused with changed fields")
                return {"receipt_event_id": prev["matrix_event_id"]}
            if body.request_id is not None:
                req = await conn.fetchrow(
                    "SELECT being, decision FROM api.outside_action_requests WHERE request_id=$1",
                    body.request_id,
                )
                if req is None or req["being"] != being:
                    raise Failure(404, "action-missing", "Action report references unknown request_id")
                if req["decision"] != "allow":
                    raise Failure(403, "action-unauthorized", f"Action request {body.request_id} is {req['decision']}, not allow", cause="no_grant")
            receipt_event_id = await self._write_receipt(conn, being, "outside_action", body.operation, payload)
        return {"receipt_event_id": receipt_event_id}

    async def set_outside_state(self, being: str, actor: str, body: OutsideStateUpdate) -> dict[str, Any]:
        async with self.pool.acquire() as conn, conn.transaction():
            if not await conn.fetchval("SELECT 1 FROM api.beings WHERE being=$1", being):
                raise Failure(404, "being-missing", f"Being {being} is not registered")
            await self._lock_state(conn, being)
            existing = await conn.fetchrow("SELECT * FROM api.outside_state WHERE being=$1", being)
            if existing is not None and existing["operation_id"] == body.operation:
                if existing["state"] != body.state or existing["reason"] != body.reason:
                    raise Failure(409, "state-operation", "State operation reused with different parameters")
                return {"being": being, "state": existing["state"], "receipt_event_id": existing["receipt_event_id"]}
            receipt_event_id = await self._write_receipt(
                conn, being, "outside_state", body.operation,
                {"being": being, "state": body.state, "reason": body.reason, "updated_by": actor},
            )
            await conn.execute(
                "UPDATE api.outside_state SET state=$2, reason=$3, updated_by=$4, operation_id=$5, "
                "receipt_event_id=$6, updated_at=clock_timestamp() WHERE being=$1",
                being, body.state, body.reason, actor, body.operation, receipt_event_id,
            )
        event(f"outside-{body.state}", status=200, actor=actor)
        return {"being": being, "state": body.state, "receipt_event_id": receipt_event_id}

    async def pending_requests(self, being: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT request_id, being, request_event_id, action, arguments_json, credential_name, credential_version, "
            "decision, receipt_event_id, created_at FROM api.outside_action_requests WHERE decision='pending' "
            + ("AND being=$1 " if being is not None else "")
            + "ORDER BY created_at ASC"
        )
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(query, *([being] if being is not None else []))
        return [
            {
                "request_id": r["request_id"],
                "being": r["being"],
                "request_event_id": r["request_event_id"],
                "action": r["action"],
                "arguments": json.loads(r["arguments_json"]) if isinstance(r["arguments_json"], str) else r["arguments_json"],
                "credential": {"name": r["credential_name"], "version": r["credential_version"]} if r["credential_name"] else None,
                "decision": r["decision"],
                "receipt_event_id": r["receipt_event_id"],
                "created_at": r["created_at"].astimezone(timezone.utc).isoformat(),
            }
            for r in rows
        ]

    async def recent_receipts(self, being: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        query = (
            "SELECT receipt_id, being, kind, operation_id, payload_json, matrix_event_id, created_at "
            "FROM api.outside_receipts "
            + ("WHERE being=$1 " if being is not None else "")
            + "ORDER BY receipt_id DESC LIMIT " + str(int(limit))
        )
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(query, *([being] if being is not None else []))
        return [
            {
                "receipt_id": r["receipt_id"],
                "being": r["being"],
                "kind": r["kind"],
                "operation_id": r["operation_id"],
                "payload": json.loads(r["payload_json"]) if isinstance(r["payload_json"], str) else r["payload_json"],
                "matrix_event_id": r["matrix_event_id"],
                "created_at": r["created_at"].astimezone(timezone.utc).isoformat(),
            }
            for r in rows
        ]
