"""Single-writer Witness daemon: commits new receipts and durable state on a fixed tick."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import asyncpg
import httpx

from .device import verify_device_observation
from .ots import DEFAULT_CALENDARS, submit_commit, upgrade_pending_proofs
from .store import WitnessStore, atomic_write

log = logging.getLogger("zaum.witness")

# Rows read per query while looking for enough verifiable observations to fill one tick.
SOMA_PAGE_ROWS = 256


async def collect_pending_records(pool: asyncpg.Pool, last_receipt_id: int) -> tuple[list[dict[str, Any]], int]:
    async with pool.acquire() as conn:
        receipts = await conn.fetch(
            "SELECT receipt_id, being, kind, operation_id, payload_json, matrix_event_id, created_at "
            "FROM api.outside_receipts WHERE receipt_id > $1 ORDER BY receipt_id ASC",
            last_receipt_id,
        )
    records: list[dict[str, Any]] = []
    max_id = last_receipt_id
    for r in receipts:
        max_id = max(max_id, r["receipt_id"])
        payload = json.loads(r["payload_json"]) if isinstance(r["payload_json"], str) else r["payload_json"]
        records.append({
            "kind": "outside_receipt",
            "id": str(r["receipt_id"]),
            "body": {
                "being": r["being"],
                "receipt_kind": r["kind"],
                "operation_id": r["operation_id"],
                "matrix_event_id": r["matrix_event_id"],
                "payload": payload,
                "created_at": r["created_at"].isoformat(),
            },
        })
    return records, max_id


async def collect_unanchored_soma(
    pool: asyncpg.Pool, limit: int
) -> list[tuple[datetime, dict[str, Any]]]:
    """Return up to `limit` observations that no commit holds yet, oldest first, each with its arrival time.

    The record matches the one `api.soma` commits. Postgres `jsonb` does not keep every JSON number as
    written (it drops the sign of -0.0), so each row is checked against its device signature first. A row
    that fails is logged and left unanchored: a commit of it could never be verified.
    """
    found: list[tuple[datetime, dict[str, Any]]] = []
    after = -1
    async with pool.acquire() as conn:
        while len(found) < limit:
            rows = await conn.fetch(
                "SELECT obs_id, observation_hash, device_pubkey_pem, device_signature_b64, payload_json, created_at "
                "FROM api.soma_observations WHERE witness_commit_hash IS NULL AND obs_id > $1 "
                f"ORDER BY obs_id ASC LIMIT {SOMA_PAGE_ROWS}",
                after,
            )
            for r in rows:
                after = r["obs_id"]
                payload = json.loads(r["payload_json"]) if isinstance(r["payload_json"], str) else r["payload_json"]
                body = {
                    "device_pubkey_pem": r["device_pubkey_pem"],
                    "observation": payload,
                    "observation_hash": r["observation_hash"],
                    "device_signature_b64": r["device_signature_b64"],
                }
                try:
                    verify_device_observation(body)
                except ValueError as exc:
                    log.error("soma observation obs_id=%s stays unanchored: %s", r["obs_id"], exc)
                    continue
                found.append((r["created_at"], {"kind": "soma_observation", "id": r["observation_hash"], "body": body}))
                if len(found) == limit:
                    break
            if len(rows) < SOMA_PAGE_ROWS:
                break
    return found


async def mark_soma_anchored(pool: asyncpg.Pool, anchored: dict[str, str]) -> None:
    """Write each observation's commit hash back to Postgres. `anchored` maps observation hash to commit hash."""
    if not anchored:
        return
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE api.soma_observations AS o SET witness_commit_hash = a.commit_hash "
            "FROM unnest($1::text[], $2::text[]) AS a(observation_hash, commit_hash) "
            "WHERE o.observation_hash = a.observation_hash AND o.witness_commit_hash IS NULL",
            list(anchored),
            list(anchored.values()),
        )


