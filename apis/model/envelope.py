"""The installation envelope (#96): one open budget every funded attempt also draws on (011_envelopes.sql).

Lock order everywhere: the allowance chain (allowances._lock_chain), then the envelope. Each charge happens in the
caller's transaction, so an attempt and its envelope count commit or roll back together.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional


from apis.model.allowances import Refused  # one refusal type: callers already answer it as an allowance refusal


def spent(row) -> Decimal:
    return row["reserved_usd"] + row["settled_usd"] + row["unknown_usd"]


async def _open_locked(conn):
    row = await conn.fetchrow("SELECT *, clock_timestamp() AS now FROM models.envelopes WHERE state = 'open' "
                              "FOR UPDATE")
    if row is None:
        raise Refused("no installation envelope is open; funded calls need one from the owner")
    if row["now"] >= row["ends_at"]:
        raise Refused(f"installation envelope {row['id']} ended at {row['ends_at'].isoformat()}")
    if row["now"] < row["starts_at"]:
        raise Refused(f"installation envelope {row['id']} starts at {row['starts_at'].isoformat()}")
    return row


async def charge(conn, *, usd: Decimal = Decimal(0), attempt: bool = False, tool: bool = False) -> int:
    """Counts one attempt and/or tool execution and reserves `usd` against the open envelope, or raises Refused
    naming the limit. Call inside the transaction that records the attempt, after locking its allowance chain."""
    row = await _open_locked(conn)
    if attempt and row["attempts"] >= row["max_attempts"]:
        raise Refused(f"installation envelope {row['id']} has used its {row['max_attempts']} provider attempts")
    if tool and row["tool_executions"] >= row["max_tool_executions"]:
        raise Refused(f"installation envelope {row['id']} has used its {row['max_tool_executions']} tool executions")
    if spent(row) + usd > row["max_usd"]:
        raise Refused(f"installation envelope {row['id']} has ${row['max_usd'] - spent(row)} left; this attempt "
                      f"could cost up to ${usd}")
    await conn.execute("UPDATE models.envelopes SET reserved_usd = reserved_usd + $2, attempts = attempts + $3, "
                       "tool_executions = tool_executions + $4 WHERE id = $1", row["id"], usd, int(attempt), int(tool))
    return row["id"]


async def close(conn, envelope_id: Optional[int], bound: Decimal, state: str, cost: Optional[Decimal]) -> None:
    """A reservation closed: its bound leaves reserved, and a settled cost or an unknown bound stays spent. The
    attempt stays counted whatever the outcome. Charges made before envelopes existed carry no envelope."""
    if envelope_id is None:
        return
    column = {"settled": "settled_usd", "unknown": "unknown_usd"}.get(state)
    amount = cost if state == "settled" else bound
    await conn.execute("UPDATE models.envelopes SET reserved_usd = reserved_usd - $2"
                       + (f", {column} = {column} + $3" if column else "") + " WHERE id = $1",
                       envelope_id, bound, *([amount] if column else []))


async def open_envelope(conn, *, max_usd, max_attempts: int, max_tool_executions: int, minutes: int, set_by: str,
                        reason: str) -> dict:
    """Owner tooling (zaum_models) opens the installation's envelope, from now for `minutes`. One is open at a time;
    an open one must be stopped first."""
    for name, value in (("set_by", set_by), ("reason", reason)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"an envelope names its {name}")
    if type(minutes) is not int or minutes < 1:
        raise ValueError("an envelope lasts a whole number of minutes, at least one")
    if await conn.fetchval("SELECT 1 FROM models.envelopes WHERE state = 'open'"):
        raise Refused("an installation envelope is already open; stop it first")
    return dict(await conn.fetchrow(
        "INSERT INTO models.envelopes (max_usd, max_attempts, max_tool_executions, ends_at, set_by, reason) "
        "VALUES ($1, $2, $3, clock_timestamp() + make_interval(mins => $4), $5, $6) RETURNING *",
        Decimal(str(max_usd)), max_attempts, max_tool_executions, minutes, set_by, reason))


async def stop(conn, *, operation: str, actor: str, surface: str, reason: str) -> dict:
    """The owner stops the open envelope; every later funded call is refused. The same command again returns the
    stopped envelope; a changed command under the same operation is refused."""
    for name, value in (("operation", operation), ("actor", actor), ("surface", surface), ("reason", reason)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"a stop names its {name}")
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('models.envelope_stop'))")
        saved = await conn.fetchrow("SELECT * FROM models.envelopes WHERE stop_operation = $1", operation)
        if saved is not None:
            if (saved["stopped_by"], saved["stop_surface"], saved["stop_reason"]) != (actor, surface, reason):
                raise Refused(f"operation {operation} already stopped the envelope with a different command")
            return {**dict(saved), "replayed": True}
        row = await conn.fetchrow("SELECT id FROM models.envelopes WHERE state = 'open' FOR UPDATE")
        if row is None:
            raise Refused("no installation envelope is open")
        return dict(await conn.fetchrow(
            "UPDATE models.envelopes SET state = 'stopped', stop_operation = $2, stopped_by = $3, stop_surface = $4, "
            "stop_reason = $5, stopped_at = clock_timestamp() WHERE id = $1 RETURNING *",
            row["id"], operation, actor, surface, reason))


async def inspect(conn) -> dict:
    """The open envelope, or the latest one, with what is left: for the owner and the agent, without a paid call."""
    row = await conn.fetchrow("SELECT *, clock_timestamp() AS now FROM models.envelopes "
                              "ORDER BY (state = 'open') DESC, id DESC LIMIT 1")
    if row is None:
        return {"envelope": None}
    view = {k: (v.isoformat() if hasattr(v, "isoformat") else str(v) if isinstance(v, Decimal) else v)
            for k, v in dict(row).items() if k != "now"}
    view.update(spend_usd=str(spent(row)), spend_basis="settled+reserved+unknown", left_usd=str(row["max_usd"] - spent(row)), left_attempts=row["max_attempts"] - row["attempts"],
                left_tool_executions=row["max_tool_executions"] - row["tool_executions"],
                ended=row["now"] >= row["ends_at"])
    return {"envelope": view}
