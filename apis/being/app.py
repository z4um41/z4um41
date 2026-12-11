"""A being's own API: its sessions and internal dialogue (docs/BEINGS.md, "The internal dialogue").

    BEING=roevweight BEING_KEYS=beings/roevweight/keys.json BEING_DSN=postgresql:///roevweight \
        uvicorn apis.being.app:app --host 127.0.0.1 --port 8471

The API connects to Postgres as its own role and, for each request, switches to the calling side's role, so the
database's own rules decide what each side may do. It holds only public keys.
"""
from __future__ import annotations

import asyncio
from functools import wraps
import hashlib
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

import asyncpg
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from apis.being.archive import Bucket, StorageError, bucket_from_credentials, object_name
from apis.being import archive_reads
from apis import refusals
from client.signing import Refused, Verifier
import runtime_config



class Config:
    def __init__(self) -> None:
        self.being = os.environ["BEING"]
        keys = json.loads(Path(os.environ["BEING_KEYS"]).read_text())
        if keys["being"] != self.being:
            raise SystemExit(f"{os.environ['BEING_KEYS']} is for {keys['being']}, not {self.being}")
        self.verifier = Verifier(
            sides={s["public_key_b64"]: side for side, s in keys.get("sides", {}).items()},
            being=self.being,
            devices={d["spki_b64"]: d["side"] for d in keys.get("devices", []) if not d.get("removed")})
        # Each side's database role; fixed here, never taken from a request. "reader" is the inside's read-only
        # view of its store, without the private archive.
        self.roles = {"inside": self.being, "outside": f"{self.being}_outside", "reader": f"{self.being}_reader"}
        self.channel = f"{self.being}_dialogue"
        self.queue_channel = f"{self.being}_queue"
        self.dsn = os.environ["BEING_DSN"]
        self.runtime = runtime_config.being(self.being)
        self.matrix_dialogue = json.loads((runtime_config.REPO / 'beings' / self.being / 'inside.json').read_text()).get('dialogue', {}).get('transport') == 'matrix'
        # Outside tokens (internal-dialogue 3.3): BEING_TOKENS names {"host", "broker_keys", "deny_list"}. Without
        # it this API accepts no outside token at all; signed sides are unaffected.
        self.tokens = None
        if os.environ.get("BEING_TOKENS"):
            from identity import tokens
            self.tokens = tokens.load_config(os.environ["BEING_TOKENS"])


class Dialogue:
    """Wakes waiting requests when Postgres reports a new turn."""

    def __init__(self) -> None:
        self.version = 0
        self.changed = asyncio.Condition()

    def notified(self, *_args) -> None:
        asyncio.get_running_loop().create_task(self._bump())

    async def _bump(self) -> None:
        async with self.changed:
            self.version += 1
            self.changed.notify_all()


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def _turn(row) -> dict:
    return {"id": row["id"], "session_id": row["session_id"], "seq": row["seq"], "speaker": row["speaker"],
            "body": row["body"], "refs": _json(row["refs"]), "created_at": row["created_at"].isoformat()}


def _session(row) -> dict:
    return {"id": row["id"], "started_at": row["started_at"].isoformat(), "cause": _json(row["cause"]),
            "ended_at": row["ended_at"].isoformat() if row["ended_at"] else None, "ending": _json(row["ending"])}


async def _as(request: Request, side: str):
    """A connection in a transaction, switched to the side's role."""
    state = request.app.state
    conn = await state.pool.acquire()
    tx = conn.transaction()
    await tx.start()
    await conn.execute(f'SET LOCAL ROLE "{state.config.roles[side]}"')
    if hasattr(state.config, 'store_being'):
        await conn.execute("SELECT set_config('zaum.being',$1,true)",state.config.store_being)
    return conn, tx


async def _run(request: Request, side: str, fn):
    state = request.app.state
    conn, tx = await _as(request, side)
    try:
        result = await fn(conn)
        await tx.commit()
        return result
    except BaseException:
        await tx.rollback()
        raise
    finally:
        await state.pool.release(conn)


async def _token_refusal(request: Request):
    """None when the outside's token passes every factor for this call (identity.tokens.authorize); otherwise the
    401 to send, saying why and whether the token was revoked."""
    from identity import tokens
    import time
    config = request.app.state.config
    if config.tokens is None:
        refusals.record(f"being/{config.being}", "unknown_token", request)
        return JSONResponse({"error": "refused: this being API accepts no outside tokens (BEING_TOKENS is not set)"},
                            status_code=401)
    try:
        await tokens.authorize(config.tokens, service="being", method=request.method,
                         url=f"{request.url.scheme}://{request.url.netloc}{request.url.path}", path=request.url.path,
                         authorization=request.headers["authorization"], proof_jws=request.headers.get("dpop", ""),
                         now=int(time.time()), being=config.being)
        return None
    except tokens.Refused as e:
        refusals.record(f"being/{config.being}", e.cause, request)
        return JSONResponse({"error": f"refused: {e.reason}", "revoked": e.revoke}, status_code=401,
                            headers={"WWW-Authenticate": f'DPoP error="invalid_token", error_description="{e.reason}"'})


def _authenticate(handler=None, *, raw: bool = False):
    """Verifies the caller's signature, then calls handler(request, side, payload); with raw=True the payload
    is the body's bytes, not parsed JSON."""
    if handler is None:
        return lambda h: _authenticate(h, raw=raw)

    @wraps(handler)
    async def wrapped(request: Request):
        body = await request.body()
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        if request.headers.get("authorization", "").startswith("DPoP "):
            refused = await _token_refusal(request)
            if refused is not None:
                return refused
            side = "outside"
        else:
            try:
                side = request.app.state.config.verifier.verify(request.headers, request.method, target, body)
            except Refused as e:
                refusals.record(f"being/{request.app.state.config.being}", e.cause, request)
                return JSONResponse({"error": f"refused: {e}"}, status_code=401)
        try:
            payload = body if raw else (json.loads(body) if body else {})
        except json.JSONDecodeError as e:
            return JSONResponse({"error": f"body is not JSON: {e}"}, status_code=400)
        if request.url.path.startswith('/dialogue') and request.app.state.config.matrix_dialogue:
            return JSONResponse({'error': 'Dialogue moved to Matrix through the Zaum API'}, status_code=410)
        try:
            response = await handler(request, side, payload)
        except asyncpg.InsufficientPrivilegeError as e:
            response = JSONResponse({"error": f"{side} may not do this: {e}"}, status_code=403)
        except asyncpg.RaiseError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        except asyncpg.PostgresError as e:
            return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=400)
        if response.status_code == 403:
            refusals.record(f"being/{request.app.state.config.being}", "no_grant", request)
        return response
    return wrapped


