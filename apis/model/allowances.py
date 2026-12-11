"""Price before funded work, and reserve it (issue #96).

Every funded model attempt is quoted before dispatch from the route's stated prices and an upper bound on its
tokens, reserved against the open installation envelope, then settled to its measured usage at the quoted prices.
The envelope is the only funding limit (openspec/changes/envelope-only-funding): when it cannot cover the next
reservation, or none is open, the attempt is refused and no provider call is made. The side's standing allowance is
the ledger the attempt is recorded under (being and side) and carries the owner's per-side stop and the hourly
owned-route and tool limits; its budget never caps spending. Pure accounting over asyncpg connections; the chat
handler calls it around each attempt.

Prices: for an unpinned route, the catalog can list several active rows (one per serving provider); the router picks
one, so the quote uses the highest input and output prices among them, an upper bound. A `:provider` route looks up
the unsuffixed model id and only that serving provider's active rows. Both quotes name the rows and their update time.
A route with no complete price is refused as unpriced, never free.

Bound: a serving provider can't bill more input plus output tokens, reasoning included, than its context window,
so an attempt's hard upper bound is the largest context_length among the route's active catalog rows times the
higher of the route's input and output prices. It needs no tokenizer and no claim about max_tokens or templates.
A route with any row lacking a context length has no bound and is refused. The bound is only held while the
attempt runs; what is charged is the measured usage. The estimate shown beside it (4 bytes of the whole
serialized request per input token, plus max_tokens of output) is for reading, never for enforcement.
Non-text input (images, audio) is refused.

Usage cost is measured usage times the quoted (highest) prices: a conservative envelope, not the router's
invoice. A response without valid usage keeps its whole bound counted as unknown. Amounts round up to the
micro-dollar, so a positive charge never rounds to zero.
"""
from __future__ import annotations

import json
import math
import re
from decimal import ROUND_CEILING, ROUND_HALF_EVEN, Decimal
from typing import Optional

PRICE_SQL = ("SELECT id, serving_provider, input_cost_per_1m, output_cost_per_1m, context_length, last_updated "
             "FROM model_catalog.model_pricing_compat "
             "WHERE is_active AND inference_provider = $1 AND model_provider = $2 AND model = $3")
PINNED_PRICE_SQL = PRICE_SQL + " AND serving_provider = $4"
BYTES_PER_TOKEN_ESTIMATE = 4
MILLION = Decimal(1_000_000)
MICRO = Decimal("0.000001")


def up(amount: Decimal) -> Decimal:
    """Rounded up to the micro-dollar: a positive charge never becomes zero."""
    return amount.quantize(MICRO, rounding=ROUND_CEILING)


class Refused(Exception):
    """No reservation: the envelope can't cover the attempt or none is open, the side's allowance is stopped or
    missing, an hourly owned-route or tool limit is used up, or the route is unpriced."""


def input_estimate(payload: dict) -> int:
    """An estimate of a request's input tokens, from the whole serialized request (every field sent), for reading
    only. Raises Refused for non-text content."""
    for m in payload.get("messages") or []:
        content = m.get("content") if isinstance(m, dict) else None
        if isinstance(content, list) and any(not (isinstance(p, dict) and p.get("type") == "text") for p in content):
            raise Refused("non-text input has no accounting rule here; a funded call with it is refused")
    return math.ceil(len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) / BYTES_PER_TOKEN_ESTIMATE)


def usage_cost(usage, q: dict) -> Optional[Decimal]:
    """Measured usage at the quoted prices, rounded up; None when usage is missing or invalid (then the whole
    bound stays counted as unknown)."""
    if not isinstance(usage, dict):
        return None
    n_in, n_out = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if any(type(n) is not int or n < 0 for n in (n_in, n_out)):
        return None
    return up((Decimal(n_in) * Decimal(q["input_price_per_1m"])
               + Decimal(n_out) * Decimal(q["output_price_per_1m"])) / MILLION)


