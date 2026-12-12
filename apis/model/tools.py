"""Admission of specialty tool calls under a side's standing allowance and the open envelope (#96).

admit reserves, before anything runs, a duration and (for a priced kind) a USD bound; start claims that admission
for exactly one execution; finish records a known outcome, or leaves an uncertain one counted. The caller's
operation key makes admit idempotent: the same operation with the same request returns the same admission, a
changed request under it is refused. Limits per kind come from the standing allowance's tool_limits; a kind it
doesn't name is refused.
"""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, ROUND_HALF_EVEN
from typing import Optional

from apis.model import allowances as al

KINDS = ("web_search", "read_page", "search_images", "sqlite_query", "receiver_read", "archive", "embedding", "lifecycle_read",
         "lifecycle_propose")
OPERATION = re.compile(r"[A-Za-z0-9._:-]{1,200}")
MIN_SECONDS = Decimal(1)

USAGE_SQL = """
SELECT
  count(*) FILTER (WHERE state IN ('admitted', 'started', 'uncertain') OR finished_at > $3::timestamptz - interval '1 hour')
    AS calls,
  COALESCE(sum(CASE WHEN state IN ('admitted', 'started', 'uncertain') THEN reserved_seconds
                    -- A reconciled call counts its whole reservation once, however long it waited for the owner.
                    WHEN state = 'reconciled' THEN reserved_seconds
                    ELSE GREATEST(0, EXTRACT(EPOCH FROM (finished_at - GREATEST(COALESCE(started_at, admitted_at),
                                                                                 $3::timestamptz - interval '1 hour'))))
               END), 0) AS seconds,
  count(*) FILTER (WHERE state IN ('started', 'uncertain')) AS outstanding
FROM models.tool_admissions
WHERE standing_id = $1 AND kind = $2
  AND (state IN ('admitted', 'started', 'uncertain') OR finished_at > $3::timestamptz - interval '1 hour')"""


def limits_for(standing, kind: str) -> dict:
    """The standing allowance's limits for one kind, validated; Refused when it names none."""
    limits = standing["tool_limits"]
    limits = json.loads(limits) if isinstance(limits, str) else limits
    entry = (limits or {}).get(kind)
    if entry is None:
        raise al.Refused(f"allowance {standing['id']} sets no limits for {kind} tool calls; the owner sets them")
    if (not isinstance(entry, dict) or set(entry) - {"calls_per_hour", "seconds_per_hour", "usd_per_call"}
            or any(type(entry.get(k)) is not int or entry[k] < 0 for k in ("calls_per_hour", "seconds_per_hour"))):
        raise al.Refused(f"allowance {standing['id']}'s {kind} limits are malformed")
    return entry


async def usage(conn, standing, kind: str, now) -> dict:
    entry = limits_for(standing, kind)
    used = await conn.fetchrow(USAGE_SQL, standing["id"], kind, now)
    return {"calls_per_hour": entry["calls_per_hour"], "seconds_per_hour": entry["seconds_per_hour"],
            "usd_per_call": entry.get("usd_per_call"), "used_calls": used["calls"],
            "used_seconds": str(Decimal(used["seconds"]).quantize(Decimal("0.001"))),
            "outstanding_calls": used["outstanding"],
            "remaining_calls": max(0, entry["calls_per_hour"] - used["calls"]),
            "remaining_seconds": str(max(Decimal(0), entry["seconds_per_hour"] - Decimal(used["seconds"])).quantize(
                Decimal("0.001")))}


def fingerprint(kind, longest_s, request_ref) -> str:
    # The third slot held a request allowance id before envelope-only funding; it stays null so an admission made
    # under the standing allowance before that change replays with the same fingerprint.
    return hashlib.sha256(json.dumps([kind, str(longest_s), None, request_ref]).encode()).hexdigest()


def _same_request(existing, request: str, kind, longest_s, request_ref) -> bool:
    """Whether a stored admission is this request. An admission made under a request allowance before
    envelope-only funding fingerprinted that allowance's id in place of the null; it is the same request when that
    legacy fingerprint, with its own stored allowance id and this request_ref, matches exactly. A match only returns
    the stored receipt: it admits, reserves and charges nothing new, and the old allowance limits nothing."""
    if existing["request_sha256"] == request:
        return True
    return (request_ref is not None and existing["allowance_id"] != existing["standing_id"]
            and existing["request_sha256"] == hashlib.sha256(json.dumps(
                [kind, str(longest_s), existing["allowance_id"], request_ref]).encode()).hexdigest())