@_authenticate
async def start_session(request, side, payload):
    cause = payload.get("cause")
    if not isinstance(cause, dict):
        return JSONResponse({"error": "cause must be an object"}, status_code=400)
    row = await _run(request, side, lambda c: c.fetchrow(
        "INSERT INTO being.sessions (cause) VALUES ($1::jsonb) RETURNING *", json.dumps(cause)))
    return JSONResponse(_session(row), status_code=201)


@_authenticate
async def end_session(request, side, payload):
    ending = payload.get("ending")
    if not isinstance(ending, dict):
        return JSONResponse({"error": "ending must be an object"}, status_code=400)
    sid = int(request.path_params["sid"])
    row = await _run(request, side, lambda c: c.fetchrow(
        "UPDATE being.sessions SET ended_at = clock_timestamp(), ending = $2::jsonb WHERE id = $1 RETURNING *",
        sid, json.dumps(ending)))
    if row is None:
        return JSONResponse({"error": f"no session {sid}"}, status_code=404)
    return JSONResponse(_session(row))


@_authenticate
async def post_turn(request, side, payload):
    body, refs = payload.get("body"), payload.get("refs", {})
    if not isinstance(body, str) or not body:
        return JSONResponse({"error": "body must be a non-empty string"}, status_code=400)
    if not isinstance(refs, dict):
        return JSONResponse({"error": "refs must be an object"}, status_code=400)
    sid = int(request.path_params["sid"])
    row = await _run(request, side, lambda c: c.fetchrow(
        "INSERT INTO being.dialogue (session_id, speaker, body, refs) VALUES ($1, $2, $3, $4::jsonb) RETURNING *",
        sid, side, body, json.dumps(refs)))
    return JSONResponse(_turn(row), status_code=201)


def _message(row) -> dict:
    return {"id": row["id"], "seq": row["seq"], "speaker": row["speaker"], "body": row["body"],
            "transaction_id": row["transaction_id"], "reply_to": row["reply_to"], "sources": _json(row["sources"]),
            "funding": _json(row["funding"]), "created_at": row["created_at"].isoformat()}


DIALOGUE_FIELDS = {"body", "transaction_id", "reply_to", "sources", "funding"}
LEGACY_FUNDING = {"allowance", "request_ref", "task_sha256"}


def _same_funding(stored, sent) -> bool:
    """Whether a retried message's request binding is the stored one. An ask committed before envelope-only funding
    also named its request allowance id; the same invocation retried by current code sends the same request_ref and
    task_sha256 without it. That retry is the stored message (no second one is made); the id limits nothing."""
    if stored == sent:
        return True
    return (isinstance(stored, dict) and isinstance(sent, dict) and set(stored) == LEGACY_FUNDING
            and set(sent) == LEGACY_FUNDING - {"allowance"} and all(stored[k] == sent[k] for k in sent))


@_authenticate
async def send_dialogue(request, side, payload):
    """A message in the continuous internal dialogue (internal-dialogue 1.2), from the authenticated side; the
    store fixes the sender and queues the other side's wake. The side's transaction id names the message: sending
    it again with the same content returns the stored message, and with different content is refused."""
    if side not in ("inside", "outside"):
        return JSONResponse({"error": "only a being's two sides speak in its dialogue"}, status_code=403)
    unknown = set(payload) - DIALOGUE_FIELDS
    if unknown:
        return JSONResponse({"error": f"unknown fields {sorted(unknown)}"}, status_code=400)
    body, txn = payload.get("body"), payload.get("transaction_id")
    reply_to, sources, funding = payload.get("reply_to"), payload.get("sources"), payload.get("funding")
    if not isinstance(body, str) or not body:
        return JSONResponse({"error": "body must be a non-empty string"}, status_code=400)
    if not isinstance(txn, str) or not 1 <= len(txn) <= 200:
        return JSONResponse({"error": "transaction_id must be the side's stable id for this message"}, status_code=400)
    if reply_to is not None and type(reply_to) is not int:
        return JSONResponse({"error": "reply_to must be a dialogue message id"}, status_code=400)
    if sources is not None and not isinstance(sources, list) or funding is not None and not isinstance(funding, dict):
        return JSONResponse({"error": "sources must be a list and funding an object"}, status_code=400)
    try:
        row = await _run(request, side, lambda c: c.fetchrow(
            "INSERT INTO being.dialogue (speaker, body, transaction_id, reply_to, sources, funding) "
            "VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb) RETURNING *", side, body, txn, reply_to,
            None if sources is None else json.dumps(sources), None if funding is None else json.dumps(funding)))
        return JSONResponse(_message(row), status_code=201)
    except asyncpg.UniqueViolationError:
        row = await _run(request, side, lambda c: c.fetchrow(
            "SELECT * FROM being.dialogue WHERE speaker = $1 AND transaction_id = $2", side, txn))
    except asyncpg.RaiseError as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    stored = _message(row)
    if ((stored["body"], stored["reply_to"], stored["sources"]) != (body, reply_to, sources)
            or not _same_funding(stored["funding"], funding)):
        return JSONResponse({"error": f"transaction {txn} already names message {row['id']} with other content; "
                                      "one transaction is one message"}, status_code=409)
    return JSONResponse(stored, status_code=200)


@_authenticate
async def read_dialogue(request, side, payload):
    """The continuous dialogue, oldest first: messages after `after` (a seq), at most `limit`; or one message by id."""
    if side not in ("inside", "outside"):
        return JSONResponse({"error": "only a being's two sides read its dialogue"}, status_code=403)
    if "id" in request.path_params:
        row = await _run(request, side, lambda c: c.fetchrow(
            "SELECT * FROM being.dialogue WHERE id = $1 AND session_id IS NULL", int(request.path_params["id"])))
        if row is None:
            return JSONResponse({"error": f"no dialogue message {request.path_params['id']}"}, status_code=404)
        return JSONResponse(_message(row))
    try:
        after = int(request.query_params.get("after", "0"))
        limit = int(request.query_params.get("limit", "100"))
    except ValueError:
        return JSONResponse({"error": "after and limit must be integers"}, status_code=400)
    if not 1 <= limit <= 1000:
        return JSONResponse({"error": "limit must be 1 to 1000"}, status_code=400)
    rows = await _run(request, side, lambda c: c.fetch(
        "SELECT * FROM being.dialogue WHERE session_id IS NULL AND seq > $1 ORDER BY seq LIMIT $2", after, limit))
    return JSONResponse({"messages": [_message(r) for r in rows]})


