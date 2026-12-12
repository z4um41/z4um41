"""The owner's view and recovery of stopped work in a being's store (#97), over a connection as <being>_owner.

inspect lists a side's work that stopped on its allowance or on context fit, each with its latest stop's
fingerprint (the same one being.owner_recover checks) and any earlier recoveries. reopen calls
being.owner_recover, which puts that same work back to retrying with an immutable receipt, or refuses.
"""
from __future__ import annotations

import json

INSPECT_SQL = """
SELECT w.id, w.side, w.state, w.attempt, w.created_at, w.finished_at, w.error, s.kind AS stop_kind,
       s.sha256 AS stop_sha256, s.step AS stop_step, s.place AS stop_position,
       COALESCE((SELECT jsonb_agg(jsonb_build_object('receipt', r.id, 'operation', r.operation, 'stop_sha256',
                  r.stop_sha256, 'actor', r.actor, 'at', r.at) ORDER BY r.id)
                 FROM being.work_recoveries r WHERE r.work_id = w.id), '[]'::jsonb) AS recoveries
FROM being.work w, LATERAL being.latest_stop(w.steps) s
WHERE w.side = $1 AND w.state = 'failed'
ORDER BY w.id DESC LIMIT $2"""


async def inspect(conn, side: str, limit: int = 20) -> list[dict]:
    if side not in ("inside", "outside"):
        raise ValueError("side is inside or outside")
    rows = await conn.fetch(INSPECT_SQL, side, limit)
    return [{"work": r["id"], "side": r["side"], "state": r["state"], "attempt": r["attempt"],
             "created_at": r["created_at"].isoformat(), "finished_at": r["finished_at"].isoformat(),
             "error": r["error"], "stop_kind": r["stop_kind"], "stop_sha256": r["stop_sha256"],
             "stop_position": r["stop_position"],
             "stop": json.loads(r["stop_step"]), "recoveries": json.loads(r["recoveries"])} for r in rows]


async def reopen(conn, *, work: int, side: str, stop_sha256: str, operation: str, actor: str, surface: str,
                 reason: str) -> dict:
    row = await conn.fetchrow("SELECT * FROM being.owner_recover($1, $2, $3, $4, $5, $6, $7)",
                              work, side, stop_sha256, operation, actor, surface, reason)
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(row).items()}