async def admit(conn, *, being: str, side: str, kind: str, longest_s, operation: str,
                work_ref: Optional[str] = None, request_ref: Optional[str] = None) -> dict:
    """Admits one call under the side's standing allowance (its ledger, owner stop and hourly limits per kind); a
    priced kind's USD bound is reserved against the open envelope. The admission names its work item and the inside
    request that caused it, for attribution only."""
    named = al.attribution(side, work_ref, request_ref)
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {list(KINDS)}")
    if not isinstance(operation, str) or not OPERATION.fullmatch(operation):
        raise ValueError("operation is the caller's stable key for this call: 1 to 200 of A-Z a-z 0-9 . _ : -")
    if type(longest_s) not in (int, float) or not 0 < longest_s <= 86_400:
        raise ValueError("longest_s must be a positive number of seconds, at most a day")
    request = fingerprint(kind, longest_s, request_ref)
    # A retry of an operation already admitted gets its receipt back even if its allowance has since expired or
    # stopped (it was admitted while live); start, not admit, decides whether it may still run.
    existing = await conn.fetchrow("SELECT * FROM models.tool_admissions WHERE being = $1 AND side = $2 "
                                   "AND operation = $3", being, side, operation)
    if existing is not None:
        if not _same_request(existing, request, kind, longest_s, request_ref):
            raise al.Refused(f"operation {operation} was admitted for a different tool request")
        return _view(existing, replayed=True)
    async with conn.transaction():
        aid = await al.resolve(conn, being, side)
        chain = await al._lock_chain(conn, aid)
        # Lock first, then look for the operation: a concurrent retry waits here and gets the same admission.
        existing = await conn.fetchrow("SELECT * FROM models.tool_admissions WHERE being = $1 AND side = $2 "
                                       "AND operation = $3", being, side, operation)
        if existing is not None:
            if not _same_request(existing, request, kind, longest_s, request_ref):
                raise al.Refused(f"operation {operation} was admitted for a different tool request")
            return _view(existing, replayed=True)
        now = await conn.fetchval("SELECT clock_timestamp()")
        al._check_live(chain, now)
        standing = chain[-1]
        used = await usage(conn, standing, kind, now)
        if used["remaining_calls"] <= 0:
            raise al.Refused(f"allowance {standing['id']} has used its {used['calls_per_hour']} {kind} calls this hour")
        left = Decimal(used["remaining_seconds"])
        if left < MIN_SECONDS:
            raise al.Refused(f"allowance {standing['id']} has used {used['used_seconds']} of its "
                             f"{used['seconds_per_hour']} {kind} seconds this hour")
        seconds = min(Decimal(str(longest_s)), left).quantize(Decimal("0.001"), rounding=ROUND_HALF_EVEN)
        from apis.model import envelope
        envelope_id = await envelope.charge(conn, tool=True)
        reservation = None
        price = used["usd_per_call"]
        if price is not None:
            bound = al.up(Decimal(str(price)))
            reservation = await al.reserve(conn, aid, {"route": f"tool/{kind}/call", "bound_usd": str(bound),
                                                       "estimate_usd": str(bound), "kind": kind}, attempt=False)
        row = await conn.fetchrow(
            "INSERT INTO models.tool_admissions (being, side, operation, request_sha256, kind, allowance_id, "
            "standing_id, reserved_seconds, reservation_id, envelope_id, work_ref, request_ref) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) RETURNING *", being, side, operation, request, kind, aid,
            standing["id"], seconds, reservation, envelope_id, named["work_ref"], named["request_ref"])
    return _view(row, replayed=False)