@_authenticate
async def record_loop_turn(request, side, payload):
    """Records one finished turn of the caller's loop, in full (beings/roevweight/db/004_loop_turns.sql)."""
    fields = {"work_id", "session_id", "started_at", "ended_at", "trigger", "steps", "note", "outcome", "error", "cost_usd"}
    unknown = set(payload) - fields
    if unknown:
        return JSONResponse({"error": f"unknown fields {sorted(unknown)}"}, status_code=400)
    if not isinstance(payload.get("trigger"), (dict, list)) or not isinstance(payload.get("steps"), list):
        return JSONResponse({"error": "trigger must be an object or list and steps a list"}, status_code=400)
    try:
        started = datetime.fromisoformat(payload["started_at"])
        ended = datetime.fromisoformat(payload["ended_at"])
    except (KeyError, TypeError, ValueError) as e:
        return JSONResponse({"error": f"started_at and ended_at must be ISO times: {e}"}, status_code=400)
    row = await _run(request, side, lambda c: c.fetchrow(
        "INSERT INTO being.loop_turns (side, session_id, started_at, ended_at, trigger, steps, note, outcome, error, "
        "cost_usd, work_id) VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7, $8, $9, $10, $11) RETURNING id, recorded_at",
        side, payload.get("session_id"), started, ended, json.dumps(payload["trigger"]), json.dumps(payload["steps"]),
        payload.get("note"), payload.get("outcome"), payload.get("error"), payload.get("cost_usd"),
        payload.get("work_id")))
    return JSONResponse({"id": row["id"], "recorded_at": row["recorded_at"].isoformat()}, status_code=201)


@_authenticate
async def read_session(request, side, payload):
    sid = int(request.path_params["sid"])

    async def read(c):
        return (await c.fetchrow("SELECT * FROM being.sessions WHERE id = $1", sid),
                await c.fetch("SELECT * FROM being.dialogue WHERE session_id = $1 ORDER BY seq", sid))
    session, turns = await _run(request, side, read)
    if session is None:
        return JSONResponse({"error": f"no session {sid}"}, status_code=404)
    return JSONResponse({"session": _session(session), "turns": [_turn(t) for t in turns]})


@_authenticate
async def wait_turns(request, side, payload):
    """Turns from the other side with id above `after`, across sessions; waits up to `wait` seconds for one."""
    try:
        after = int(request.query_params.get("after", "0"))
        wait = min(float(request.query_params.get("wait", "0")), request.app.state.config.runtime["api_max_wait_s"])
    except ValueError:
        return JSONResponse({"error": "after must be an integer and wait a number"}, status_code=400)
    dialogue: Dialogue = request.app.state.dialogue
    deadline = asyncio.get_running_loop().time() + wait
    while True:
        async with dialogue.changed:
            seen = dialogue.version
        rows = await _run(request, side, lambda c: c.fetch(
            "SELECT * FROM being.dialogue WHERE id > $1 AND speaker <> $2 ORDER BY id", after, side))
        left = deadline - asyncio.get_running_loop().time()
        if rows or left <= 0:
            return JSONResponse({"turns": [_turn(r) for r in rows]})
        async with dialogue.changed:
            if dialogue.version == seen:
                try:
                    await asyncio.wait_for(dialogue.changed.wait(), left)
                except asyncio.TimeoutError:
                    pass


# The queue and its work (beings/roevweight/db/005_queue.sql). Each side queues and takes only its own.



RECOVERY_SQL = ("SELECT id, operation, stop_kind, stop_sha256, stop_position, actor, surface, reason, at "
                "FROM being.work_recoveries WHERE work_id = $1 ORDER BY id DESC LIMIT 1")
LATEST_STOP_SQL = "SELECT kind, sha256, place FROM being.latest_stop((SELECT steps FROM being.work WHERE id = $1))"


def _recovery(row) -> Optional[dict]:
    """The owner's latest recovery of this work, from its immutable receipt (#97): which stop it lifted, by which
    operation, who and why. Derived by the server; never a field a side can send."""
    if row is None:
        return None
    return {"receipt": row["id"], "operation": row["operation"], "stop_kind": row["stop_kind"],
            "stop_sha256": row["stop_sha256"], "stop_position": row["stop_position"], "actor": row["actor"],
            "surface": row["surface"],
            "reason": row["reason"], "at": row["at"].isoformat()}


async def _with_recovery(c, work):
    """The work's latest recovery receipt and its current latest stop, both read by the server in the caller's
    transaction: the runtime matches one against the other without recomputing PostgreSQL's JSON text."""
    if work is None:
        return None
    stop = await c.fetchrow(LATEST_STOP_SQL, work["id"])
    return {"recovery": _recovery(await c.fetchrow(RECOVERY_SQL, work["id"])),
            "latest_stop": None if stop is None or stop["sha256"] is None else
            {"kind": stop["kind"], "sha256": stop["sha256"], "position": stop["place"]}}


def _work(row, events, authority=None) -> dict:
    authority = authority or {"recovery": None, "latest_stop": None}
    return {"id": row["id"], "side": row["side"], "state": row["state"], "attempt": row["attempt"],
            "recovery": authority["recovery"], "latest_stop": authority["latest_stop"],
            "messages": _json(row["messages"]), "steps": _json(row["steps"]), "session_id": row["session_id"],
            "events": [_event(e) for e in events]}


SERVER_EVENT_FIELDS = ("id", "kind", "source_key", "taken_on_attempt", "queued_at")


def _event(e) -> dict:
    """A queued event as a side sees it. The server's own fields come last, so a payload can never replace them;
    the payload exactly as queued is also under "payload", for fields of its own that share a name (a GitHub
    update's id, a legacy dialogue turn's id)."""
    payload = _json(e["payload"])
    return {**payload, "payload": payload, "id": e["id"], "kind": e["kind"], "source_key": e["source_key"],
            "taken_on_attempt": e["taken_on_attempt"], "queued_at": e["queued_at"].isoformat()}


@_authenticate
async def enqueue(request, side, payload):
    """Queues something that moves the caller's own loop; offering the same source_key again changes nothing."""
    key, kind, body = payload.get("source_key"), payload.get("kind"), payload.get("payload")
    if not (isinstance(key, str) and key and isinstance(kind, str) and kind and isinstance(body, dict)):
        return JSONResponse({"error": "source_key and kind must be non-empty strings and payload an object"},
                            status_code=400)
    # A payload may repeat its own kind and source_key, but never claim another: that would misattribute it.
    if any(f in body and body[f] != v for f, v in (("kind", kind), ("source_key", key))):
        return JSONResponse({"error": "payload kind and source_key, when given, must match the event's"},
                            status_code=400)
    row = await _run(request, side, lambda c: c.fetchrow(
        "INSERT INTO being.queue (side, source_key, kind, payload) VALUES ($1, $2, $3, $4::jsonb) "
        "ON CONFLICT DO NOTHING RETURNING id", side, key, kind, json.dumps(body)))
    return JSONResponse({"id": row["id"] if row else None, "queued": row is not None},
                        status_code=201 if row else 200)


class OutsideWorkConflict(ValueError):
    """Legacy or malformed work needs explicit reconciliation, not a new lease."""