def quote_from_rows(route: str, rows: list, payload: dict) -> dict:
    """The price of one attempt, before it is made. Raises Refused when the route has no complete price or no
    context length on some row (then nothing bounds it)."""
    max_out = payload.get("max_tokens")
    if type(max_out) is not int or max_out <= 0:
        raise Refused("a funded call must state max_tokens, the output it expects")
    if not rows or any(r["input_cost_per_1m"] is None or r["output_cost_per_1m"] is None for r in rows):
        raise Refused(f"route {route} has no complete price in the catalog; unpriced work is not free")
    missing = sorted(r["serving_provider"] or str(r["id"]) for r in rows if not r.get("context_length"))
    if missing:
        raise Refused(f"route {route} has no context length in the catalog for {', '.join(missing)}; "
                      "nothing bounds what an attempt could cost")
    p_in = max(Decimal(r["input_cost_per_1m"]) for r in rows)
    p_out = max(Decimal(r["output_cost_per_1m"]) for r in rows)
    ceiling = max(int(r["context_length"]) for r in rows)
    est_in = input_estimate(payload)
    estimate = (Decimal(est_in) * p_in + Decimal(min(max_out, ceiling)) * p_out) / MILLION
    bound = Decimal(ceiling) * max(p_in, p_out) / MILLION
    return {"route": route, "input_price_per_1m": str(p_in), "output_price_per_1m": str(p_out),
            "price_rows": sorted(r["id"] for r in rows),
            "prices_updated": max(r["last_updated"] for r in rows).isoformat()
            if all(r["last_updated"] for r in rows) else None,
            "total_tokens_ceiling": ceiling, "input_tokens_estimate": est_in, "max_output_tokens": max_out,
            "estimate_usd": str(estimate.quantize(MICRO, rounding=ROUND_HALF_EVEN)),
            "bound_usd": str(up(bound)),
            "assumptions": [f"no attempt is billed for more than {ceiling} tokens, input and output together "
                            "(the largest context window among the route's serving providers)",
                            "highest input and output price among the route's active catalog rows",
                            "the bound is held only while the attempt runs; measured usage is what is charged",
                            f"estimate: {BYTES_PER_TOKEN_ESTIMATE} bytes of the request per input token plus "
                            "max_tokens of output",
                            "settled cost is measured usage at these prices, an envelope, not the invoice"],
            "is_estimate": True}


async def quote(conn, route: str, payload: dict) -> dict:
    ip, mp, m = route.split("/")
    if ip == "huggingface" and ":" in m:
        model, separator, serving_provider = m.rpartition(":")
        if not separator or not model or not serving_provider:
            raise Refused(f"route {route} has an invalid Hugging Face provider pin")
        rows = await conn.fetch(PINNED_PRICE_SQL, ip, mp, model, serving_provider)
        quote = quote_from_rows(route, [dict(r) for r in rows], payload)
        quote["pinned_provider"] = serving_provider
        quote["assumptions"].append(f"Hugging Face route pinned to {serving_provider}; no router provider fallback")
        return quote
    rows = await conn.fetch(PRICE_SQL, ip, mp, m)
    return quote_from_rows(route, [dict(r) for r in rows], payload)


async def resolve(conn, being: str, side: str) -> int:
    """The side's standing allowance: the ledger its attempts are recorded under. None existing is a refusal, not
    a default. It does not cap spending; the open envelope does."""
    found = await conn.fetchval("SELECT id FROM models.allowances WHERE being = $1 AND side = $2 "
                                "AND scope = 'standing'", being, side)
    if found is None:
        raise Refused(f"{being}'s {side} has no standing allowance; its funded calls have no ledger to be recorded under")
    return found


REF = re.compile(r"^[A-Za-z0-9._:-]{1,200}$")


def attribution(side: str, work_ref: Optional[str], request_ref: Optional[str]) -> dict:
    """What a funded attempt names besides its being and side: the work item it ran for and the inside request that
    caused it. Only an outside names an inside request, and it names it with the work item serving it. Attribution
    never authorizes or caps anything. Raises ValueError for a malformed or incomplete pair."""
    for name, value in (("work_ref", work_ref), ("request_ref", request_ref)):
        if value is not None and (not isinstance(value, str) or not REF.fullmatch(value)):
            raise ValueError(f"{name} must be a stable key: 1 to 200 of A-Z a-z 0-9 . _ : -")
    if request_ref is not None:
        if side != "outside":
            raise ValueError("only an outside names the inside request that caused its work")
        if work_ref is None:
            raise ValueError("an attempt for an inside request names the work item serving it (work_ref)")
    return {"work_ref": work_ref, "request_ref": request_ref}


