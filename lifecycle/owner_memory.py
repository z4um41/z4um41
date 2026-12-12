"""Read-only owner inspection for durable shared-memory embedding results (#97)."""
from __future__ import annotations

import json

from apis.model import tools as tool_ledger


PAGE = 50


async def _owner_memory(memory_conn) -> None:
    identity = await memory_conn.fetchrow("SELECT current_user AS role, current_database() AS database")
    if (identity["role"], identity["database"]) != ("zaum_memory_owner", "zaum_memory"):
        raise PermissionError("memory inspection requires the zaum_memory_owner role on zaum_memory")


def _plain(row) -> dict:
    out = {}
    for k, v in dict(row).items():
        if hasattr(v, "isoformat"):
            v = v.isoformat()
        elif k == "result" and isinstance(v, str):
            v = json.loads(v)
        out[k] = v
    return out


async def inspect_room(memory_conn, room_id: str, before: int = None) -> dict:
    """One room's stored chunks, newest first, PAGE at a time, with Matrix provenance and the indexer's progress.
    `earlier` is the cursor for the next page (chunk ids are unique, so pages never skip or repeat)."""
    await _owner_memory(memory_conn)
    room = await memory_conn.fetchrow("SELECT room_id, label, first_seen_at, back_done FROM memory.rooms "
                                      "WHERE room_id = $1", room_id)
    chunks = await memory_conn.fetch(
        "SELECT id, event_id, chunk_no, of_chunks, sender, sent_at, thread, reply_to, text, model, indexed_at "
        "FROM memory.chunks WHERE room_id = $1 AND ($2::bigint IS NULL OR id < $2) ORDER BY id DESC LIMIT $3",
        room_id, before, PAGE)
    return {"room": _plain(room) if room else None, "chunks": [_plain(c) for c in chunks],
            "earlier": str(chunks[-1]["id"]) if len(chunks) == PAGE else None}


def parse_cursor(cursor: str):
    """'o:<created microseconds>:<operation>' pages receipts; 's:<search id>' pages searches."""
    if cursor is None:
        return None, None
    kind, _, rest = cursor.partition(":")
    if kind == "o":
        us, _, operation = rest.partition(":")
        if us.isdigit() and operation:
            return "operations", (int(us), operation)
    if kind == "s" and rest.isdigit():
        return "searches", int(rest)
    raise ValueError("a memory-operations cursor is the earlier_operations or earlier_searches value shown")


async def list_operations(memory_conn, being: str, cursor: str = None) -> dict:
    """A being's (or memory-indexer's) embedding receipts and its searches, newest first, PAGE at a time: the index
    the owner picks an operation from for inspect-memory-operation. Receipts page by (created time, operation id) so
    timestamp ties neither skip nor repeat; searches page by id. A cursor continues just its own list."""
    await _owner_memory(memory_conn)
    which, after = parse_cursor(cursor)
    out = {}
    if which in (None, "operations"):
        us, op = after if which == "operations" else (None, None)
        ops = await memory_conn.fetch(
            "SELECT o.operation, o.side, o.admission_id, o.state, o.error, o.created_at, o.finished_at, "
            "(extract(epoch FROM o.created_at) * 1000000)::bigint AS created_us, "
            "(SELECT count(*) FROM memory.embedding_operation_chunks c WHERE c.operation = o.operation) AS chunks "
            "FROM memory.embedding_operations o WHERE o.being = $1 AND ($2::bigint IS NULL OR "
            "((extract(epoch FROM o.created_at) * 1000000)::bigint, o.operation) < ($2::bigint, $3::text)) "
            "ORDER BY o.created_at DESC, o.operation DESC LIMIT $4", being, us, op, PAGE)
        out["operations"] = [{k: v for k, v in _plain(o).items() if k != "created_us"} for o in ops]
        out["earlier_operations"] = (f"o:{ops[-1]['created_us']}:{ops[-1]['operation']}" if len(ops) == PAGE
                                     else None)
    if which in (None, "searches"):
        searches = await memory_conn.fetch(
            "SELECT id, at, side, query, rooms, returned FROM memory.searches WHERE being = $1 "
            "AND ($2::bigint IS NULL OR id < $2) ORDER BY id DESC LIMIT $3",
            being, after if which == "searches" else None, PAGE)
        out["searches"] = [_plain(s) for s in searches]
        out["earlier_searches"] = f"s:{searches[-1]['id']}" if len(searches) == PAGE else None
    return out


async def inspect_operation(model_conn, memory_conn, *, being: str, operation: str) -> dict:
    """Return one saved result and its source provenance; never changes memory or ledger state."""
    await _owner_memory(memory_conn)
    model_role = await model_conn.fetchval("SELECT current_user")
    if model_role != "zaum_models":
        raise PermissionError("memory inspection requires the owner model-ledger connection as zaum_models")

    row = await memory_conn.fetchrow(
        "SELECT operation, being, side, request_sha256, admission_id, state, result, error, created_at, finished_at "
        "FROM memory.embedding_operations WHERE being = $1 AND operation = $2", being, operation)
    if row is None:
        raise LookupError(f"no memory embedding operation {operation!r} for {being}")
    sources = await memory_conn.fetch(
        "SELECT refs.event_id, refs.chunk_no, chunks.room_id, chunks.sender, chunks.sent_at, chunks.thread, "
        "chunks.reply_to, chunks.text, chunks.model, chunks.indexed_at "
        "FROM memory.embedding_operation_chunks refs LEFT JOIN memory.chunks chunks "
        "ON chunks.event_id = refs.event_id AND chunks.chunk_no = refs.chunk_no "
        "WHERE refs.operation = $1 ORDER BY refs.event_id, refs.chunk_no", operation)
    result = row["result"]
    if isinstance(result, str):
        result = json.loads(result)
    admission = await tool_ledger.status(model_conn, being=row["being"], side=row["side"],
                                         admission_id=row["admission_id"])
    return {
        "operation": row["operation"], "being": row["being"], "side": row["side"],
        "request_sha256": row["request_sha256"], "admission_id": row["admission_id"],
        "state": row["state"], "result": result, "error": row["error"],
        "created_at": row["created_at"].isoformat(),
        "finished_at": None if row["finished_at"] is None else row["finished_at"].isoformat(),
        "source_chunks": [{**dict(source),
                           "sent_at": None if source["sent_at"] is None else source["sent_at"].isoformat(),
                           "indexed_at": None if source["indexed_at"] is None else source["indexed_at"].isoformat(),
                           "present": source["room_id"] is not None} for source in sources],
        "model_admission": admission,
    }
