"""Reading the outside registry (internal-dialogue 3.1; apis/model/db/014_outside_registry.sql).

A host token broker knows a caller only by what the kernel tells it: the uid from SO_PEERCRED, and the systemd unit
of the caller's pid. `vouch` turns that into the registered outside and its current grants, or refuses. Nothing here
writes: the owner registers, deregisters, grants and revokes with tools/outside_registry.py.
"""
from __future__ import annotations

import json


class Unregistered(PermissionError):
    """The caller is not a registered outside on this host, unit and Unix user: it gets no token."""


async def vouch(conn, *, host: str, unit: str, unix_user: str) -> dict:
    """The registered outside running as `unix_user` in `unit` on `host`, with its unrevoked, unexpired grants."""
    row = await conn.fetchrow("SELECT * FROM models.vouchable_outsides WHERE host = $1 AND unit = $2", host, unit)
    if row is None:
        raise Unregistered(f"{unit} on {host} is not a registered outside")
    if row["unix_user"] != unix_user:
        raise Unregistered(f"{unit} on {host} is registered to run as {row['unix_user']}, not {unix_user}")
    grants = row["grants"]
    return {"outside_id": row["outside_id"], "being": row["being"], "name": row["name"], "host": row["host"],
            "unit": row["unit"], "unix_user": row["unix_user"],
            "grants": json.loads(grants) if isinstance(grants, str) else grants}


async def live_grant_ids(conn, outside_id: int):
    """The ids of the outside's grants that are unrevoked and unexpired right now, or None if the outside is not
    registered (never was, or was deregistered)."""
    row = await conn.fetchrow("SELECT grants FROM models.vouchable_outsides WHERE outside_id = $1", outside_id)
    if row is None:
        return None
    grants = json.loads(row["grants"]) if isinstance(row["grants"], str) else row["grants"]
    return {g["grant_id"] for g in grants}


class LiveGrants:
    """The registry read every token call makes: one short connection per call, so no pool outlives its event loop
    and a revocation committed before the call is always seen."""

    def __init__(self, dsn: str) -> None:
        if not isinstance(dsn, str) or not dsn:
            raise ValueError("the registry needs a DSN")
        self.dsn = dsn

    async def __call__(self, outside_id: int):
        import asyncpg
        conn = await asyncpg.connect(self.dsn)
        try:
            return await live_grant_ids(conn, outside_id)
        finally:
            await conn.close()