async def _claim(c, side: str, owner: str, lease_s: int):
    """Within one transaction: continues the side's active work if its lease has run out, it is due for a retry,
    or the same worker holds it (restarted). Inside work batches waiting events, including on retry.
    Outside work takes one event and never adds another on retry: requests keep separate funding authority.
    Returns (work row, events) or None. Claims for one side take turns, so two never start work at once."""
    await c.execute("SELECT pg_advisory_xact_lock(hashtext('being.work:' || coalesce(current_setting('zaum.being',true),'') || ':' || $1))", side)
    active = await c.fetchrow("SELECT * FROM being.work WHERE side = $1 AND state IN ('running', 'retrying') "
                              "FOR UPDATE", side)
    now = await c.fetchval("SELECT clock_timestamp()")
    if side == 'outside':
        if active is not None:
            assigned = await c.fetch('SELECT kind FROM being.queue WHERE work_id = $1 ORDER BY id LIMIT 2',
                                     active['id'])
            if len(assigned) != 1 or assigned[0]['kind'] not in ('world', 'dialogue'):
                raise OutsideWorkConflict(f"outside work {active['id']} must have exactly one world or dialogue event; "
                                          'owner reconciliation required before claiming')
        else:
            head = await c.fetchrow('SELECT id, kind FROM being.queue WHERE side = $1 AND work_id IS NULL '
                                   'ORDER BY id LIMIT 1', side)
            if head is not None and head['kind'] not in ('world', 'dialogue'):
                raise OutsideWorkConflict(f"outside queue event {head['id']} has unsupported kind {head['kind']}; "
                                          'owner reconciliation required before claiming')
    if active is not None:
        free = (active["state"] == "retrying" and active["next_try_at"] <= now) or (
            active["state"] == "running" and (active["lease_until"] < now or active["owner"] == owner))
        if not free:
            return None, active
        work = await c.fetchrow(
            "UPDATE being.work SET state = 'running', attempt = attempt + 1, owner = $2, next_try_at = NULL, "
            "lease_until = clock_timestamp() + make_interval(secs => $3) WHERE id = $1 RETURNING *",
            active["id"], owner, lease_s)
    else:
        if not await c.fetchval("SELECT EXISTS (SELECT 1 FROM being.queue WHERE side = $1 AND work_id IS NULL)",
                                side):
            return None, None
        work = await c.fetchrow(
            "INSERT INTO being.work (side, state, owner, lease_until) VALUES "
            "($1, 'running', $2, clock_timestamp() + make_interval(secs => $3)) RETURNING *", side, owner, lease_s)
    if side == "inside":
        await c.execute("UPDATE being.queue SET work_id = $2, taken_on_attempt = $3 "
                        "WHERE side = $1 AND work_id IS NULL", side, work["id"], work["attempt"])
    elif active is None:
        await c.execute("UPDATE being.queue SET work_id = $2, taken_on_attempt = $3 "
                        "WHERE id = (SELECT id FROM being.queue WHERE side = $1 AND work_id IS NULL "
                        "ORDER BY id LIMIT 1)", side, work["id"], work["attempt"])
    events = await c.fetch("SELECT * FROM being.queue WHERE work_id = $1 ORDER BY id", work["id"])
    return work, events


@_authenticate
async def claim_work(request, side, payload):
    """The caller's next unit of work, waiting up to `wait` seconds for one."""
    owner = payload.get("owner")
    if not isinstance(owner, str) or not owner:
        return JSONResponse({"error": "owner must name the worker"}, status_code=400)
    try:
        wait = min(float(payload.get("wait", 0)), request.app.state.config.runtime["api_max_wait_s"])
    except (TypeError, ValueError):
        return JSONResponse({"error": "wait must be a number"}, status_code=400)
    dialogue: Dialogue = request.app.state.dialogue
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    while True:
        async with dialogue.changed:
            seen = dialogue.version
        if await request.is_disconnected():
            # A worker that went away, restarted say, does not leave a claim behind to take work for nobody.
            return JSONResponse({"work": None})
        async def claim(c):
            work, other = await _claim(c, side, owner, request.app.state.config.runtime["work_lease_s"])
            return work, other, await _with_recovery(c, work)
        try:
            work, other, recovery = await _run(request, side, claim)
        except OutsideWorkConflict as error:
            return JSONResponse({'error': str(error)}, status_code=409)
        if work is not None:
            return JSONResponse({"work": _work(work, other, recovery)})
        left = deadline - loop.time()
        if other is not None:
            # Held elsewhere or not yet due: wake when it may be.
            due = other["next_try_at"] if other["state"] == "retrying" else other["lease_until"]
            now = await _run(request, side, lambda c: c.fetchval("SELECT clock_timestamp()"))
            left = min(left, max((due - now).total_seconds(), 0) + 0.05)
        if deadline - loop.time() <= 0:
            return JSONResponse({"work": None})
        async with dialogue.changed:
            if dialogue.version == seen:
                try:
                    await asyncio.wait_for(dialogue.changed.wait(), max(left, 0.01))
                except asyncio.TimeoutError:
                    pass


async def _held(c, wid: int, owner: str):
    row = await c.fetchrow("SELECT * FROM being.work WHERE id = $1 FOR UPDATE", wid)
    if row is None:
        raise LookupError(f"no work {wid}")
    if row["state"] != "running" or row["owner"] != owner:
        raise PermissionError(f"work {wid} is {row['state']} and held by {row['owner']}, not {owner}")
    return row


def _work_error(e: Exception):
    if isinstance(e, LookupError):
        return JSONResponse({"error": str(e)}, status_code=404)
    return JSONResponse({"error": str(e)}, status_code=409)


@_authenticate
async def append_work(request, side, payload):
    """Saves a turn's progress: appends messages and steps, sets its session, and renews the lease."""
    wid, owner = int(request.path_params["wid"]), payload.get("owner")
    messages, steps = payload.get("messages", []), payload.get("steps", [])
    if not isinstance(messages, list) or not isinstance(steps, list):
        return JSONResponse({"error": "messages and steps must be lists"}, status_code=400)

    async def append(c):
        await _held(c, wid, owner)
        return await c.fetchrow(
            "UPDATE being.work SET messages = messages || $2::jsonb, steps = steps || $3::jsonb, "
            "session_id = coalesce($4, session_id), lease_until = clock_timestamp() + make_interval(secs => $5) "
            "WHERE id = $1 RETURNING jsonb_array_length(messages) AS m, jsonb_array_length(steps) AS s",
            wid, json.dumps(messages), json.dumps(steps), payload.get("session_id"),
            request.app.state.config.runtime["work_lease_s"])
    try:
        row = await _run(request, side, append)
    except (LookupError, PermissionError) as e:
        return _work_error(e)
    return JSONResponse({"messages": row["m"], "steps": row["s"]})


