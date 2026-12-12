"""Single-writer Witness daemon: commits new receipts and durable state on a fixed tick."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable

import asyncpg
import httpx

from .ots import DEFAULT_CALENDARS, submit_commit, upgrade_pending_proofs
from .store import WitnessStore

log = logging.getLogger("zaum.witness")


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
    queue = list(cursor.get("overflow", [])) + new_records
    prev_btc = btc_hash_fn() if btc_hash_fn is not None else None
    commit, remaining = store.commit_tick(queue, prev_btc_hash=prev_btc)
    if ots_calendars:
        proofs = await asyncio.to_thread(
            submit_commit,
            commit["commit_hash"],
            ots_calendars,
            timeout_s=ots_timeout_s,
            transport=ots_transport,
        )
        store.save_ots_proofs(commit["commit_hash"], proofs)
    cursor_path.write_text(json.dumps({"last_receipt_id": max_id, "overflow": remaining}), encoding="utf-8")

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