async def upgrade_tick(
    store: WitnessStore,
    *,
    timeout_s: float = 10.0,
    transport: httpx.BaseTransport | None = None,
    btc_headers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Opportunistically poll and upgrade pending OTS proofs in a background thread."""
    if not store.pending_ots_commits():
        return {
            "checked": 0,
            "upgraded": 0,
            "still_pending": 0,
            "already_confirmed": sum(len(v) for v in store.load_ots_proofs().values()),
            "commits_updated": [],
        }
    return await asyncio.to_thread(
        upgrade_pending_proofs,
        store,
        timeout_s=timeout_s,
        transport=transport,
        btc_headers=btc_headers,
    )


async def tick_once(
    pool: asyncpg.Pool,
    store: WitnessStore,
    *,
    btc_hash_fn: Callable[[], str | None] | None = None,
    ots_calendars: tuple[str, ...] | None = None,
    upgrade_pending: bool = True,
    ots_timeout_s: float = 10.0,
    ots_transport: httpx.BaseTransport | None = None,
    btc_headers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    cursor_path = store.root / "cursor.json"
    cursor = json.loads(cursor_path.read_text(encoding="utf-8")) if cursor_path.is_file() else {"last_receipt_id": 0, "overflow": []}
    new_records, max_id = await collect_pending_records(pool, cursor["last_receipt_id"])
    soma = await collect_unanchored_soma(pool, store.slots_per_tick)

    # A crash between a commit and its write-back leaves rows that are committed but still read as unanchored.
    recovered = {r["id"]: c for _, r in soma if (c := store.chained_commit_for(r["kind"], r["id"])) is not None}
    await mark_soma_anchored(pool, recovered)

    # Oldest first across both sources, so a backlog of one cannot hold back the other.
    receipts = list(cursor.get("overflow", [])) + new_records
    timed = [(datetime.fromisoformat(r["body"]["created_at"]), r) for r in receipts]
    timed += [item for item in soma if item[1]["id"] not in recovered]
    queue = [record for _, record in sorted(timed, key=lambda item: item[0])]
    prev_btc = btc_hash_fn() if btc_hash_fn is not None else None
    commit, remaining = store.commit_tick(queue, prev_btc_hash=prev_btc)

    # Save progress before anything that can fail, so a calendar outage does not commit these receipts
    # again. Observations left over stay unanchored in Postgres and are read again on the next tick.
    overflow = [r for r in remaining if r["kind"] != "soma_observation"]
    atomic_write(cursor_path, json.dumps({"last_receipt_id": max_id, "overflow": overflow}).encode("utf-8"))
    committed = queue[:len(queue) - len(remaining)]
    await mark_soma_anchored(
        pool, {r["id"]: commit["commit_hash"] for r in committed if r["kind"] == "soma_observation"}
    )
    if ots_calendars:
        proofs = await asyncio.to_thread(
            submit_commit,
            commit["commit_hash"],
            ots_calendars,
            timeout_s=ots_timeout_s,
            transport=ots_transport,
        )
        store.save_ots_proofs(commit["commit_hash"], proofs)

    # Opportunistically upgrade pending OTS proofs without blocking or failing the commit tick
    if upgrade_pending and store.pending_ots_commits():
        try:
            summary = await upgrade_tick(
                store,
                timeout_s=ots_timeout_s,
                transport=ots_transport,
                btc_headers=btc_headers,
            )
            if summary["upgraded"]:
                log.info(
                    "witness ots upgraded=%s still_pending=%s",
                    summary["upgraded"],
                    summary["still_pending"],
                )
        except Exception as exc:
            log.warning("witness ots upgrade tick failed (non-fatal): %s", exc)

    return commit


async def run_daemon() -> None:
    dsn = os.environ["ZAUM_MODELS_DSN"]
    root = Path(os.environ.get("ZAUM_WITNESS_DIR", "/var/lib/zaum/witness"))
    tick_s = float(os.environ.get("ZAUM_WITNESS_TICK_S", "600"))
    slots = int(os.environ.get("ZAUM_WITNESS_SLOTS", "16"))
    calendars_env = os.environ.get("ZAUM_OTS_CALENDARS", "").strip()
    calendars = tuple(c.strip() for c in calendars_env.split(",") if c.strip()) if calendars_env else None
    upgrade_pending = os.environ.get("ZAUM_OTS_UPGRADE_PENDING", "1").strip().lower() not in ("0", "false", "no")
    store = WitnessStore(root, slots_per_tick=slots)
    async with asyncpg.create_pool(dsn, min_size=1, max_size=2) as pool:
        log.info("witness daemon started at %s (tick=%ss, slots=%s)", root, tick_s, slots)
        while True:
            try:
                commit = await tick_once(
                    pool,
                    store,
                    ots_calendars=calendars,
                    upgrade_pending=upgrade_pending,
                )
                log.info("witness tick seq=%s hash=%s", commit["commit_body"]["seq"], commit["commit_hash"][:12])
            except Exception as exc:
                log.error("witness tick failed: %s", exc)
            await asyncio.sleep(tick_s)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(run_daemon())