async def _locked(conn, being: str, side: str, admission_id: int):
    """Locks in the one order every caller uses: the allowance chain first, then the admission row."""
    peek = await conn.fetchrow("SELECT allowance_id FROM models.tool_admissions WHERE id = $1 AND being = $2 "
                               "AND side = $3", admission_id, being, side)
    if peek is None:
        raise al.Refused(f"admission {admission_id} is not a call of this side")
    chain = await al._lock_chain(conn, peek["allowance_id"])
    row = await conn.fetchrow("SELECT * FROM models.tool_admissions WHERE id = $1 FOR UPDATE", admission_id)
    return chain, row


async def start(conn, *, being: str, side: str, admission_id: int) -> dict:
    """Claims the admission for its one execution, if no owner stop holds its side now. A second start, or a start
    after finishing, is refused."""
    async with conn.transaction():
        chain, row = await _locked(conn, being, side, admission_id)
        if row["state"] != "admitted":
            raise al.Refused(f"admission {admission_id} was already started; it authorizes one call")
        al._check_live(chain, await conn.fetchval("SELECT clock_timestamp()"))
        row = await conn.fetchrow("UPDATE models.tool_admissions SET state = 'started', started_at = clock_timestamp() "
                                  "WHERE id = $1 RETURNING *", admission_id)
    return _view(row, replayed=False)


async def finish(conn, *, being: str, side: str, admission_id: int, outcome: str, usd=None) -> dict:
    """known: the call is over, its seconds and (priced kinds) its cost are recorded; usd None means its cost is
    unknown. uncertain: it may still be running; it stays counted with its whole reservation until the owner
    reconciles it, and takes no cost. The same settlement again returns it; a different one is refused."""
    if outcome not in ("known", "uncertain"):
        raise ValueError("outcome is known or uncertain")
    cost = None if usd is None else al.up(Decimal(str(usd)))
    if cost is not None and (not cost.is_finite() or cost < 0):
        raise ValueError("usd must be a finite nonnegative amount")
    if outcome == "uncertain" and cost is not None:
        raise ValueError("an uncertain outcome has no cost")
    async with conn.transaction():
        _, row = await _locked(conn, being, side, admission_id)
        if row["state"] == "reconciled":
            # The owner's reconciliation answers every later settlement attempt; the runtime reads its receipt
            # through status. Nothing is re-settled.
            return _view(row, replayed=True)
        if row["settle_outcome"] is not None:
            if (row["settle_outcome"], row["settle_usd"]) == (outcome, cost):
                return _view(row, replayed=True)   # the same settlement again, after a lost acknowledgement
            raise al.Refused(f"admission {admission_id} was already settled as {row['settle_outcome']}"
                             f"{'' if row['settle_usd'] is None else ' at $' + str(row['settle_usd'])}")
        if row["state"] != "started":
            raise al.Refused(f"admission {admission_id} is {row['state']}; it can't be settled")
        if row["reservation_id"] is not None:
            if outcome == "known" and cost is not None:
                await al.settle(conn, row["reservation_id"], cost)
            else:
                await al.unknown(conn, row["reservation_id"])  # uncertain, or priced with no cost: bound stays spent
        if outcome == "uncertain":
            row = await conn.fetchrow("UPDATE models.tool_admissions SET state = 'uncertain', settle_outcome = $2 "
                                      "WHERE id = $1 RETURNING *", admission_id, outcome)
        else:
            row = await conn.fetchrow("UPDATE models.tool_admissions SET state = 'finished', finished_at = "
                                      "clock_timestamp(), seconds = EXTRACT(EPOCH FROM (clock_timestamp() - started_at)), "
                                      "settle_outcome = $2, settle_usd = $3 WHERE id = $1 RETURNING *",
                                      admission_id, outcome, cost)
    return _view(row, replayed=False)