def spent(row) -> Decimal:
    """What has been recorded against an allowance: reserved, settled and unknown. A record, not a cap."""
    return row["reserved_usd"] + row["settled_usd"] + row["unknown_usd"]


async def _lock_chain(conn, allowance_id: int) -> list:
    """The allowance and the standing one it draws on, locked in id order (one order for every caller, so two
    calls can't deadlock). A request allowance whose parent isn't its own side's standing allowance is refused."""
    leaf = await conn.fetchrow("SELECT id, being, side, parent_id FROM models.allowances WHERE id = $1",
                               allowance_id)
    ids = [leaf["id"]] + ([leaf["parent_id"]] if leaf["parent_id"] is not None else [])
    rows = {r["id"]: r for r in await conn.fetch("SELECT * FROM models.allowances WHERE id = ANY($1::bigint[]) "
                                                 "ORDER BY id FOR UPDATE", ids)}
    chain = [rows[i] for i in ids]
    if len(chain) == 2 and (chain[1]["scope"] != "standing"
                            or (chain[1]["being"], chain[1]["side"]) != (leaf["being"], leaf["side"])):
        raise Refused(f"allowance {allowance_id} draws on {chain[1]['id']}, which is not its side's standing one")
    return chain


async def governing(conn, allowance_id: int) -> dict:
    """What governs spending recorded under this allowance, for reading (no lock; reserve rechecks under lock): the
    open installation envelope and what it has left (the only funding limit), the allowance's own stop, its hourly
    owned-route and tool limits, and what has been recorded against it. The allowance's budget caps nothing."""
    leaf = await conn.fetchrow("SELECT * FROM models.allowances WHERE id = $1", allowance_id)
    rows = [leaf] + ([await conn.fetchrow("SELECT * FROM models.allowances WHERE id = $1", leaf["parent_id"])]
                     if leaf["parent_id"] is not None else [])
    chain = [{"id": r["id"], "scope": r["scope"], "request_ref": r["request_ref"], "state": r["state"],
              "recorded_usd": str(spent(r)),
              **({"stopped_by": r["stopped_by"], "stop_reason": r["stop_reason"],
                  "stop_control_id": r["stop_control_id"]} if r["state"] == "stopped" else {})}
             for r in rows]
    stops = [c for c in chain if c["state"] == "stopped"]
    now = await conn.fetchval("SELECT clock_timestamp()")
    owned = await owned_usage(conn, rows[-1], now)
    from apis.model import tools as tool_ledger
    from apis.model import envelope
    limits = rows[-1]["tool_limits"]
    limits = json.loads(limits) if isinstance(limits, str) else (limits or {})
    tool_routes = {kind: await tool_ledger.usage(conn, rows[-1], kind, now) for kind in sorted(limits)
                   if kind in tool_ledger.KINDS}
    return {"chain": chain, "state": "stopped" if stops else "open", "owned_routes": owned,
            "tool_routes": tool_routes, "funding_limit": "the open installation envelope only",
            "envelope": (await envelope.inspect(conn))["envelope"],
            **({"stop": {k: stops[0][k] for k in ("id", "stopped_by", "stop_reason", "stop_control_id")}}
               if stops else {})}


def _check_live(chain: list, now) -> None:
    """Refuses when an owner stop or an owner-set expiry holds the side's standing allowance, or a stop holds any
    allowance in the chain: the same check for paid and owned work. The expiry of a request allowance made before
    envelope-only funding is not checked: it was a limit below the envelope, and a pending admission made under it
    still starts, settles and reconciles."""
    for row in chain:
        if row["state"] == "stopped":
            raise Refused(f"allowance {row['id']} was stopped by {row['stopped_by']}: {row['stop_reason']}")
        if row["scope"] == "standing" and row["expires_at"] is not None and row["expires_at"] <= now:
            raise Refused(f"allowance {row['id']} expired at {row['expires_at'].isoformat()}")