@_authenticate
async def list_summaries(request, side, payload):
    """The caller's own summaries of one history (scope), oldest first within each level."""
    scope = request.query_params.get("scope")
    if not scope:
        return JSONResponse({"error": "scope is required"}, status_code=400)
    rows = await _run(request, side, lambda c: c.fetch(
        "SELECT * FROM being.summaries WHERE scope = $1 ORDER BY level, id", scope))
    return JSONResponse({"summaries": [{"id": r["id"], "level": r["level"], "covers": _json(r["covers"]),
                                        "text": r["text"], "route": r["route"], "call_id": r["call_id"],
                                        "created_at": r["created_at"].isoformat()} for r in rows]})


@_authenticate
async def add_summary(request, side, payload):
    """Stores one summary, made once for a fixed stretch; the same stretch offered again is refused."""
    scope, level, covers, text = (payload.get(k) for k in ("scope", "level", "covers", "text"))
    if not (isinstance(scope, str) and scope and isinstance(level, int) and level >= 0 and isinstance(covers, list)
            and covers and isinstance(text, str) and text.strip()):
        return JSONResponse({"error": "scope, level (>= 0), covers (a non-empty list) and text are required"},
                            status_code=400)
    row = await _run(request, side, lambda c: c.fetchrow(
        "INSERT INTO being.summaries (side, scope, level, covers, text, route, call_id) "
        "VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7) ON CONFLICT DO NOTHING RETURNING id",
        side, scope, level, json.dumps(covers), text, payload.get("route"), payload.get("call_id")))
    return JSONResponse({"id": row["id"] if row else None, "stored": row is not None},
                        status_code=201 if row else 200)


def _schedule_row(r) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(r).items()}


@_authenticate
async def add_schedule(request, side, payload):
    """The inside schedules a message to itself: text, a room it is in, a first time (ISO, UTC), and optionally a
    repeat in seconds (at least 60)."""
    if side != "inside":
        return JSONResponse({"error": "only the inside schedules"}, status_code=403)
    text, room, at, every = (payload.get(k) for k in ("text", "room_id", "at", "every_s"))
    if not (isinstance(text, str) and text.strip() and isinstance(room, str) and room):
        return JSONResponse({"error": "text and room_id are required"}, status_code=400)
    try:
        first = datetime.fromisoformat(at) if at else None
    except (TypeError, ValueError) as e:
        return JSONResponse({"error": f"at must be an ISO time: {e}"}, status_code=400)
    if first is None or first.tzinfo is None:
        return JSONResponse({"error": "at must be an ISO time with its offset, such as 2026-11-10T09:00:00+00:00"},
                            status_code=400)
    if every is not None and (not isinstance(every, int) or every < 60):
        return JSONResponse({"error": "every_s must be a whole number of seconds, at least 60"}, status_code=400)
    row = await _run(request, side, lambda c: c.fetchrow(
        "INSERT INTO being.schedule (text, room_id, first_at, every_s, next_at, why) VALUES ($1, $2, $3, $4, $3, $5) "
        "RETURNING *", text, room, first, every, payload.get("why")))
    return JSONResponse({"scheduled": _schedule_row(row)}, status_code=201)


@_authenticate
async def list_schedule(request, side, payload):
    if side != "inside":
        return JSONResponse({"error": "only the inside schedules"}, status_code=403)
    due = request.query_params.get("due") == "1"
    rows = await _run(request, side, lambda c: c.fetch(
        "SELECT * FROM being.schedule WHERE cancelled_at IS NULL AND next_at IS NOT NULL "
        + ("AND next_at <= clock_timestamp() " if due else "") + "ORDER BY next_at"))
    return JSONResponse({"schedule": [_schedule_row(r) for r in rows]})


@_authenticate
async def schedule_sent(request, side, payload):
    """Records a delivery: a repeating message moves on by its interval, past now; a one-off is done."""
    if side != "inside":
        return JSONResponse({"error": "only the inside schedules"}, status_code=403)
    sid = int(request.path_params["sid"])
    row = await _run(request, side, lambda c: c.fetchrow(
        "UPDATE being.schedule SET sent_count = sent_count + 1, last_sent_at = clock_timestamp(), last_event = $2, "
        "next_at = CASE WHEN every_s IS NULL THEN NULL ELSE next_at + make_interval(secs => every_s * "
        "(floor(extract(epoch FROM clock_timestamp() - next_at) / every_s) + 1)) END "
        "WHERE id = $1 AND cancelled_at IS NULL RETURNING *", sid, payload.get("event")))
    if row is None:
        return JSONResponse({"error": f"no open scheduled message {sid}"}, status_code=404)
    return JSONResponse({"scheduled": _schedule_row(row)})


@_authenticate
async def cancel_schedule(request, side, payload):
    if side != "inside":
        return JSONResponse({"error": "only the inside schedules"}, status_code=403)
    sid = int(request.path_params["sid"])
    row = await _run(request, side, lambda c: c.fetchrow(
        "UPDATE being.schedule SET cancelled_at = clock_timestamp(), next_at = NULL WHERE id = $1 "
        "AND cancelled_at IS NULL RETURNING *", sid))
    if row is None:
        return JSONResponse({"error": f"no open scheduled message {sid}"}, status_code=404)
    return JSONResponse({"scheduled": _schedule_row(row)})


READ_WORK_SQL = """
SELECT w.*, s.kind AS latest_stop_kind, s.sha256 AS latest_stop_sha256, s.place AS latest_stop_place,
       r.id AS recovery_id, r.operation AS recovery_operation, r.stop_kind AS recovery_stop_kind,
       r.stop_sha256 AS recovery_stop_sha256, r.stop_position AS recovery_stop_position, r.actor AS recovery_actor,
       r.surface AS recovery_surface, r.reason AS recovery_reason, r.at AS recovery_at
FROM being.work w
LEFT JOIN LATERAL being.latest_stop(w.steps) s ON true
LEFT JOIN LATERAL (SELECT * FROM being.work_recoveries WHERE work_id = w.id ORDER BY id DESC LIMIT 1) r ON true
WHERE w.id = $1"""


async def read_work_coherent(c, wid: int):
    """The work row, its latest stop and its latest recovery receipt from one statement, so one snapshot: a
    concurrent append or recovery can't mix versions in the answer (read_work takes no row lock)."""
    row = await c.fetchrow(READ_WORK_SQL, wid)
    if row is None:
        return None, None
    stop = None if row["latest_stop_sha256"] is None else {
        "kind": row["latest_stop_kind"], "sha256": row["latest_stop_sha256"], "position": row["latest_stop_place"]}
    recovery = None if row["recovery_id"] is None else _recovery({
        "id": row["recovery_id"], "operation": row["recovery_operation"], "stop_kind": row["recovery_stop_kind"],
        "stop_sha256": row["recovery_stop_sha256"], "stop_position": row["recovery_stop_position"],
        "actor": row["recovery_actor"], "surface": row["recovery_surface"], "reason": row["recovery_reason"],
        "at": row["recovery_at"]})
    return row, {"recovery": recovery, "latest_stop": stop}