async def reconcile(conn, *, being: str, side: str, admission_id: int, resolution: str, operation: str,
                    actor: str, surface: str, reason: str, usd=None) -> dict:
    """The owner settles an admission whose outcome the runtime can't establish, after checking what happened:
    an uncertain call, a started one whose acknowledgement or saved outcome was lost, or an admitted one that never
    started (which can only be 'lost'). 'known': it completed (with its cost if known). 'lost': it took no effect.
    Owner tooling only (zaum_models). Capacity is released at the whole reservation; a priced bound is settled only
    at a stated known cost, otherwise kept as unknown. The same command again returns the same receipt; any change
    under the same operation is refused. Nothing here re-executes or fabricates the call's output."""
    if resolution not in ("known", "lost"):
        raise ValueError("resolution is known or lost")
    cost = None if usd is None else al.up(Decimal(str(usd)))
    if resolution == "lost" and cost is not None:
        raise ValueError("a lost call has no cost")
    for name, value in (("operation", operation), ("actor", actor), ("surface", surface), ("reason", reason)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"a reconciliation names its {name}")
    async with conn.transaction():
        _, row = await _locked(conn, being, side, admission_id)
        saved = await conn.fetchrow("SELECT * FROM models.tool_reconciliations WHERE operation = $1", operation)
        if saved is not None:
            if (saved["admission_id"], saved["resolution"], saved["usd"], saved["actor"], saved["surface"],
                    saved["reason"]) != (admission_id, resolution, cost, actor, surface, reason):
                raise al.Refused(f"operation {operation} was already used for a different reconciliation")
            return {**dict(saved), "replayed": True}
        if row["state"] not in ("admitted", "started", "uncertain"):
            raise al.Refused(f"admission {admission_id} is {row['state']}; it has a known outcome already")
        if row["state"] == "admitted" and resolution != "lost":
            raise al.Refused(f"admission {admission_id} never started; it can only be reconciled as lost")
        receipt = await conn.fetchrow(
            "INSERT INTO models.tool_reconciliations (admission_id, operation, resolution, usd, actor, surface, reason) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING *", admission_id, operation, resolution, cost, actor,
            surface, reason)
        reservation = row["reservation_id"]
        if reservation is not None and await conn.fetchval("SELECT state FROM models.reservations WHERE id = $1",
                                                           reservation) == "reserved":
            if resolution == "known" and cost is not None:
                await al.settle(conn, reservation, cost)
            else:
                await al.unknown(conn, reservation)  # the owner's word alone refunds nothing
        await conn.execute(
            "UPDATE models.tool_admissions SET state = 'reconciled', started_at = COALESCE(started_at, admitted_at), "
            "finished_at = clock_timestamp(), seconds = reserved_seconds, "
            "settle_outcome = COALESCE(settle_outcome, 'uncertain') WHERE id = $1", admission_id)
    return {**dict(receipt), "replayed": False}


async def status(conn, *, being: str, side: str, admission_id: int) -> dict:
    """One admission of the caller's side as the server holds it, with the owner's reconciliation receipt when
    there is one: the only authority a runtime uses to resume after an outcome it couldn't establish."""
    row = await conn.fetchrow("SELECT * FROM models.tool_admissions WHERE id = $1 AND being = $2 AND side = $3",
                              admission_id, being, side)
    if row is None:
        raise al.Refused(f"admission {admission_id} is not a call of this side")
    rec = await conn.fetchrow("SELECT id, operation, resolution, usd, at FROM models.tool_reconciliations "
                              "WHERE admission_id = $1", admission_id)
    return {**_view(row, replayed=False), "operation": row["operation"],
            "reconciliation": None if rec is None else {
                "receipt": rec["id"], "operation": rec["operation"], "resolution": rec["resolution"],
                "usd": None if rec["usd"] is None else str(rec["usd"]), "at": rec["at"].isoformat()}}


async def inspect(conn, *, being: str, side: str, limit: int = 50) -> list[dict]:
    """A side's admissions that are outstanding (admitted, started) or uncertain, newest first."""
    rows = await conn.fetch("SELECT * FROM models.tool_admissions WHERE being = $1 AND side = $2 "
                            "AND state IN ('admitted', 'started', 'uncertain') ORDER BY id DESC LIMIT $3",
                            being, side, limit)
    return [{**_view(r, replayed=False), "operation": r["operation"], "admitted_at": r["admitted_at"].isoformat(),
             "started_at": r["started_at"].isoformat() if r["started_at"] else None} for r in rows]


def _view(row, replayed: bool) -> dict:
    return {"admission": row["id"], "kind": row["kind"], "state": row["state"],
            "seconds": float(row["reserved_seconds"]), "allowance": row["allowance_id"],
            "reservation": row["reservation_id"], "work_ref": row["work_ref"], "request_ref": row["request_ref"],
            "replayed": replayed}