MIN_OWNED_SECONDS = Decimal(1)
OWNED_USAGE_SQL = """
SELECT
  count(*) FILTER (WHERE finished_at IS NULL OR finished_at > $2::timestamptz - interval '1 hour') AS calls,
  COALESCE(sum(CASE WHEN finished_at IS NULL THEN reserved_seconds
                    ELSE GREATEST(0, EXTRACT(EPOCH FROM (finished_at - GREATEST(started_at, $2::timestamptz - interval '1 hour'))))
               END), 0) AS seconds,
  count(*) FILTER (WHERE finished_at IS NULL) AS outstanding,
  COALESCE(sum(reserved_seconds) FILTER (WHERE finished_at IS NULL), 0) AS outstanding_seconds
FROM models.owned_calls
WHERE allowance_id = $1 AND (finished_at IS NULL OR finished_at > $2::timestamptz - interval '1 hour')"""


async def owned_usage(conn, standing, now) -> dict:
    """The standing allowance's owned-route limits and their use in the hour ending now. A finished call counts
    the part of its run inside the hour (a call that started earlier still counts its recent seconds); an
    unfinished call counts once and with its whole reservation, however old, until finished or reconciled."""
    used = await conn.fetchrow(OWNED_USAGE_SQL, standing["id"], now)
    calls, seconds = standing["owned_calls_per_hour"], standing["owned_seconds_per_hour"]
    out = {"calls_per_hour": calls, "seconds_per_hour": seconds, "used_calls": used["calls"],
           "used_seconds": str(Decimal(used["seconds"]).quantize(Decimal("0.001"))),
           "outstanding_calls": used["outstanding"],
           "outstanding_reserved_seconds": str(Decimal(used["outstanding_seconds"]).quantize(Decimal("0.001")))}
    if calls is not None and seconds is not None:
        out["remaining_calls"] = max(0, calls - used["calls"])
        out["remaining_seconds"] = str(max(Decimal(0), Decimal(seconds) - Decimal(used["seconds"])).quantize(
            Decimal("0.001")))
    return out


async def begin_owned(conn, allowance_id: int, route: str, longest_s) -> dict:
    """For work on ЗАУМ's own machines (nothing paid per call). Refused when the allowance or the standing one above
    it is stopped or expired, when the standing allowance sets no owned-route limits, or when the hour's calls or
    seconds leave no room. Otherwise it reserves a duration, the lesser of `longest_s` (the provider wait) and the
    seconds left, and returns {"id", "seconds"}: the caller must hold the call's wait to those seconds."""
    async with conn.transaction():
        chain = await _lock_chain(conn, allowance_id)
        now = await conn.fetchval("SELECT clock_timestamp()")
        _check_live(chain, now)
        standing = chain[-1]
        if standing["owned_calls_per_hour"] is None or standing["owned_seconds_per_hour"] is None:
            raise Refused(f"allowance {standing['id']} sets no limits for ЗАУМ's own machines; owned routes need "
                          "owned_calls_per_hour and owned_seconds_per_hour from the owner")
        usage = await owned_usage(conn, standing, now)
        if usage["remaining_calls"] <= 0:
            raise Refused(f"allowance {standing['id']} has used its {standing['owned_calls_per_hour']} owned-route "
                          f"calls this hour ({usage['outstanding_calls']} still outstanding)")
        left = Decimal(usage["remaining_seconds"])
        if left < MIN_OWNED_SECONDS:
            raise Refused(f"allowance {standing['id']} has used {usage['used_seconds']} of its "
                          f"{standing['owned_seconds_per_hour']} owned-route seconds this hour")
        seconds = min(Decimal(str(longest_s)), left).quantize(Decimal("0.001"), rounding=ROUND_HALF_EVEN)
        from apis.model import envelope
        envelope_id = await envelope.charge(conn, attempt=True)  # an owned-route call is a provider attempt
        owned_id = await conn.fetchval("INSERT INTO models.owned_calls (allowance_id, route, reserved_seconds, "
                                       "envelope_id) VALUES ($1, $2, $3, $4) RETURNING id", standing["id"], route,
                                       seconds, envelope_id)
    return {"id": owned_id, "seconds": float(seconds)}


