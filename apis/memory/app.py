"""ЗАУМ's shared memory: what has been said in Matrix, searchable by meaning, within what the asker may see.

Shared memory is Matrix itself (docs/BEINGS.md, "Memory"). An indexer reads every message in the rooms its own
Matrix account is a member of, cuts long ones into chunks, embeds each with a model on this host, and stores it with
its provenance: room, event, sender, time, thread. Saying something in Matrix is writing to shared memory; there is
no other write. A room the indexer has not been invited to is not in shared memory.

POST /search is signed by a being's side, like the other APIs. The query is embedded by the same local model and
matched only against explicitly granted rooms for the authenticated side, intersected with that side's current
Matrix membership. Grants and membership are read at each search; neither another side nor room membership
alone supplies memory authority.
Every search is recorded with who asked and which rooms it could reach.

An inside or outside may separately index and search only its own being's
continuous dialogue. The indexer reads canonical rows from that being's
store under a dialogue-only PostgreSQL role; the caller cannot provide
message contents. The source is not a Matrix room, has no caller-selected
scope, and is partitioned by the verified `(being, side)` request identity.
Matrix room grants do not authorize or expose these private dialogue chunks.

Not built yet: that a being's ancestors and the operator see beneath them, and refusing a being marked removed
(both need the registry); each room's history-visibility setting, which is treated as shared.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import asyncpg
import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

import runtime_config
from apis.model.app import Callers
from apis import refusals
from client.signing import Refused
from apis.memory.grants import GrantDenied, read_grant
from apis.memory import embedding
from apis.model import allowances as model_allowances
from apis.model import tools as tool_ledger
from client.client import memory_operation_id

log = logging.getLogger("apis.memory")
OPERATION = re.compile(r"[A-Za-z0-9._:-]{1,200}")
DIALOGUE_PAGE = 100


class EmbeddingOperationPending(RuntimeError):
    """An embedding operation may have started, so it must not be dispatched again automatically."""


class EmbeddingOperationConflict(ValueError):
    """A durable operation key was reused for another caller or request."""


def pieces(text: str, size: int) -> list[str]:
    """A message as chunks of at most `size` characters, cut at paragraph, then sentence, then word boundaries."""
    text = text.strip()
    out = []
    while len(text) > size:
        cut = max(text.rfind("\n\n", 0, size), text.rfind("\n", 0, size))
        if cut < size // 2:
            cut = max(text.rfind(". ", 0, size), text.rfind("? ", 0, size), text.rfind("! ", 0, size)) + 1
        if cut < size // 2:
            cut = text.rfind(" ", 0, size)
        if cut < size // 2:
            cut = size
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    return [p for p in out + [text] if p]


def vector(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"


def own_dialogue_scope(being: str) -> str:
    """A private source namespace that cannot be selected through Matrix room grants."""
    if not isinstance(being, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", being):
        raise ValueError("invalid authenticated being name")
    return f"being-dialogue:{being}"


def own_dialogue_event_id(being: str, event_id: str) -> str:
    match = re.fullmatch(r"\$dialogue-([1-9][0-9]*)", event_id) if isinstance(event_id, str) else None
    if match is None:
        raise ValueError("own-dialogue source ID must be a stored dialogue event")
    own_dialogue_scope(being)
    return f"$being-dialogue:{being}:{match.group(1)}"


class Memory:
    def __init__(self) -> None:
        self.cfg = runtime_config.installation()["memory"]
        embedding.validate(self.cfg['embedding_limits'])
        beings = Path(os.environ["MEMORY_API_BEINGS_DIR"])
        self.callers = Callers(beings)
        self.beings = beings
        self.known_beings = {being for being, _ in self.callers.by_key.values()}
        self.dialogue_databases = self.cfg.get("dialogue_databases", {})
        if (not isinstance(self.dialogue_databases, dict)
                or any(not isinstance(k, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", k)
                       or not isinstance(v, str) or v != k
                       for k, v in self.dialogue_databases.items())):
            raise ValueError("memory dialogue_databases must map a being only to its same-named database")
        if set(self.dialogue_databases) - self.known_beings:
            raise ValueError("memory dialogue_databases names a being without an installed signing key")
        token = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "matrix-token").read_text().strip()
        self.matrix = httpx.AsyncClient(base_url=self.cfg["homeserver"] + "/_matrix/client/v3",
                                        headers={"Authorization": f"Bearer {token}"}, timeout=90)
        self.embedder = httpx.AsyncClient(timeout=self.cfg['embedding_limits']['timeout_s'])
        self.pool: asyncpg.Pool = None
        self.ledger_pool: asyncpg.Pool = None
        self.dialogue_pools: dict[str, asyncpg.Pool] = {}
        self.dialogue_pool_lock = asyncio.Lock()

    async def dialogue_pool(self, being: str) -> asyncpg.Pool:
        """Read one being's canonical dialogue through its narrowly granted DB role."""
        if not isinstance(being, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", being):
            raise ValueError("invalid authenticated being name")
        if being not in self.known_beings:
            raise ValueError("unknown authenticated being")
        database = self.dialogue_databases.get(being)
        if database is None:
            raise ValueError(f"no authoritative dialogue database is configured for {being}")
        async with self.dialogue_pool_lock:
            if being not in self.dialogue_pools:
                role = f"{being}_memory_reader"

                async def read_only(conn):
                    await conn.execute(f'SET ROLE "{role}"')

                self.dialogue_pools[being] = await asyncpg.create_pool(
                    os.environ["MEMORY_API_DSN"], database=database, min_size=1, max_size=2, init=read_only)
            return self.dialogue_pools[being]

    async def read_dialogue(self, being: str, after: int = 0) -> list[dict]:
        """Read one bounded page of canonical continuous dialogue rows from this source."""
        source = await self.dialogue_pool(being)
        async with source.acquire() as conn:
            rows = await conn.fetch("SELECT id, speaker, created_at, body FROM being.dialogue "
                                    "WHERE session_id IS NULL AND id > $1 ORDER BY id LIMIT $2", after,
                                    DIALOGUE_PAGE)
        return [{"event_id": f"$dialogue-{row['id']}", "speaker": row["speaker"],
                 "sent_at": row["created_at"].isoformat(), "body": row["body"]} for row in rows]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await embedding.embed(self.embedder, self.cfg['embeddings_url'], texts,
                                     self.cfg['embedding_limits'])

    async def settle_embedding(self, *, being: str, side: str, admission_id: int) -> None:
        """Settle a saved result known, unless the owner has already reconciled it as lost."""
        async with self.ledger_pool.acquire() as ledger:
            status = await tool_ledger.status(ledger, being=being, side=side, admission_id=admission_id)
            if status["state"] == "reconciled":
                receipt = status["reconciliation"]
                if receipt is None or receipt["resolution"] != "known":
                    raise EmbeddingOperationPending(
                        f"saved embedding result conflicts with owner reconciliation for admission {admission_id}")
                return
            settled = await tool_ledger.finish(ledger, being=being, side=side, admission_id=admission_id,
                                               outcome="known", usd=None)
            if settled["state"] == "reconciled":
                status = await tool_ledger.status(ledger, being=being, side=side, admission_id=admission_id)
                receipt = status["reconciliation"]
                if receipt is None or receipt["resolution"] != "known":
                    raise EmbeddingOperationPending(
                        f"saved embedding result conflicts with owner reconciliation for admission {admission_id}")

    async def run_embedding(self, *, being: str, side: str, operation: str, request: dict, texts: list[str],
                            complete, chunk_inputs: list[tuple[str, int]] = None, chunk_source: str = None, work_ref: str = None):
        """Admit once, persist the completed result before settlement, and refuse to repeat uncertain dispatches."""
        if not isinstance(operation, str) or not OPERATION.fullmatch(operation):
            raise ValueError("embedding operation must be 1 to 200 URL-safe operation characters")
        if side not in ("inside", "outside", "service") or (side == "service") != (being == "memory-indexer"):
            raise ValueError("invalid memory embedding subject")
        if chunk_inputs is not None:
            if chunk_source == "matrix" and (being != "memory-indexer" or side != "service"):
                raise ValueError("only memory-indexer/service may bind Matrix source chunks")
            if chunk_source == "own-dialogue" and (being == "memory-indexer" or side not in ("inside", "outside")):
                raise ValueError("own-dialogue chunks require an authenticated being side")
            if chunk_source not in ("matrix", "own-dialogue"):
                raise ValueError("source chunk embeddings require an explicit source kind")
        request_body = {"model": self.cfg["embedding_model"], "request": request, "texts": texts}
        fingerprint = hashlib.sha256(json.dumps(request_body, ensure_ascii=False, sort_keys=True,
                                                separators=(",", ":")).encode()).hexdigest()
        admission_id = None
        cached = None
        cached_state = None
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", operation)
                if chunk_inputs:
                    for event_id, chunk_no in sorted(set(chunk_inputs)):
                        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                                           f"memory-chunk:{event_id}:{chunk_no}")
                    linked = await conn.fetchrow(
                        """SELECT o.operation, o.state, o.admission_id FROM memory.embedding_operation_chunks ch
                           JOIN memory.embedding_operations o USING (operation)
                           WHERE ch.operation <> $1
                             AND (ch.event_id, ch.chunk_no) IN (SELECT * FROM unnest($2::text[], $3::integer[]))
                           ORDER BY o.created_at LIMIT 1""",
                        operation, [event_id for event_id, _ in chunk_inputs],
                        [chunk_no for _, chunk_no in chunk_inputs])
                    if linked is not None:
                        raise EmbeddingOperationPending(
                            f"source chunks are held by {linked['state']} operation {linked['operation']}; "
                            f"admission {linked['admission_id']} needs inspection")
                saved = await conn.fetchrow("SELECT * FROM memory.embedding_operations WHERE operation = $1 FOR UPDATE",
                                            operation)
                if saved is not None:
                    if (saved["being"], saved["side"], saved["request_sha256"]) != (being, side, fingerprint):
                        raise EmbeddingOperationConflict("embedding operation key was reused for a different identity or input")
                    admission_id = saved["admission_id"]
                    if work_ref is not None:
                        async with self.ledger_pool.acquire() as ledger:
                            receipt = await tool_ledger.status(ledger, being=being, side=side, admission_id=admission_id)
                        if receipt['work_ref'] != work_ref:
                            raise EmbeddingOperationConflict("embedding operation belongs to different or unattributed work")
                    cached_state = saved["state"]
                    if cached_state in ("stored", "finished"):
                        cached = json.loads(saved["result"]) if isinstance(saved["result"], str) else saved["result"]
                    else:
                        raise EmbeddingOperationPending(
                            f"embedding operation {operation} is {cached_state}; admission {admission_id} needs inspection")
                else:
                    async with self.ledger_pool.acquire() as ledger:
                        admission = await tool_ledger.admit(
                            ledger, being=being, side=side, kind="embedding",
                            longest_s=self.cfg["embedding_limits"]["timeout_s"],
                            operation=memory_operation_id("embedding-admission", operation, fingerprint), work_ref=work_ref)
                    admission_id = admission["admission"]
                    await conn.execute(
                        "INSERT INTO memory.embedding_operations (operation, being, side, request_sha256, admission_id, state) "
                        "VALUES ($1,$2,$3,$4,$5,'starting')", operation, being, side, fingerprint, admission_id)
                    if chunk_inputs:
                        await conn.executemany(
                            "INSERT INTO memory.embedding_operation_chunks (operation, event_id, chunk_no) "
                            "VALUES ($1,$2,$3)", [(operation, event_id, chunk_no)
                                                   for event_id, chunk_no in chunk_inputs])
        if cached is not None:
            await self.settle_embedding(being=being, side=side, admission_id=admission_id)
            if cached_state == "stored":
                async with self.pool.acquire() as conn:
                    await conn.execute("UPDATE memory.embedding_operations SET state = 'finished', "
                                       "finished_at = clock_timestamp() WHERE operation = $1 AND state = 'stored'",
                                       operation)
            return cached, True
        try:
            async with self.ledger_pool.acquire() as ledger:
                await tool_ledger.start(ledger, being=being, side=side, admission_id=admission_id)
        except model_allowances.Refused as error:
            # A refusal is pre-dispatch only if the ledger still says `admitted`. If start committed but its
            # acknowledgement was lost, the authoritative state is started and we must keep the operation uncertain.
            async with self.ledger_pool.acquire() as ledger:
                status = await tool_ledger.status(ledger, being=being, side=side, admission_id=admission_id)
            if status["state"] == "admitted":
                async with self.pool.acquire() as conn:
                    await conn.execute("DELETE FROM memory.embedding_operations WHERE operation = $1 "
                                       "AND admission_id = $2 AND state = 'starting'", operation, admission_id)
                raise
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE memory.embedding_operations SET state = 'uncertain', error = $2 "
                                   "WHERE operation = $1 AND state = 'starting'", operation,
                                   f"start acknowledgement refused after ledger entered {status['state']}: {error}"[:2000])
            if status["state"] in ("started", "uncertain"):
                async with self.ledger_pool.acquire() as ledger:
                    await tool_ledger.finish(ledger, being=being, side=side, admission_id=admission_id,
                                             outcome="uncertain", usd=None)
            raise EmbeddingOperationPending(
                f"embedding operation {operation} may have started; admission {admission_id} needs inspection") from error
        try:
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE memory.embedding_operations SET state = 'started' "
                                   "WHERE operation = $1 AND state = 'starting'", operation)
            vectors = await self.embed(texts)
            async with self.pool.acquire() as conn:
                async with conn.transaction():
                    saved = await conn.fetchrow("SELECT state FROM memory.embedding_operations "
                                                "WHERE operation = $1 FOR UPDATE", operation)
                    if saved is None or saved["state"] != "started":
                        raise EmbeddingOperationPending(f"embedding operation {operation} no longer owns its dispatch")
                    result = await complete(conn, vectors)
                    await conn.execute("UPDATE memory.embedding_operations SET state = 'stored', result = $2::jsonb "
                                       "WHERE operation = $1", operation,
                                       json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        except Exception as error:
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE memory.embedding_operations SET state = 'uncertain', error = $2 "
                                   "WHERE operation = $1 AND state IN ('starting', 'started')",
                                   operation, f"{type(error).__name__}: {error}"[:2000])
            async with self.ledger_pool.acquire() as ledger:
                status = await tool_ledger.status(ledger, being=being, side=side, admission_id=admission_id)
                if status["state"] in ("started", "uncertain"):
                    await tool_ledger.finish(ledger, being=being, side=side, admission_id=admission_id,
                                             outcome="uncertain", usd=None)
            raise EmbeddingOperationPending(
                f"embedding operation {operation} has an uncertain outcome; admission {admission_id} "
                "is retained for owner inspection and reconciliation") from error
        await self.settle_embedding(being=being, side=side, admission_id=admission_id)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE memory.embedding_operations SET state = 'finished', "
                               "finished_at = clock_timestamp() WHERE operation = $1 AND state = 'stored'", operation)
        return result, False

    async def get(self, path: str, **params) -> dict:
        r = await self.matrix.get(path, params=params)
        if r.status_code != 200:
            raise RuntimeError(f"Matrix GET {path}: HTTP {r.status_code}: {r.text[:300]}")
        return r.json()

    # The indexer.

    async def store(self, room_id: str, events: list[dict]) -> int:
        """Embeds and stores the text messages among `events` that are not stored yet; returns how many chunks."""
        wanted = []
        for e in events:
            content = e.get("content") or {}
            relates = content.get("m.relates_to") or {}
            if e.get("type") != "m.room.message" or relates.get("rel_type") == "m.replace":
                continue
            body = content.get("body")
            if not isinstance(body, str) or not body.strip():
                continue
            wanted.append((e, relates, pieces(body, self.cfg["chunk_chars"])))
        if not wanted:
            return 0
        async with self.pool.acquire() as c:
            have = {(r["event_id"], r["chunk_no"]) for r in await c.fetch("SELECT event_id, chunk_no FROM memory.chunks WHERE event_id = ANY($1)",
                                                         [e["event_id"] for e, _, _ in wanted])}
        rows = [(e, relates, i, len(parts), text) for e, relates, parts in wanted
                for i, text in enumerate(parts)]
        missing_rows = [row for row in rows if (row[0]["event_id"], row[2]) not in have]
        stored, batch = 0, self.cfg["embed_batch"]
        for start in range(0, len(missing_rows), batch):
            missing = missing_rows[start:start + batch]
            row_payload = [{"event_id": row[0]["event_id"], "chunk_no": row[2], "of_chunks": row[3],
                            "sender": row[0]["sender"],
                            "sent_at": datetime.fromtimestamp(row[0]["origin_server_ts"] / 1000,
                                                               timezone.utc).isoformat(),
                            "thread": row[1].get("event_id") if row[1].get("rel_type") == "m.thread" else None,
                            "reply_to": (row[1].get("m.in_reply_to") or {}).get("event_id"), "text": row[4]}
                           for row in missing]
            request = {"kind": "index", "room_id": room_id, "rows": row_payload}
            operation = memory_operation_id("index", request)

            async def save_chunks(c, vectors):
                inserted = 0
                for (event, relation, chunk_no, chunk_count, text), emb in zip(missing, vectors, strict=True):
                    got = await c.fetchval(
                        """INSERT INTO memory.chunks (room_id, event_id, chunk_no, of_chunks, sender, sent_at, thread,
                           reply_to, text, model, embedding) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11::vector)
                           ON CONFLICT (event_id, chunk_no) DO NOTHING RETURNING id""",
                        room_id, event["event_id"], chunk_no, chunk_count, event["sender"],
                        datetime.fromtimestamp(event["origin_server_ts"] / 1000, timezone.utc),
                        relation.get("event_id") if relation.get("rel_type") == "m.thread" else None,
                        (relation.get("m.in_reply_to") or {}).get("event_id"), text,
                        self.cfg["embedding_model"], vector(emb))
                    inserted += int(got is not None)
                return {"stored": inserted}

            result, replayed = await self.run_embedding(
                being="memory-indexer", side="service", operation=operation, request=request,
                texts=[row[4] for row in missing], complete=save_chunks,
                chunk_inputs=[(row[0]["event_id"], row[2]) for row in missing], chunk_source="matrix")
            if not replayed:
                stored += result["stored"]
        return stored

    async def store_dialogue(self, being: str, side: str, messages: list[dict]) -> int:
        """Embed canonical messages read from this being's read-only source pool."""
        scope = own_dialogue_scope(being)
        if side not in ("inside", "outside"):
            raise ValueError("own-dialogue indexing requires an inside or outside caller")
        if not isinstance(messages, list) or len(messages) > 10000:
            raise ValueError("dialogue indexing requires at most 10000 messages")
        wanted = []
        seen_ids = set()
        for message in messages:
            if not isinstance(message, dict) or set(message) != {"event_id", "speaker", "sent_at", "body"}:
                raise ValueError("own-dialogue messages require event_id, speaker, sent_at and body")
            indexed_id = own_dialogue_event_id(being, message["event_id"])
            if indexed_id in seen_ids:
                raise ValueError("own-dialogue message IDs must be unique")
            seen_ids.add(indexed_id)
            if message["speaker"] not in ("inside", "outside"):
                raise ValueError("own-dialogue speaker must be inside or outside")
            if not isinstance(message["body"], str):
                raise ValueError("own-dialogue body must be text")
            try:
                sent_at = datetime.fromisoformat(message["sent_at"].replace("Z", "+00:00"))
            except (AttributeError, TypeError, ValueError) as error:
                raise ValueError("own-dialogue sent_at must be an ISO timestamp") from error
            if sent_at.tzinfo is None:
                raise ValueError("own-dialogue sent_at must include a timezone")
            if message["body"].strip():
                wanted.append((message, indexed_id, sent_at, pieces(message["body"], self.cfg["chunk_chars"])))
        if not wanted:
            return 0
        rows = [(message, event_id, sent_at, number, len(parts), text)
                for message, event_id, sent_at, parts in wanted
                for number, text in enumerate(parts)]
        async with self.pool.acquire() as conn:
            existing = await conn.fetch(
                """SELECT event_id, chunk_no, of_chunks, sender, sent_at, text FROM memory.chunks
                   WHERE room_id = $1 AND event_id = ANY($2)""",
                scope, [event_id for _, event_id, _, _ in wanted])
        expected = {(row[1], row[3]): (row[4], f"{being}:{row[0]['speaker']}", row[2], row[5]) for row in rows}
        for saved in existing:
            key = (saved["event_id"], saved["chunk_no"])
            if key not in expected or (saved["of_chunks"], saved["sender"], saved["sent_at"], saved["text"]) != expected[key]:
                raise ValueError("own-dialogue source content changed after indexing")
        have = {(row["event_id"], row["chunk_no"]) for row in existing}
        missing = [row for row in rows if (row[1], row[3]) not in have]
        if not missing:
            return 0
        stored, batch_size = 0, self.cfg["embed_batch"]
        for start in range(0, len(missing), batch_size):
            batch = missing[start:start + batch_size]
            row_payload = [{"event_id": row[1], "chunk_no": row[3], "of_chunks": row[4],
                            "speaker": row[0]["speaker"], "sent_at": row[2].isoformat(), "text": row[5]}
                           for row in batch]
            request = {"kind": "own-dialogue-index", "source": scope, "rows": row_payload}
            operation = memory_operation_id("own-dialogue-index", being, side, row_payload)

            async def save_chunks(conn, vectors):
                inserted = 0
                for row, values in zip(batch, vectors, strict=True):
                    message, event_id, sent_at, number, total, text = row
                    got = await conn.fetchval(
                        """INSERT INTO memory.chunks (room_id, event_id, chunk_no, of_chunks, sender, sent_at,
                           thread, reply_to, text, model, embedding) VALUES ($1,$2,$3,$4,$5,$6,NULL,NULL,$7,$8,$9::vector)
                           ON CONFLICT (event_id, chunk_no) DO NOTHING RETURNING id""",
                        scope, event_id, number, total, f"{being}:{message['speaker']}", sent_at, text,
                        self.cfg["embedding_model"], vector(values))
                    inserted += int(got is not None)
                return {"stored": inserted}

            result, replayed = await self.run_embedding(
                being=being, side=side, operation=operation, request=request,
                texts=[row[5] for row in batch], complete=save_chunks,
                chunk_inputs=[(row[1], row[3]) for row in batch], chunk_source="own-dialogue")
            if not replayed:
                stored += result["stored"]
        return stored

    async def index_dialogue(self, being: str, side: str) -> int:
        """Index every canonical continuous dialogue row, in bounded pages."""
        stored, after = 0, 0
        while True:
            messages = await self.read_dialogue(being, after)
            if not messages:
                break
            stored += await self.store_dialogue(being, side, messages)
            after = int(messages[-1]["event_id"].removeprefix("$dialogue-"))
            if len(messages) < DIALOGUE_PAGE:
                break
        return stored

    async def search_dialogue(self, being: str, side: str, query: str, count: int, operation: str,
                              exclude_event_ids: list[str], speaker: str = None) -> dict:
        """Search only the signed caller's own private dialogue source."""
        scope = own_dialogue_scope(being)
        if side not in ("inside", "outside"):
            raise ValueError("own-dialogue search requires an inside or outside caller")
        await self.index_dialogue(being, side)
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be some text")
        if type(count) is not int or not 1 <= count <= self.cfg["search_count_most"]:
            raise ValueError(f"count must be a whole number from 1 to {self.cfg['search_count_most']}")
        if not isinstance(exclude_event_ids, list) or len(exclude_event_ids) > 10000:
            raise ValueError("exclude_event_ids must be a list of stored dialogue event IDs")
        excluded = [own_dialogue_event_id(being, event_id) for event_id in exclude_event_ids]
        if speaker not in (None, "inside", "outside"):
            raise ValueError("speaker must be inside or outside")
        sender = f"{being}:{speaker}" if speaker is not None else None
        async with self.pool.acquire() as conn:
            indexed = await conn.fetchval("SELECT COUNT(*) FROM memory.chunks WHERE room_id = $1", scope)
        identity = f"{being}:{side}"
        if not indexed:
            return {"query": query, "as": identity, "source": "own-dialogue", "found": [], "indexed": 0}
        texts = [self.cfg["query_instruction"] + query]
        request = {"kind": "own-dialogue-search", "source": scope, "query": query, "count": count,
                   "exclude_event_ids": excluded, "speaker": speaker, "embedding_text": texts[0]}

        async def save_search(conn, vectors):
            [asked] = vectors
            rows = await conn.fetch(
                """SELECT id, event_id, sender, sent_at, text, model,
                          1 - (embedding <=> $1::vector) AS similarity
                   FROM memory.chunks WHERE room_id = $2 AND NOT (event_id = ANY($3))
                     AND ($4::text IS NULL OR sender = $4)
                   ORDER BY embedding <=> $1::vector LIMIT $5""",
                vector(asked), scope, excluded, sender, count)
            await conn.execute(
                "INSERT INTO memory.searches (being, side, query, rooms, returned) VALUES ($1,$2,$3,$4,$5)",
                being, side, query, [scope], [row["id"] for row in rows])
            found = []
            for row in rows:
                match = re.fullmatch(r"\$being-dialogue:[a-z0-9][a-z0-9_-]{0,63}:([1-9][0-9]*)", row["event_id"])
                if match is None:
                    raise ValueError("stored own-dialogue chunk has invalid source provenance")
                found.append({"event_id": f"$dialogue-{match.group(1)}", "sender": row["sender"],
                              "sent_at": row["sent_at"].isoformat(timespec="seconds"), "text": row["text"],
                              "similarity": round(float(row["similarity"]), 3), "embedded_by": row["model"]})
            return {"query": query, "as": identity, "source": "own-dialogue", "found": found,
                    "indexed": indexed}

        return (await self.run_embedding(being=being, side=side, operation=operation, request=request,
                                         texts=texts, complete=save_search))[0]

    async def settle_stored_embeddings(self) -> None:
        """Settle already-persisted results after a lost ledger acknowledgement; never calls the embedder."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT operation, being, side, admission_id FROM memory.embedding_operations "
                                    "WHERE state = 'stored' ORDER BY created_at LIMIT 100")
        for row in rows:
            await self.settle_embedding(being=row["being"], side=row["side"], admission_id=row["admission_id"])
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE memory.embedding_operations SET state = 'finished', "
                                   "finished_at = clock_timestamp() WHERE operation = $1 AND state = 'stored'",
                                   row["operation"])

    async def label(self, room_id: str) -> str:
        for event, key in (("m.room.canonical_alias", "alias"), ("m.room.name", "name")):
            with contextlib.suppress(RuntimeError):
                found = (await self.get(f"/rooms/{quote(room_id, safe='')}/state/{event}")).get(key)
                if found:
                    return found
        return room_id

    async def read_back(self, room_id: str) -> None:
        """Reads a room's history backwards from where it was first seen, to its start, a page at a time."""
        while True:
            async with self.pool.acquire() as c:
                row = await c.fetchrow("SELECT back_token, back_done FROM memory.rooms WHERE room_id = $1", room_id)
            if row["back_done"]:
                return
            params = {"dir": "b", "limit": str(self.cfg["history_page"])}
            if row["back_token"]:
                params["from"] = row["back_token"]
            page = await self.get(f"/rooms/{quote(room_id, safe='')}/messages", **params)
            stored = await self.store(room_id, page.get("chunk") or [])
            done = not page.get("end") or not page.get("chunk")
            async with self.pool.acquire() as c:
                await c.execute("UPDATE memory.rooms SET back_token = $2, back_done = $3 WHERE room_id = $1",
                                room_id, page.get("end"), done)
            log.info("read back in %s: %d chunk(s) stored%s", room_id, stored, "; its start is reached" if done else "")

    async def index(self) -> None:
        """Runs on: joins rooms it is invited to, stores what is said in the rooms it is in, and reads each new room's
        history back to its start. A failure is logged and the loop goes on after after_failure_s."""
        while True:
            try:
                await self.settle_stored_embeddings()
                async with self.pool.acquire() as c:
                    since = await c.fetchval("SELECT value FROM memory.state WHERE key = 'since'")
                params = {"timeout": str(self.cfg["sync_timeout_ms"] if since else 0)}
                if since:
                    params["since"] = since
                sync = await self.get("/sync", **params)
                rooms = sync.get("rooms") or {}
                for room_id in rooms.get("invite") or {}:
                    r = await self.matrix.post(f"/join/{quote(room_id, safe='')}", json={})
                    log.info("invited to %s: join answered HTTP %s", room_id, r.status_code)
                for room_id, room in (rooms.get("join") or {}).items():
                    async with self.pool.acquire() as c:
                        new = await c.fetchval(
                            "INSERT INTO memory.rooms (room_id, label, back_token) VALUES ($1, $2, $3) "
                            "ON CONFLICT (room_id) DO NOTHING RETURNING room_id",
                            room_id, await self.label(room_id), (room.get("timeline") or {}).get("prev_batch"))
                    stored = await self.store(room_id, (room.get("timeline") or {}).get("events") or [])
                    if stored:
                        log.info("%s: %d chunk(s) stored", room_id, stored)
                    if new:
                        log.info("a room new to shared memory: %s", room_id)
                async with self.pool.acquire() as c:
                    await c.execute("INSERT INTO memory.state VALUES ('since', $1) ON CONFLICT (key) DO UPDATE "
                                    "SET value = EXCLUDED.value", sync["next_batch"])
                    behind = [r["room_id"] for r in await c.fetch("SELECT room_id FROM memory.rooms WHERE NOT back_done")]
                for room_id in behind:
                    await self.read_back(room_id)
            except Exception as e:
                log.error("indexing failed, going on after after_failure_s: %s: %s", type(e).__name__, e)
                await asyncio.sleep(self.cfg["after_failure_s"])

    # Search.

    async def rooms_of(self, matrix_id: str) -> dict[str, str]:
        """The rooms in shared memory that `matrix_id` is a member of now, by id, with their labels."""
        out = {}
        for room_id in (await self.get("/joined_rooms"))["joined_rooms"]:
            members = (await self.get(f"/rooms/{quote(room_id, safe='')}/joined_members"))["joined"]
            if matrix_id in members:
                out[room_id] = await self.label(room_id)
        return out