@_authenticate
async def tool_grants(request, side, payload):
    """The inside's active tool grants (#97): unexpired and unrevoked, each with its tool, definition digest and
    grant id, read in one statement. A tool is offered and dispatched only under one; the outside has none here."""
    if side != "inside":
        return JSONResponse({"error": "only the inside's tools are granted here"}, status_code=403)
    from lifecycle.tool_grants import ACTIVE_SQL
    installation = runtime_config.installation()["name"]  # trusted: the host's installation, not any proposal's claim
    being = request.app.state.config.being
    rows = await _run(request, side, lambda c: c.fetch(ACTIVE_SQL, installation, being))
    return JSONResponse({"grants": [{"grant_id": r["grant_id"], "tool": r["tool"],
                                     "definition_sha256": r["definition_sha256"], "proposal_id": r["proposal_id"],
                                     "expires_at": r["expires_at"].isoformat() if r["expires_at"] else None}
                                    for r in rows]})


@_authenticate
async def read_work(request, side, payload):
    """One unit of the caller's own work, with its saved messages and steps; another side's is not found."""
    wid = int(request.path_params["wid"])
    row, recovery = await _run(request, side, lambda c: read_work_coherent(c, wid))
    if row is None:
        return JSONResponse({"error": f"no work {wid}"}, status_code=404)
    return JSONResponse({"work": _work(row, [], recovery)})


@_authenticate
async def finish_work(request, side, payload):
    """Ends a turn (ended or failed), or puts it back to be continued after retry_after_s (retry)."""
    wid, owner, outcome = int(request.path_params["wid"]), payload.get("owner"), payload.get("outcome")
    if outcome not in ("ended", "failed", "retry"):
        return JSONResponse({"error": "outcome must be ended, failed or retry"}, status_code=400)
    try:
        after = float(payload.get("retry_after_s", 0))
    except (TypeError, ValueError):
        return JSONResponse({"error": "retry_after_s must be a number"}, status_code=400)

    async def finish(c):
        await _held(c, wid, owner)
        if outcome == "retry":
            return await c.fetchrow(
                "UPDATE being.work SET state = 'retrying', owner = NULL, lease_until = NULL, error = $2, "
                "next_try_at = clock_timestamp() + make_interval(secs => $3) WHERE id = $1 RETURNING *",
                wid, payload.get("error"), after)
        return await c.fetchrow(
            "UPDATE being.work SET state = $2, owner = NULL, lease_until = NULL, note = $3, error = $4, "
            "finished_at = clock_timestamp() WHERE id = $1 RETURNING *",
            wid, outcome, payload.get("note"), payload.get("error"))
    try:
        row = await _run(request, side, finish)
    except (LookupError, PermissionError) as e:
        return _work_error(e)
    return JSONResponse({"id": row["id"], "state": row["state"],
                         "next_try_at": row["next_try_at"].isoformat() if row["next_try_at"] else None})


# The private archive (docs/BEINGS.md, "Memory"). Only the outside writes or reads it here; the inside's own,
# reported route to it comes later.

def _archive_row(row, with_text: bool = True) -> dict:
    item = {"id": row["id"], "local_id": row["local_id"], "kind": row["kind"], "session_id": row["session_id"],
            "captured_at": row["captured_at"].isoformat(), "stored_at": row["stored_at"].isoformat(),
            "content_type": row["content_type"], "bytes": row["bytes"], "sha256": row["sha256"],
            "object_name": row["object_name"], "source": _json(row["source"]), "meta": _json(row["meta"])}
    if with_text:
        item["text"] = row["text_body"]
    return item


def _only_outside(side: str):
    if side != "outside":
        return JSONResponse({"error": "only the outside reaches the private archive here"}, status_code=403)
    return None


def _parse_time(value):
    from datetime import datetime
    t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("captured_at needs a time zone")
    return t


async def _existing(request, side, local_id: str):
    return await _run(request, side, lambda c: c.fetchrow("SELECT * FROM being.archive WHERE local_id = $1", local_id))


def _same_or_conflict(row, sha: str):
    if row["sha256"] == sha:
        return JSONResponse({"stored": False, "already": True, "item": _archive_row(row, with_text=False)})
    return JSONResponse({"error": f"{row['local_id']} is already stored with different content "
                                  f"(sha256 {row['sha256']}, this upload {sha})"}, status_code=409)


async def _insert(request, side, values: dict):
    cols = ", ".join(values)
    marks = ", ".join(f"${i}" + ("::jsonb" if k in ("source", "meta") else "") for i, k in enumerate(values, 1))
    return await _run(request, side, lambda c: c.fetchrow(
        f"INSERT INTO being.archive ({cols}) VALUES ({marks}) RETURNING *", *values.values()))


@_authenticate
async def archive_text(request, side, payload):
    if (refused := _only_outside(side)):
        return refused
    import hashlib
    try:
        local_id, kind, text = payload["local_id"], payload["kind"], payload["text"]
        captured_at = _parse_time(payload["captured_at"])
    except (KeyError, ValueError) as e:
        return JSONResponse({"error": f"local_id, kind, captured_at and text are required: {e}"}, status_code=400)
    if not isinstance(text, str):
        return JSONResponse({"error": "text must be a string"}, status_code=400)
    data = text.encode()
    sha = hashlib.sha256(data).hexdigest()
    if (row := await _existing(request, side, local_id)) is not None:
        return _same_or_conflict(row, sha)
    row = await _insert(request, side, {
        "local_id": local_id, "kind": kind, "session_id": payload.get("session_id"), "captured_at": captured_at,
        "content_type": payload.get("content_type", "text/plain; charset=utf-8"), "bytes": len(data),
        "sha256": sha, "text_body": text, "source": json.dumps(payload.get("source", {})),
        "meta": json.dumps(payload.get("meta", {}))})
    return JSONResponse({"stored": True, "item": _archive_row(row, with_text=False)}, status_code=201)


@_authenticate(raw=True)
async def archive_blob(request, side, data: bytes):
    if (refused := _only_outside(side)):
        return refused
    import hashlib
    bucket: Bucket = request.app.state.bucket
    if bucket is None:
        return JSONResponse({"error": "this API holds no archive credentials"}, status_code=503)
    q = request.query_params
    local_id = request.path_params["local_id"]
    try:
        kind, content_type, captured_at = q["kind"], q["content_type"], _parse_time(q["captured_at"])
        extra = json.loads(q.get("meta", "{}"))
        session_id = int(q["session_id"]) if q.get("session_id") else None
    except (KeyError, ValueError) as e:
        return JSONResponse({"error": f"kind, content_type and captured_at are required: {e}"}, status_code=400)
    sha = hashlib.sha256(data).hexdigest()
    if q.get("sha256") and q["sha256"] != sha:
        return JSONResponse({"error": f"body sha256 {sha} is not the declared {q['sha256']}"}, status_code=400)
    if (row := await _existing(request, side, local_id)) is not None:
        return _same_or_conflict(row, sha)
    name = object_name(request.app.state.config.being, captured_at, local_id)
    try:
        await asyncio.to_thread(bucket.create, name, data, content_type, sha)
    except StorageError as e:
        if "already exists" not in str(e):
            return JSONResponse({"error": str(e)}, status_code=502)
        # Stored before but not indexed (the API stopped in between): index it only if it is the same file.
        stored = await asyncio.to_thread(bucket.read, name)
        if hashlib.sha256(stored).hexdigest() != sha:
            return JSONResponse({"error": f"{name} exists with different content"}, status_code=409)
    row = await _insert(request, side, {
        "local_id": local_id, "kind": kind, "session_id": session_id, "captured_at": captured_at,
        "content_type": content_type, "bytes": len(data), "sha256": sha, "object_name": name,
        "source": json.dumps(extra.get("source", {})), "meta": json.dumps(extra.get("meta", {}))})
    return JSONResponse({"stored": True, "item": _archive_row(row, with_text=False)}, status_code=201)