async def finish_owned(conn, owned_id: int) -> None:
    """Record actual seconds only after a known outcome. Ambiguous transport failures and deadlines leave
    the reservation outstanding; they must not call this function."""
    done = await conn.fetchval("UPDATE models.owned_calls SET finished_at = clock_timestamp(), "
                               "seconds = EXTRACT(EPOCH FROM (clock_timestamp() - started_at)) "
                               "WHERE id = $1 AND finished_at IS NULL RETURNING id", owned_id)
    if done is None:
        raise ValueError(f"owned call {owned_id} is unknown or already finished")


async def reserve(conn, allowance_id: int, q: dict, *, attempt: bool = True) -> int:
    """Reserves the quote's upper bound against the open envelope, or raises Refused naming the envelope's limit
    (or the allowance's owner stop). The allowance's budget is not checked: it records the reservation, it does
    not cap it. Locks the allowance, then the envelope, so concurrent calls can't both spend the same remainder."""
    async with conn.transaction():
        bound = Decimal(q["bound_usd"])
        chain = await _lock_chain(conn, allowance_id)
        _check_live(chain, await conn.fetchval("SELECT clock_timestamp()"))
        from apis.model import envelope
        # A provider attempt counts as one; a priced tool admission counts as a tool execution instead (tools.admit).
        envelope_id = await envelope.charge(conn, usd=bound, attempt=attempt)
        rid = await conn.fetchval("INSERT INTO models.reservations (allowance_id, route, quote, bound_usd, "
                                  "envelope_id) VALUES ($1, $2, $3::jsonb, $4, $5) RETURNING id",
                                  allowance_id, q["route"], json.dumps(q), bound, envelope_id)
        await conn.execute("UPDATE models.allowances SET reserved_usd = reserved_usd + $2 "
                           "WHERE id = ANY($1::bigint[])", [r["id"] for r in chain], bound)
        return rid


async def _close(conn, reservation_id: int, state: str, cost: Optional[Decimal], call_id: Optional[int]):
    async with conn.transaction():
        res = await conn.fetchrow("SELECT * FROM models.reservations WHERE id = $1 FOR UPDATE", reservation_id)
        if res["state"] != "reserved":
            raise ValueError(f"reservation {reservation_id} is already {res['state']}")
        chain = [r["id"] for r in await _lock_chain(conn, res["allowance_id"])]
        await conn.execute("UPDATE models.reservations SET state = $2, usage_cost_usd = $3, call_id = $4, "
                           "closed_at = clock_timestamp() WHERE id = $1", reservation_id, state, cost, call_id)
        column = {"settled": "settled_usd", "unknown": "unknown_usd"}.get(state)
        amount = cost if state == "settled" else res["bound_usd"]
        await conn.execute(f"UPDATE models.allowances SET reserved_usd = reserved_usd - $2"
                           + (f", {column} = {column} + $3" if column else "") + " WHERE id = ANY($1::bigint[])",
                           chain, res["bound_usd"], *([amount] if column else []))
        from apis.model import envelope
        await envelope.close(conn, res["envelope_id"], res["bound_usd"], state, cost)


async def settle(conn, reservation_id: int, cost_usd: Decimal, call_id: Optional[int] = None) -> None:
    """The attempt completed with valid usage; its usage cost (rounded up to the micro-dollar) is charged."""
    cost = up(Decimal(cost_usd))
    if not cost.is_finite() or cost < 0:
        raise ValueError(f"usage cost must be finite and nonnegative, not {cost_usd}")
    await _close(conn, reservation_id, "settled", cost, call_id)


async def unknown(conn, reservation_id: int, call_id: Optional[int] = None) -> None:
    """The attempt's charge is uncertain (it failed after dispatch, or returned no valid usage): its whole bound
    stays counted as spent."""
    await _close(conn, reservation_id, "unknown", None, call_id)


