"""Owner sovereignty controls: factory reset, selective memory edits, and verified export/import."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Literal

import asyncpg
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field

from witness.disclosure import export_disclosure
from witness.store import WitnessStore
from witness.verify import VerificationError, verify_bundle
from .problems import Failure, event


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class FactoryResetRequest(Input):
    confirmation: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class MemoryPatchRequest(Input):
    text: str | None = None
    payload: dict[str, Any] | None = None
    argument_constraints: dict[str, Any] | None = None
    state: dict[str, Any] | None = None
    self_text: str | None = None
    outside_state: Literal["awake", "asleep"] | None = None
    reason: str = Field(min_length=1)


class MemoryDeleteRequest(Input):
    reason: str = Field(min_length=1)


class ExportRequest(Input):
    reason: str = Field(default="owner export", min_length=1)


class ImportRequest(Input):
    kit: dict[str, Any]
    require_confirmed: bool = False
    reason: str = Field(default="owner import", min_length=1)


MEMORY_KINDS = frozenset({"summaries", "runtime_state", "standing_grants", "beings", "outside_receipts"})


def _decode_json_fields(d: dict[str, Any], *fields: str) -> dict[str, Any]:
    for field in fields:
        val = d.get(field)
        if isinstance(val, str):
            d[field] = json.loads(val)
    return d


class OwnerOps:
    def __init__(self, pool: asyncpg.Pool, witness: WitnessStore | None = None, custody: Any = None):
        self.pool = pool
        self.witness = witness
        self.custody = custody

    async def factory_reset(self, actor: str, body: FactoryResetRequest) -> dict[str, Any]:
        if body.confirmation != "FACTORY_RESET":
            raise Failure(422, "factory-reset", "Confirmation must equal 'FACTORY_RESET'")
        async with self.pool.acquire() as conn, conn.transaction():
            raw_counts = await conn.fetchval(
                "SELECT api.owner_factory_reset($1, $2)", actor, body.reason
            )
        counts = json.loads(raw_counts) if isinstance(raw_counts, str) else dict(raw_counts)
        head = self.witness.head() if self.witness is not None else None
        event("owner-factory-reset", status=200, actor=actor)
        return {
            "reset": True,
            "counts": counts,
            "witness_preserved": True,
            "witness_head": head,
        }

    async def list_memory(self, kind: str) -> list[dict[str, Any]]:
        if kind not in MEMORY_KINDS:
            raise Failure(404, "memory-kind", f"Unknown memory kind '{kind}'")
        async with self.pool.acquire() as conn:
            if kind == "summaries":
                rows = await conn.fetch("SELECT * FROM api.owner_list_summaries()")
                overrides = await conn.fetch(
                    "SELECT item_id, action, replacement_json, reason, created_at "
                    "FROM api.owner_memory_overrides WHERE kind = 'summaries'"
                )
                ov_map = {r["item_id"]: r for r in overrides}
                out: list[dict[str, Any]] = []
                for row in rows:
                    key = f"{row['being']}:{row['id']}"
                    ov = ov_map.get(key) or ov_map.get(str(row["id"]))
                    if ov and ov["action"] == "hide":
                        continue
                    item = _decode_json_fields(jsonable_encoder(dict(row)), "covers")
                    if ov and ov["action"] == "edit":
                        rep = json.loads(ov["replacement_json"]) if isinstance(ov["replacement_json"], str) else ov["replacement_json"]
                        if isinstance(rep, dict) and "text" in rep:
                            item["text"] = rep["text"]
                        item["owner_edited"] = True
                        item["edit_reason"] = ov["reason"]
                    out.append(item)
                return out

            if kind == "runtime_state":
                rows = await conn.fetch("SELECT * FROM api.owner_list_runtime_state()")
                return [_decode_json_fields(jsonable_encoder(dict(r)), "state", "dialogue_stop") for r in rows]

            if kind == "standing_grants":
                rows = await conn.fetch(
                    "SELECT grant_id, being, action, argument_constraints_json, granted_by, reason, granted_at, revoked_at "
                    "FROM api.outside_standing_grants ORDER BY grant_id ASC"
                )
                items = []
                for r in rows:
                    d = jsonable_encoder(dict(r))
                    c = d.get("argument_constraints_json")
                    if isinstance(c, str):
                        d["argument_constraints_json"] = json.loads(c)
                    items.append(d)
                return items

            if kind == "beings":
                rows = await conn.fetch(
                    "SELECT b.being, b.inside, b.outside, b.room, b.indexer, b.registered_by, b.registered_at, "
                    "COALESCE(s.state, 'awake') AS outside_state, s.reason AS state_reason, s.updated_at AS state_updated_at "
                    "FROM api.beings b LEFT JOIN api.outside_state s USING (being) ORDER BY b.being"
                )
                return [jsonable_encoder(dict(r)) for r in rows]

            rows = await conn.fetch(
                "SELECT receipt_id, being, kind, operation_id, payload_json, matrix_event_id, created_at "
                "FROM api.outside_receipts ORDER BY receipt_id ASC"
            )
            overrides = await conn.fetch(
                "SELECT item_id, action, replacement_json, reason FROM api.owner_memory_overrides WHERE kind = 'outside_receipts'"
            )
            ov_map = {r["item_id"]: r for r in overrides}
            result: list[dict[str, Any]] = []
            for r in rows:
                ov = ov_map.get(str(r["receipt_id"]))
                if ov and ov["action"] == "hide":
                    continue
                d = jsonable_encoder(dict(r))
                if isinstance(d.get("payload_json"), str):
                    d["payload_json"] = json.loads(d["payload_json"])
                if ov and ov["action"] == "edit" and ov["replacement_json"]:
                    rep = json.loads(ov["replacement_json"]) if isinstance(ov["replacement_json"], str) else ov["replacement_json"]
                    d["payload_json"] = rep
                    d["owner_edited"] = True
                result.append(d)
            return result

    async def patch_memory(self, kind: str, item_id: str, actor: str, body: MemoryPatchRequest) -> dict[str, Any]:
        if kind not in MEMORY_KINDS:
            raise Failure(404, "memory-kind", f"Unknown memory kind '{kind}'")
        async with self.pool.acquire() as conn, conn.transaction():
            if kind == "summaries":
                if body.text is None or not body.text.strip():
                    raise Failure(422, "memory-patch", "Field 'text' is required to edit a summary")
                replacement = json.dumps({"text": body.text})
                await conn.execute(
                    "INSERT INTO api.owner_memory_overrides(kind, item_id, action, replacement_json, reason, actor) "
                    "VALUES ('summaries', $1, 'edit', $2::jsonb, $3, $4) "
                    "ON CONFLICT (kind, item_id) DO UPDATE SET action = 'edit', replacement_json = EXCLUDED.replacement_json, "
                    "reason = EXCLUDED.reason, actor = EXCLUDED.actor, created_at = clock_timestamp()",
                    item_id, replacement, body.reason, actor,
                )
                result = {"kind": kind, "item_id": item_id, "action": "edit", "text": body.text}

            elif kind == "outside_receipts":
                if body.payload is None:
                    raise Failure(422, "memory-patch", "Field 'payload' is required to edit a receipt view")
                replacement = json.dumps(body.payload)
                await conn.execute(
                    "INSERT INTO api.owner_memory_overrides(kind, item_id, action, replacement_json, reason, actor) "
                    "VALUES ('outside_receipts', $1, 'edit', $2::jsonb, $3, $4) "
                    "ON CONFLICT (kind, item_id) DO UPDATE SET action = 'edit', replacement_json = EXCLUDED.replacement_json, "
                    "reason = EXCLUDED.reason, actor = EXCLUDED.actor, created_at = clock_timestamp()",
                    item_id, replacement, body.reason, actor,
                )
                result = {"kind": kind, "item_id": item_id, "action": "edit", "payload": body.payload}

            elif kind == "standing_grants":
                try:
                    gid = int(item_id)
                except ValueError:
                    raise Failure(422, "memory-patch", "standing_grants item_id must be an integer grant_id") from None
                constraints = json.dumps(body.argument_constraints or {})
                row = await conn.fetchrow(
                    "UPDATE api.outside_standing_grants "
                    "SET argument_constraints_json = $2::jsonb, reason = $3 "
                    "WHERE grant_id = $1 RETURNING grant_id, being, action, argument_constraints_json, reason",
                    gid, constraints, body.reason,
                )
                if row is None:
                    raise Failure(404, "memory-item", f"Standing grant {gid} not found")
                result = _decode_json_fields(jsonable_encoder(dict(row)), "argument_constraints_json")

            elif kind == "runtime_state":
                if body.state is None:
                    raise Failure(422, "memory-patch", "Field 'state' is required to edit runtime_state")
                row = await conn.fetchrow(
                    "SELECT * FROM api.owner_update_runtime_state($1, $2::jsonb, $3)",
                    item_id, json.dumps(body.state), body.self_text,
                )
                if row is None:
                    raise Failure(404, "memory-item", f"Runtime state for being '{item_id}' not found")
                result = _decode_json_fields(jsonable_encoder(dict(row)), "state", "dialogue_stop")

            else:
                if body.outside_state is None:
                    raise Failure(422, "memory-patch", "Field 'outside_state' is required for beings")
                if self.custody is None:
                    raise Failure(503, "custody-unavailable", "Credential custody is not configured")
                from .custody import OutsideStateUpdate
                result = await self.custody.set_outside_state(
                    item_id, actor, OutsideStateUpdate(operation=f"owner-patch:{item_id}:{body.outside_state}", state=body.outside_state, reason=body.reason)
                )

            await conn.execute(
                "INSERT INTO api.owner_audit(action, actor, reason, details_json) VALUES ('memory_patch', $1, $2, $3::jsonb)",
                actor, body.reason, json.dumps({"kind": kind, "item_id": item_id}),
            )
        event("owner-memory-patch", status=200, actor=actor)
        return result

    async def delete_memory(self, kind: str, item_id: str, actor: str, reason: str) -> dict[str, Any]:
        if kind not in MEMORY_KINDS:
            raise Failure(404, "memory-kind", f"Unknown memory kind '{kind}'")
        async with self.pool.acquire() as conn, conn.transaction():
            if kind in ("summaries", "outside_receipts"):
                await conn.execute(
                    "INSERT INTO api.owner_memory_overrides(kind, item_id, action, replacement_json, reason, actor) "
                    "VALUES ($1, $2, 'hide', NULL, $3, $4) "
                    "ON CONFLICT (kind, item_id) DO UPDATE SET action = 'hide', replacement_json = NULL, "
                    "reason = EXCLUDED.reason, actor = EXCLUDED.actor, created_at = clock_timestamp()",
                    kind, item_id, reason, actor,
                )
                out = {"kind": kind, "item_id": item_id, "deleted": True, "witness_preserved": True}
            elif kind == "standing_grants":
                try:
                    gid = int(item_id)
                except ValueError:
                    raise Failure(422, "memory-delete", "standing_grants item_id must be an integer grant_id") from None
                row = await conn.fetchrow(
                    "UPDATE api.outside_standing_grants SET revoked_at = COALESCE(revoked_at, clock_timestamp()) "
                    "WHERE grant_id = $1 RETURNING grant_id, revoked_at",
                    gid,
                )
                if row is None:
                    raise Failure(404, "memory-item", f"Standing grant {gid} not found")
                out = {"kind": kind, "item_id": item_id, "revoked_at": row["revoked_at"].isoformat()}
            elif kind == "runtime_state":
                row = await conn.fetchrow(
                    "SELECT * FROM api.owner_update_runtime_state($1, '{}'::jsonb, NULL)", item_id
                )
                if row is None:
                    raise Failure(404, "memory-item", f"Runtime state for being '{item_id}' not found")
                out = {"kind": kind, "item_id": item_id, "cleared": True, "revision": row["revision"]}
            else:
                raise Failure(409, "memory-delete", "Registered beings cannot be deleted via memory endpoint; use factory-reset or sleep")

            await conn.execute(
                "INSERT INTO api.owner_audit(action, actor, reason, details_json) VALUES ('memory_delete', $1, $2, $3::jsonb)",
                actor, reason, json.dumps({"kind": kind, "item_id": item_id}),
            )
        event("owner-memory-delete", status=200, actor=actor)
        return out

    async def export_sovereignty_kit(self, actor: str, reason: str) -> dict[str, Any]:
        if self.witness is None:
            raise Failure(503, "witness-unavailable", "Held History Witness is not configured")
        commits = self.witness.list_commits()
        disclosures: list[dict[str, Any]] = []
        for rec_file in sorted(self.witness.records_dir.glob("*.json")):
            meta = json.loads(rec_file.read_text(encoding="utf-8"))
            entry = meta["entry"]
            disclosures.append(export_disclosure(self.witness, entry["kind"], str(entry["id"])))

        async with self.pool.acquire() as conn:
            beings = [jsonable_encoder(dict(r)) for r in await conn.fetch(
                "SELECT being, inside, outside, room, indexer, registered_by, registered_at FROM api.beings ORDER BY being"
            )]
            grants = []
            for r in await conn.fetch(
                "SELECT grant_id, being, action, argument_constraints_json, granted_by, reason, granted_at, revoked_at "
                "FROM api.outside_standing_grants ORDER BY grant_id ASC"
            ):
                d = jsonable_encoder(dict(r))
                if isinstance(d.get("argument_constraints_json"), str):
                    d["argument_constraints_json"] = json.loads(d["argument_constraints_json"])
                grants.append(d)
            receipts = []
            for r in await conn.fetch(
                "SELECT receipt_id, being, kind, operation_id, payload_json, matrix_event_id, created_at "
                "FROM api.outside_receipts ORDER BY receipt_id ASC"
            ):
                d = jsonable_encoder(dict(r))
                if isinstance(d.get("payload_json"), str):
                    d["payload_json"] = json.loads(d["payload_json"])
                receipts.append(d)
            overrides = []
            for r in await conn.fetch(
                "SELECT kind, item_id, action, replacement_json, reason, actor, created_at "
                "FROM api.owner_memory_overrides ORDER BY override_id ASC"
            ):
                d = jsonable_encoder(dict(r))
                if isinstance(d.get("replacement_json"), str):
                    d["replacement_json"] = json.loads(d["replacement_json"])
                overrides.append(d)
            await conn.execute(
                "INSERT INTO api.owner_audit(action, actor, reason, details_json) VALUES ('export_kit', $1, $2, $3::jsonb)",
                actor, reason, json.dumps({"commits": len(commits), "disclosures": len(disclosures)}),
            )

        event("owner-export-kit", status=200, actor=actor)
        return {
            "version": 1,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "witness_pubkey_pem": self.witness.public_key_pem,
            "witness_head": self.witness.head(),
            "witness_commits": commits,
            "disclosures": disclosures,
            "records": {
                "beings": beings,
                "standing_grants": grants,
                "outside_receipts": receipts,
                "memory_overrides": overrides,
            },
        }

    async def import_sovereignty_kit(
        self, actor: str, kit: dict[str, Any], *, require_confirmed: bool = False, reason: str = "owner import"
    ) -> dict[str, Any]:
        if not isinstance(kit, dict) or kit.get("version") != 1:
            raise Failure(422, "import-verification", "Sovereignty kit must have version == 1")
        for req_key in ("witness_pubkey_pem", "witness_commits", "disclosures", "records"):
            if req_key not in kit:
                raise Failure(422, "import-verification", f"Sovereignty kit missing '{req_key}'")

        pubkey = kit["witness_pubkey_pem"]
        commits = kit["witness_commits"]
        disclosures = kit["disclosures"]
        if not isinstance(commits, list) or not isinstance(disclosures, list):
            raise Failure(422, "import-verification", "witness_commits and disclosures must be lists")

        commit_map: dict[str, dict[str, Any]] = {}
        for c in commits:
            if not isinstance(c, dict) or "commit_hash" not in c:
                raise Failure(422, "import-verification", "Malformed commit entry in witness_commits")
            commit_map[c["commit_hash"]] = c

        verified_count = 0
        disclosed_receipts: dict[str, dict[str, Any]] = {}
        for bundle in disclosures:
            if not isinstance(bundle, dict):
                raise Failure(422, "import-verification", "Malformed disclosure bundle")
            if bundle.get("witness_pubkey_pem") != pubkey:
                raise Failure(422, "import-verification", "Disclosure public key does not match kit witness_pubkey_pem")
            ch = bundle.get("commit_hash")
            if ch not in commit_map:
                raise Failure(422, "import-verification", f"Disclosure commit_hash {ch!r} absent from witness_commits")
            if commit_map[ch].get("commit_body") != bundle.get("commit_body"):
                raise Failure(422, "import-verification", f"Disclosure commit_body mismatch for commit {ch}")
            try:
                verify_bundle(bundle, require_confirmed=require_confirmed)
            except VerificationError as exc:
                raise Failure(422, "import-verification", f"Sovereignty kit verification failed: {exc}") from None
            entry = bundle["entry"]
            if entry.get("kind") == "outside_receipt":
                disclosed_receipts[str(entry["id"])] = entry.get("body") or {}
            verified_count += 1

        records = kit["records"]
        receipts = records.get("outside_receipts") or []
        grants = records.get("standing_grants") or []
        overrides = records.get("memory_overrides") or []

        for rec in receipts:
            rid = str(rec.get("receipt_id", ""))
            if rid in disclosed_receipts:
                body = disclosed_receipts[rid]
                if (
                    body.get("being") != rec.get("being")
                    or body.get("receipt_kind") != rec.get("kind")
                    or body.get("matrix_event_id") != rec.get("matrix_event_id")
                    or body.get("payload") != rec.get("payload_json")
                ):
                    raise Failure(422, "import-verification", f"Receipt {rid} does not match its verified Witness disclosure")

        restored = {"outside_receipts": 0, "standing_grants": 0, "memory_overrides": 0}
        async with self.pool.acquire() as conn, conn.transaction():
            for rec in receipts:
                exists = await conn.fetchval(
                    "SELECT 1 FROM api.outside_receipts WHERE being = $1 AND kind = $2 AND matrix_event_id = $3 AND COALESCE(operation_id, '') = COALESCE($4, '')",
                    rec["being"], rec["kind"], rec["matrix_event_id"], rec.get("operation_id"),
                )
                if not exists:
                    await conn.execute(
                        "INSERT INTO api.outside_receipts(being, kind, operation_id, payload_json, matrix_event_id) "
                        "VALUES ($1, $2, $3, $4::jsonb, $5)",
                        rec["being"], rec["kind"], rec.get("operation_id"),
                        json.dumps(rec["payload_json"]), rec["matrix_event_id"],
                    )
                    restored["outside_receipts"] += 1

            for gr in grants:
                exists = await conn.fetchval(
                    "SELECT 1 FROM api.outside_standing_grants WHERE being = $1 AND action = $2 AND granted_by = $3 AND reason = $4",
                    gr["being"], gr["action"], gr["granted_by"], gr.get("reason", ""),
                )
                if not exists:
                    revoked = datetime.fromisoformat(gr["revoked_at"]) if gr.get("revoked_at") else None
                    await conn.execute(
                        "INSERT INTO api.outside_standing_grants(being, action, argument_constraints_json, granted_by, reason, revoked_at) "
                        "VALUES ($1, $2, $3::jsonb, $4, $5, $6)",
                        gr["being"], gr["action"], json.dumps(gr.get("argument_constraints_json") or {}),
                        gr["granted_by"], gr.get("reason", ""), revoked,
                    )
                    restored["standing_grants"] += 1

            for ov in overrides:
                rep = json.dumps(ov["replacement_json"]) if ov.get("replacement_json") is not None else None
                await conn.execute(
                    "INSERT INTO api.owner_memory_overrides(kind, item_id, action, replacement_json, reason, actor) "
                    "VALUES ($1, $2, $3, $4::jsonb, $5, $6) "
                    "ON CONFLICT (kind, item_id) DO UPDATE SET action = EXCLUDED.action, replacement_json = EXCLUDED.replacement_json, "
                    "reason = EXCLUDED.reason, actor = EXCLUDED.actor, created_at = clock_timestamp()",
                    ov["kind"], ov["item_id"], ov["action"], rep, ov["reason"], ov.get("actor", actor),
                )
                restored["memory_overrides"] += 1

            await conn.execute(
                "INSERT INTO api.owner_audit(action, actor, reason, details_json) VALUES ('import_kit', $1, $2, $3::jsonb)",
                actor, reason, json.dumps({"verified_disclosures": verified_count, "restored": restored}),
            )

        event("owner-import-kit", status=200, actor=actor)
        return {
            "imported": True,
            "verified_disclosures": verified_count,
            "restored": restored,
        }