def _signed(handler):
    async def wrapped(request: Request):
        body = await request.body()
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        try:
            being, side = request.app.state.memory.callers.verify(request.headers, request.method, target, body)
        except Refused as e:
            refusals.record("memory", e.cause, request)
            return JSONResponse({"error": f"refused: {e}"}, status_code=401)
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError as e:
            return JSONResponse({"error": f"body is not JSON: {e}"}, status_code=400)
        return refusals.denied("memory", request, await handler(request, being, side, payload))
    return wrapped


async def authorized_rooms(memory, being, side, *, matrix_id=None):
    shared = getattr(memory, 'shared_rooms', {}).get(being) if side == 'inside' else None
    if shared is not None:
        grant = shared
    else:
        try:
            grant = read_grant(memory.beings, being, side)
        except GrantDenied as e:
            return JSONResponse({"error": str(e)}, status_code=403)
        except (OSError, ValueError) as e:
            log.error("memory grant unavailable for %s/%s: %s", being, side, e)
            return JSONResponse({"error": "memory access configuration is invalid or unreadable"}, status_code=503)
    if matrix_id is not None and grant["matrix_id"] != matrix_id:
        return JSONResponse({"error": "memory grant differs from the authenticated Matrix identity"}, status_code=403)
    matrix_id = grant["matrix_id"]
    pair = getattr(memory, 'pair_rooms', {}).get(being)
    if side == 'inside' and pair is not None and pair.inside == matrix_id:
        grant = {**grant, 'rooms': [*grant['rooms'], pair.room, *getattr(memory,'parent_rooms',{}).get(being,[])]}
    granted = []
    for room in grant['rooms']:
        if room.startswith('#'):
            room = (await memory.get('/directory/room/' + quote(room, safe='')))['room_id']
        granted.append(room)
    rooms = {room: label for room, label in (await memory.rooms_of(matrix_id)).items()
             if room in granted}
    return matrix_id, rooms