async def release(conn, reservation_id: int) -> None:
    """Nothing was dispatched: the reservation is returned."""
    await _close(conn, reservation_id, "released", None, None)


async def stop(conn, allowance_id: int, by: str, why: str) -> None:
    """Owner stop from owner tooling: every later reservation on this allowance is refused, with no model call.
    It writes the same durable receipt as an owner command, under a fresh operation id."""
    if not isinstance(by, str) or not by.strip() or not isinstance(why, str) or not why.strip():
        raise ValueError("a stop names who and why")
    import uuid
    await control_stop(conn, allowance_id, operation=f"direct:{uuid.uuid4()}", actor=by, surface="direct", why=why)


def _state(row) -> dict:
    return {"state": row["state"], "stopped_by": row["stopped_by"], "stop_reason": row["stop_reason"],
            "stop_control_id": row["stop_control_id"]}


async def _control(conn, allowance_id: int, verb: str, operation: str, actor: str, surface: str, why: str,
                   expected_stop: int = None) -> dict:
    """One owner control, written with its append-only receipt in one transaction. The same operation again
    returns its saved receipt and changes nothing."""
    for name, value in (("operation", operation), ("actor", actor), ("surface", surface), ("why", why)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"an owner control names its {name}")
    async with conn.transaction():
        # Lock first, then look for the receipt: a concurrent run of the same operation waits here and then finds
        # the receipt the first one committed (READ COMMITTED sees it), instead of colliding on the unique key.
        row = await conn.fetchrow("SELECT * FROM models.allowances WHERE id = $1 FOR UPDATE", allowance_id)
        saved = await conn.fetchrow("SELECT * FROM models.allowance_controls WHERE operation = $1", operation)
        if saved is not None:
            if (saved["allowance_id"], saved["verb"]) != (allowance_id, verb):
                raise Refused(f"operation {operation} was already used for another control")
            return {**dict(saved), "replayed": True}
        if row is None:
            raise Refused(f"there is no allowance {allowance_id}")
        before = _state(row)
        if verb == "reopen":
            if row["state"] != "stopped":
                raise Refused(f"allowance {allowance_id} is not stopped")
            if row["stop_control_id"] != expected_stop:
                raise Refused(f"allowance {allowance_id} is held by stop {row['stop_control_id']}, not "
                              f"{expected_stop}; inspect it again")
        control_id = await conn.fetchval("SELECT nextval(pg_get_serial_sequence('models.allowance_controls', 'id'))")
        if verb == "stop":
            after = {"state": "stopped", "stopped_by": actor, "stop_reason": why, "stop_control_id": control_id}
        else:
            after = {"state": "open", "stopped_by": None, "stop_reason": None, "stop_control_id": None}
        receipt = await conn.fetchrow(
            "INSERT INTO models.allowance_controls (id, allowance_id, operation, verb, actor, surface, reason, before, "
            "after) OVERRIDING SYSTEM VALUE VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9::jsonb) RETURNING *",
            control_id, allowance_id, operation, verb, actor, surface, why, json.dumps(before), json.dumps(after))
        await conn.execute("UPDATE models.allowances SET state = $2, stopped_by = $3, stop_reason = $4, "
                           "stop_control_id = $5 WHERE id = $1", allowance_id, after["state"], after["stopped_by"],
                           after["stop_reason"], after["stop_control_id"])
    return {**dict(receipt), "replayed": False}


async def control_stop(conn, allowance_id: int, *, operation: str, actor: str, surface: str, why: str) -> dict:
    """Owner stop with a durable receipt. A later stop replaces the holding stop; both receipts remain."""
    return await _control(conn, allowance_id, "stop", operation, actor, surface, why)


async def control_reopen(conn, allowance_id: int, stop_control_id: int, *, operation: str, actor: str,
                         surface: str, why: str) -> dict:
    """Owner reopen of the stop named by its receipt id, checked under the row lock. Spending, budget and expiry
    are unchanged."""
    if type(stop_control_id) is not int:
        raise ValueError("a reopen names the stop receipt it lifts")
    return await _control(conn, allowance_id, "reopen", operation, actor, surface, why, stop_control_id)