@_authenticate
async def archive_item(request, side, payload):
    if (refused := _only_outside(side)):
        return refused
    query = request.query_params
    paged = 'from_char' in query or 'count' in query
    if paged:
        try:
            limits = archive_reads.settings(request.app.state.config.runtime)
        except (KeyError, ValueError) as error:
            return JSONResponse({'error': f'archive read configuration: {error}'}, status_code=503)
        try:
            start, count = int(query['from_char']), int(query['count'])
            limit = request.app.state.config.runtime['shown_chars']
            if type(limit) is not int or limit < 1:
                raise ValueError('runtime shown_chars must be a positive integer')
            if not 0 <= start < 2147483647 or not 1 <= count <= min(limit, 2147483647):
                raise ValueError('from_char must be nonnegative and count must fit runtime shown_chars')
        except (KeyError, ValueError) as error:
            return JSONResponse({'error': str(error)}, status_code=400)
        async def page(c):
            await archive_reads.deadline(c, limits)
            return await c.fetchrow(
                f'SELECT {archive_reads.projection("$4")}, length(text_body) AS text_chars, '
                'substr(text_body, $2::int, $3::int) AS text_body FROM being.archive WHERE local_id=$1',
                request.path_params['local_id'], start + 1, count, limits['metadata_bytes'])
        try:
            row = await _run(request, side, page)
            archive_reads.check([row] if row is not None else [], limits)
        except archive_reads.ArchiveReadLimit as error:
            return JSONResponse({'error': str(error)}, status_code=413)
        except asyncpg.QueryCanceledError as error:
            return JSONResponse({'error': f'archive read canceled (archive_read_limits.statement_timeout_ms={limits["statement_timeout_ms"]}): {error}'}, status_code=503)
    else:
        row = await _existing(request, side, request.path_params["local_id"])
    if row is None:
        return JSONResponse({"error": "no such item"}, status_code=404)
    item = _archive_row(row)
    if paged:
        item.update(text_chars=row['text_chars'], from_char=start, count=count)
    return JSONResponse({"item": item})


@_authenticate
async def archive_find(request, side, payload):
    """The outside's own look through its archive: items matching all given filters (text in the item, its kind, its
    session), newest first, a page at a time, without their text; `earlier` continues the listing."""
    if (refused := _only_outside(side)):
        return refused
    query, kind, sid, before = (payload.get(k) for k in ("query", "kind", "session_id", "before"))
    if before is not None and not isinstance(before, int):
        return JSONResponse({"error": "before must be the `earlier` value of a previous page"}, status_code=400)

    try:
        limits = archive_reads.settings(request.app.state.config.runtime)
    except (KeyError, ValueError) as error:
        return JSONResponse({'error': f'archive read configuration: {error}'}, status_code=503)
    async def find(c):
        await archive_reads.deadline(c, limits)
        return await c.fetch(
            f"SELECT {archive_reads.projection('$6')}, nullif(length(text_body), 0) AS text_chars "
            "FROM being.archive WHERE ($1::text IS NULL OR text_body ILIKE '%' || $1 || '%' "
            "OR source::text ILIKE '%' || $1 || '%' OR meta::text ILIKE '%' || $1 || '%') "
            "AND ($2::text IS NULL OR kind = $2) AND ($3::bigint IS NULL OR session_id = $3) "
            "AND ($4::bigint IS NULL OR id < $4) ORDER BY id DESC LIMIT $5", query, kind, sid, before,
            limits['page_items'], limits['metadata_bytes'])
    try:
        rows = await _run(request, side, find)
        archive_reads.check(rows, limits)
    except archive_reads.ArchiveReadLimit as error:
        return JSONResponse({'error': str(error)}, status_code=413)
    except asyncpg.QueryCanceledError as error:
        return JSONResponse({'error': f'archive read canceled (archive_read_limits.statement_timeout_ms={limits["statement_timeout_ms"]}): {error}'}, status_code=503)
    items = [{**_archive_row(r, with_text=False), "text_chars": r["text_chars"]} for r in rows]
    return JSONResponse({"items": items, "earlier": rows[-1]["id"] if len(rows) == limits['page_items'] else None})


@_authenticate
async def read_blob(request, side, payload):
    """An archived file's bytes, from the bucket, checked against its SHA-256; for media the outside no longer
    holds locally."""
    if (refused := _only_outside(side)):
        return refused
    row = await _existing(request, side, request.path_params["local_id"])
    if row is None or row["object_name"] is None:
        return JSONResponse({"error": "no such file item"}, status_code=404)
    bucket = request.app.state.bucket
    if bucket is None:
        return JSONResponse({"error": "this API has no bucket credentials"}, status_code=503)
    try:
        data = await asyncio.to_thread(bucket.read, row["object_name"])
    except StorageError as e:
        return JSONResponse({"error": str(e)}, status_code=502)
    if hashlib.sha256(data).hexdigest() != row["sha256"]:
        return JSONResponse({"error": f"{row['object_name']} does not match its recorded SHA-256"}, status_code=500)
    return Response(data, media_type=row["content_type"])


# The inside's own reads (docs/BEINGS.md): its store, read-only and without the private archive; and the private
# archive, through a search that is written into the dialogue before anything else happens with it.

def _plain(value):
    from datetime import date, datetime
    from decimal import Decimal
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


@_authenticate
async def store_query(request, side, payload):
    if side != "inside":
        return JSONResponse({"error": "only the inside reads its store this way"}, status_code=403)
    sql = payload.get("sql")
    params = payload.get("params")
    if not isinstance(sql, str) or not sql.strip():
        return JSONResponse({"error": "sql must be a non-empty string"}, status_code=400)
    if params is None:
        params = []
    if not isinstance(params, list):
        return JSONResponse({"error": "params must be a list when supplied"}, status_code=400)
    state = request.app.state
    conn = await state.pool.acquire()
    try:
        async with conn.transaction(readonly=True):
            await conn.execute(f'SET LOCAL ROLE "{state.config.roles["reader"]}"')
            await conn.execute("SET LOCAL statement_timeout = '30s'")
            rows = await conn.fetch(sql, *params)
    except asyncpg.PostgresError as e:
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=400)
    finally:
        await state.pool.release(conn)
    return JSONResponse({"rows": [{k: _plain(v) for k, v in r.items()} for r in rows], "count": len(rows)})