@_signed
async def access(request, being, side, payload):
    if not isinstance(payload, dict) or set(payload) != {"room_id"} or not isinstance(payload["room_id"], str):
        return JSONResponse({"error": "access requires room_id only"}, status_code=400)
    granted = await authorized_rooms(request.app.state.memory, being, side)
    if isinstance(granted, JSONResponse):
        return granted
    matrix_id, rooms = granted
    if payload["room_id"] not in rooms:
        return JSONResponse({"error": "requested room is not authorized and indexed"}, status_code=403)
    return JSONResponse({"as": matrix_id, "room_id": payload["room_id"]})


@_signed
async def search(request, being, side, payload):
    return await execute_search(request, being, side, payload)


async def execute_search(request, being, side, payload, *, matrix_id=None, work_ref=None):
    memory: Memory = request.app.state.memory
    if not isinstance(payload, dict):
        return JSONResponse({"error": "body must be an object"}, status_code=400)
    if set(payload) - {"operation", "scope", "query", "count"}:
        return JSONResponse({"error": "search accepts operation, scope, query and count only"}, status_code=400)
    operation = payload.get("operation")
    if not isinstance(operation, str) or not OPERATION.fullmatch(operation):
        return JSONResponse({"error": "operation must be 1 to 200 URL-safe characters"}, status_code=400)
    scope = payload.get("scope", {})
    if not isinstance(scope, dict) or set(scope) - {"room_id", "thread", "sender"}:
        return JSONResponse({"error": "scope accepts room_id, thread and sender only"}, status_code=400)
    for key, prefix in (("room_id", "!"), ("thread", "$"), ("sender", "@")):
        if key in scope and not (key == "thread" and scope[key] is None):
            if not isinstance(scope[key], str) or not scope[key].startswith(prefix):
                return JSONResponse({"error": f"invalid scope {key}"}, status_code=400)
    if "thread" in scope and "room_id" not in scope:
        return JSONResponse({"error": "thread scope requires room_id; null selects unthreaded messages"}, status_code=400)
    query = payload.get("query")
    if not isinstance(query, str) or not query.strip():
        return JSONResponse({"error": "query must be some text"}, status_code=400)
    most = memory.cfg["search_count_most"]
    count = payload.get("count", memory.cfg["search_count"])
    if type(count) is not int or not 1 <= count <= most:
        return JSONResponse({"error": f"count must be a whole number from 1 to {most} (search_count_most in "
                                      "installation.json)"}, status_code=400)
    access = await authorized_rooms(memory, being, side, matrix_id=matrix_id)
    if isinstance(access, JSONResponse):
        return access
    matrix_id, rooms = access
    if "room_id" in scope:
        if scope["room_id"] not in rooms:
            return JSONResponse({"error": "requested room is not authorized and indexed"}, status_code=403)
        rooms = {scope["room_id"]: rooms[scope["room_id"]]}
    if not rooms:
        return JSONResponse({"scope": scope, "query": query, "as": matrix_id, "rooms": {}, "found": [], "indexed": 0})

    texts = [memory.cfg["query_instruction"] + query]
    request_data = {"kind": "search", "query": query, "scope": scope, "count": count,
                    "rooms": sorted(rooms), "embedding_text": texts[0]}

    async def save_search(c, vectors):
        [asked] = vectors
        rows = await c.fetch(
            """SELECT id, room_id, event_id, chunk_no, of_chunks, sender, sent_at, thread, reply_to, text, model,
                      1 - (embedding <=> $1::vector) AS similarity
               FROM memory.chunks WHERE room_id = ANY($2)
                 AND (NOT $4::boolean OR thread IS NOT DISTINCT FROM $5::text)
                 AND ($6::text IS NULL OR sender = $6)
               ORDER BY embedding <=> $1::vector LIMIT $3""",
            vector(asked), list(rooms), count, "thread" in scope, scope.get("thread"), scope.get("sender"))
        indexed = await c.fetchval("SELECT COUNT(*) FROM memory.chunks WHERE room_id = ANY($1) "
                                   "AND (NOT $2::boolean OR thread IS NOT DISTINCT FROM $3::text) "
                                   "AND ($4::text IS NULL OR sender = $4)",
                                   list(rooms), "thread" in scope, scope.get("thread"), scope.get("sender"))
        await c.execute("INSERT INTO memory.searches (being, side, query, rooms, returned) VALUES ($1,$2,$3,$4,$5)",
                        being, side, query, list(rooms), [r["id"] for r in rows])
        found = [{"room_id": r["room_id"], "room": rooms[r["room_id"]], "event_id": r["event_id"],
                  "part": r["chunk_no"] + 1, "of_parts": r["of_chunks"], "sender": r["sender"],
                  "sent_at": r["sent_at"].isoformat(timespec="seconds"), "thread": r["thread"],
                  "reply_to": r["reply_to"], "similarity": round(float(r["similarity"]), 3),
                  "text": r["text"], "embedded_by": r["model"]} for r in rows]
        return {"query": query, "scope": scope, "as": matrix_id, "rooms": rooms, "found": found,
                "indexed": indexed}

    try:
        result, _ = await memory.run_embedding(being=being, side=side, operation=operation,
                                              request=request_data, texts=texts, complete=save_search, work_ref=work_ref)
    except EmbeddingOperationConflict as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    except EmbeddingOperationPending as error:
        return JSONResponse({"error": str(error), "embedding": "uncertain"}, status_code=503)
    except model_allowances.Refused as error:
        return JSONResponse({"error": str(error), "refused": "allowance"}, status_code=402)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return JSONResponse(result)


@_signed
async def dialogue_index(request, being, side, payload):
    memory: Memory = request.app.state.memory
    if not isinstance(payload, dict) or payload:
        return JSONResponse({"error": "dialogue index accepts an empty object; source rows are read from the Being store"},
                            status_code=400)
    try:
        stored = await memory.index_dialogue(being, side)
    except EmbeddingOperationConflict as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    except EmbeddingOperationPending as error:
        return JSONResponse({"error": str(error), "embedding": "uncertain"}, status_code=503)
    except model_allowances.Refused as error:
        return JSONResponse({"error": str(error), "refused": "allowance"}, status_code=402)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return JSONResponse({"as": f"{being}:{side}", "source": "own-dialogue", "stored_chunks": stored})


@_signed
async def dialogue_search(request, being, side, payload):
    memory: Memory = request.app.state.memory
    if not isinstance(payload, dict) or set(payload) - {"operation", "query", "count", "exclude_event_ids", "speaker"}:
        return JSONResponse({"error": "dialogue search accepts operation, query, count, exclude_event_ids and speaker only"},
                            status_code=400)
    operation = payload.get("operation")
    if not isinstance(operation, str) or not OPERATION.fullmatch(operation):
        return JSONResponse({"error": "operation must be 1 to 200 URL-safe characters"}, status_code=400)
    query = payload.get("query")
    if not isinstance(query, str) or not query.strip():
        return JSONResponse({"error": "query must be some text"}, status_code=400)
    count = payload.get("count", memory.cfg["search_count"])
    if type(count) is not int or not 1 <= count <= memory.cfg["search_count_most"]:
        return JSONResponse({"error": f"count must be a whole number from 1 to {memory.cfg['search_count_most']}"},
                            status_code=400)
    exclude = payload.get("exclude_event_ids", [])
    try:
        result = await memory.search_dialogue(being, side, query, count, operation, exclude, payload.get("speaker"))
    except EmbeddingOperationConflict as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    except EmbeddingOperationPending as error:
        return JSONResponse({"error": str(error), "embedding": "uncertain"}, status_code=503)
    except model_allowances.Refused as error:
        return JSONResponse({"error": str(error), "refused": "allowance"}, status_code=402)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    return JSONResponse(result)


@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    memory = Memory()
    memory.pool = await asyncpg.create_pool(os.environ["MEMORY_API_DSN"], min_size=1, max_size=4)
    async def set_ledger_role(conn):
        await conn.execute("SET ROLE zaum_memory_service")
    memory.ledger_pool = await asyncpg.create_pool(os.environ["MEMORY_MODEL_DSN"], min_size=1, max_size=4,
                                                   init=set_ledger_role)
    app.state.memory = memory
    task = asyncio.create_task(memory.index())
    yield
    task.cancel()
    await memory.pool.close()
    await memory.ledger_pool.close()
    for pool in memory.dialogue_pools.values():
        await pool.close()


app = Starlette(lifespan=lifespan, routes=[Route("/search", search, methods=["POST"]),
                                          Route("/access", access, methods=["POST"]),
                                          Route("/dialogue/index", dialogue_index, methods=["POST"]),
                                          Route("/dialogue/search", dialogue_search, methods=["POST"])])