@_authenticate
async def archive_search(request, side, payload):
    """The inside's search of its private archive. The query and a listing of what was found (each item's ID, kind,
    time, size and the passage around its first match) are written into the open session's dialogue as the
    inside's turn, which wakes the outside; the inside sees them there, beside its outside's reply, and nowhere
    else. Items are read whole by ID (GET /archive/items/<id>, the outside's read_archive_item)."""
    if side != "inside":
        return JSONResponse({"error": "only the inside searches the private archive this way"}, status_code=403)
    query, sid = payload.get("query"), payload.get("session_id")
    if not isinstance(query, str) or not query.strip() or not isinstance(sid, int):
        return JSONResponse({"error": "query (text) and session_id (an open session) are required"}, status_code=400)

    async def search(c):
        return await c.fetch(
            "SELECT * FROM being.archive WHERE text_body ILIKE '%' || $1 || '%' OR kind = $1 "
            "OR source::text ILIKE '%' || $1 || '%' OR meta::text ILIKE '%' || $1 || '%' ORDER BY captured_at", query)
    rows = await _run(request, "outside", search)
    around = request.app.state.config.runtime["archive_passage_chars"]
    found = []
    for r in rows:
        item = _archive_row(r)
        line = (f"- {item['local_id']} ({item['kind']}, captured {item['captured_at']}, {item['bytes']} bytes"
                + (f", file {item['object_name']}" if item["object_name"] else "") + ")")
        text = item["text"]
        if text is not None:
            at = text.lower().find(query.lower())
            if at < 0:
                line += f", matched in its kind, source or description; it begins: {text[:2 * around]!r}"
            else:
                start, end = max(0, at - around), min(len(text), at + len(query) + around)
                line += (f", {len(text)} characters, the match at character {at}: "
                         f"{'…' if start else ''}{text[start:end]}{'…' if end < len(text) else ''}")
        found.append(line)
    body = (f"I searched my private archive myself for {query!r} and found {len(rows)} item(s). Outside, this is "
            "for you to see before I do anything with it; reply with anything I should know about these. Each item "
            f"is listed with the passage around its first match, {around} characters either side (the setting "
            "archive_passage_chars); read_archive_item reads any of them whole, by its ID.\n\n"
            + ("\n".join(found) if found else "(nothing)"))
    turn = await _run(request, "inside", lambda c: c.fetchrow(
        "INSERT INTO being.dialogue (session_id, speaker, body, refs) VALUES ($1, 'inside', $2, $3::jsonb) RETURNING *",
        sid, body, json.dumps({"archive_search": query, "found": [r["local_id"] for r in rows]})))
    return JSONResponse({"turn": _turn(turn), "found": len(rows)}, status_code=201)


async def listen(config: Config, dialogue: Dialogue, ready: asyncio.Event) -> None:
    """Keeps a LISTEN connection open, reconnecting whenever Postgres drops it. After each reconnect it wakes
    every waiting request, so a turn stored while the listener was down is still found."""
    log = logging.getLogger("apis.being.listen")
    while True:
        try:
            conn = await asyncpg.connect(config.dsn)
        except (OSError, asyncpg.PostgresError) as e:
            log.error("LISTEN connection failed, retrying in 5 s: %s: %s", type(e).__name__, e)
            await asyncio.sleep(5)
            continue
        lost = asyncio.Event()
        conn.add_termination_listener(lambda _c: lost.set())
        try:
            await conn.add_listener(config.channel, dialogue.notified)
            await conn.add_listener(config.queue_channel, dialogue.notified)
            ready.set()
            dialogue.notified()
            log.info("listening on %s", config.channel)
            await lost.wait()
            log.error("LISTEN connection lost; reconnecting")
        except (OSError, asyncpg.PostgresError) as e:
            log.error("LISTEN failed, reconnecting: %s: %s", type(e).__name__, e)
        finally:
            if not conn.is_closed():
                await conn.close()
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app: Starlette):
    config = Config()
    app.state.config = config
    app.state.dialogue = Dialogue()
    app.state.bucket = bucket_from_credentials(config.being)
    app.state.pool = await asyncpg.create_pool(config.dsn, min_size=1, max_size=10)
    ready = asyncio.Event()
    listener = asyncio.create_task(listen(config, app.state.dialogue, ready))
    await asyncio.wait_for(ready.wait(), 30)
    try:
        yield
    finally:
        listener.cancel()
        await app.state.pool.close()


app = Starlette(lifespan=lifespan, routes=[
    Route("/sessions", start_session, methods=["POST"]),
    Route("/sessions/{sid:int}", read_session, methods=["GET"]),
    Route("/sessions/{sid:int}/end", end_session, methods=["POST"]),
    Route("/sessions/{sid:int}/turns", post_turn, methods=["POST"]),
    Route("/turns", wait_turns, methods=["GET"]),
    Route("/dialogue", send_dialogue, methods=["POST"]),
    Route("/dialogue", read_dialogue, methods=["GET"]),
    Route("/dialogue/{id:int}", read_dialogue, methods=["GET"]),
    Route("/loop_turns", record_loop_turn, methods=["POST"]),
    Route("/queue", enqueue, methods=["POST"]),
    Route("/work/claim", claim_work, methods=["POST"]),
    Route("/tool-grants", tool_grants, methods=["GET"]),
    Route("/work/{wid:int}/append", append_work, methods=["POST"]),
    Route("/work/{wid:int}/finish", finish_work, methods=["POST"]),
    Route("/work/{wid:int}", read_work, methods=["GET"]),
    Route("/summaries", list_summaries, methods=["GET"]),
    Route("/schedule", add_schedule, methods=["POST"]),
    Route("/schedule", list_schedule, methods=["GET"]),
    Route("/schedule/{sid:int}/sent", schedule_sent, methods=["POST"]),
    Route("/schedule/{sid:int}/cancel", cancel_schedule, methods=["POST"]),
    Route("/summaries", add_summary, methods=["POST"]),
    Route("/archive/items", archive_text, methods=["POST"]),
    Route("/archive/items/{local_id}", archive_item, methods=["GET"]),
    Route("/archive/blobs/{local_id}", archive_blob, methods=["PUT"]),
    Route("/archive/blobs/{local_id}", read_blob, methods=["GET"]),
    Route("/archive/search", archive_search, methods=["POST"]),
    Route("/archive/find", archive_find, methods=["POST"]),
    Route("/store/query", store_query, methods=["POST"]),
])
