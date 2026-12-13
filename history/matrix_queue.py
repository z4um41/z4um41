"""Cloud-agnostic Postgres/pgvector Matrix memory queue with per-asker visibility & dual-scope search."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from typing import Any, Callable, Iterable, Literal, Mapping, Protocol, Sequence

RoomScope = Literal["pair", "watcher", "prime_peer"]
SearchCallerScope = Literal["outside", "inside"]
FailureKind = Literal["invisible", "matrix", "embedding", "rejected"]

OUTSIDE_ALLOWED_ROOM_SCOPES: frozenset[str] = frozenset({"pair"})
INSIDE_ALLOWED_ROOM_SCOPES: frozenset[str] = frozenset({"pair", "watcher", "prime_peer"})

SQL_ENQUEUE = """
INSERT INTO zaum_matrix_messages (event, room, sender, recipient, room_scope, fingerprint)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT (event) DO NOTHING
""".strip()

SQL_CLAIM = """
WITH next AS (
  SELECT event FROM zaum_matrix_messages
  WHERE available_at <= now()
  ORDER BY available_at, queued_at, event
  LIMIT $1
  FOR UPDATE SKIP LOCKED
)
UPDATE zaum_matrix_messages m
SET available_at = now() + interval '90 seconds', attempts = attempts + 1
FROM next WHERE m.event = next.event
RETURNING m.event, room, sender, recipient, room_scope, fingerprint, attempts
""".strip()

SQL_FINISH = """
UPDATE zaum_matrix_messages
SET space = $3, embedding = $4::vector, failure = $5,
    available_at = CASE
      WHEN $5 = 'embedding' THEN now() + least(interval '1 hour', interval '90 seconds' * power(2, least(attempts - 1, 6)))
      WHEN $5 IN ('matrix', 'rejected') AND attempts < 3 THEN available_at
      ELSE NULL
    END
WHERE event = $1 AND attempts = $2 AND available_at IS NOT NULL
""".strip()

SQL_NEAREST = """
SELECT event, room, sender, recipient, room_scope, fingerprint
FROM zaum_matrix_messages
WHERE (sender = $1 OR recipient = $1)
  AND hidden_from IS DISTINCT FROM $1
  AND space = $2
  AND room_scope = ANY($3)
ORDER BY embedding <=> $4::vector, event
LIMIT $5
""".strip()

SQL_FORGET = """
WITH removed AS (
  DELETE FROM zaum_matrix_messages
  WHERE (sender = ANY($1) AND recipient = ANY($1))
     OR (sender = ANY($1) AND hidden_from = recipient)
     OR (recipient = ANY($1) AND hidden_from = sender)
)
UPDATE zaum_matrix_messages
SET hidden_from = CASE WHEN sender = ANY($1) THEN sender ELSE recipient END
WHERE (sender = ANY($1)) <> (recipient = ANY($1)) AND hidden_from IS NULL
""".strip()


@dataclass(frozen=True)
class EmbeddingProfile:
    model: str
    revision: str
    instruction: str

    @property
    def space(self) -> str:
        return f"{self.model}@{self.revision}"


@dataclass(frozen=True)
class MessageRef:
    event: str
    room: str
    sender: str
    recipient: str
    fingerprint: str
    room_scope: RoomScope = "pair"

    @staticmethod
    def compute_fingerprint(content: Mapping[str, Any]) -> str:
        canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class QueueJob:
    ref: MessageRef
    attempts: int


@dataclass(frozen=True)
class VerifiedSearchHit:
    event: str
    room: str
    sender: str
    recipient: str
    room_scope: RoomScope
    text: str
    distance: float


class MatrixEventReader(Protocol):
    """Live Matrix read-as-asker hook: returns verified text or None if redacted/inaccessible."""

    def read_as(self, asker: str, ref: MessageRef) -> str | None:
        ...


def _cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 1.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 1.0
    return max(0.0, min(2.0, 1.0 - (dot / (na * nb))))


def backoff_seconds_for_attempt(attempts: int) -> int:
    """Exponential backoff starting at 90s, doubling up to 1 hour."""
    exp = min(max(attempts - 1, 0), 6)
    return min(3600, 90 * (2 ** exp))


@dataclass
class _Row:
    ref: MessageRef
    queued_at: datetime
    available_at: datetime | None
    attempts: int = 0
    failure: str | None = None
    space: str | None = None
    embedding: tuple[float, ...] | None = None
    hidden_from: str | None = None


class InMemoryMatrixQueue:
    """Deterministic in-memory reference implementation of the Postgres Matrix memory queue."""

    def __init__(
        self,
        *,
        profile: EmbeddingProfile | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._profile = profile or EmbeddingProfile(
            model="Qwen/Qwen3-Embedding-0.6B",
            revision="97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
            instruction="Given a question, retrieve the relevant messages from the conversation.",
        )
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._rows: dict[str, _Row] = {}

    def profile(self) -> EmbeddingProfile:
        return self._profile

    def enqueue(self, ref: MessageRef) -> bool:
        if ref.sender == ref.recipient:
            raise ValueError("sender and recipient must be distinct Matrix identities")
        if ref.event in self._rows:
            return False
        now = self._clock()
        self._rows[ref.event] = _Row(ref=ref, queued_at=now, available_at=now)
        return True

    def claim(self, *, limit: int = 8) -> list[QueueJob]:
        now = self._clock()
        ready = [
            row
            for row in self._rows.values()
            if row.available_at is not None and row.available_at <= now
        ]
        ready.sort(key=lambda r: (r.available_at, r.queued_at, r.ref.event))
        claimed: list[QueueJob] = []
        for row in ready[:limit]:
            row.attempts += 1
            row.available_at = now + timedelta(seconds=90)
            claimed.append(QueueJob(ref=row.ref, attempts=row.attempts))
        return claimed

    def finish(
        self,
        job: QueueJob,
        *,
        space: str | None = None,
        vector: Sequence[float] | None = None,
        failure: FailureKind | None = None,
    ) -> bool:
        row = self._rows.get(job.ref.event)
        if row is None or row.attempts != job.attempts or row.available_at is None:
            return False
        now = self._clock()
        if failure is None:
            if not space or vector is None:
                raise ValueError("successful finish requires both space and vector")
            row.space = space
            row.embedding = tuple(float(v) for v in vector)
            row.failure = None
            row.available_at = None
            return True

        row.space = None
        row.embedding = None
        row.failure = failure
        if failure == "embedding":
            row.available_at = now + timedelta(seconds=backoff_seconds_for_attempt(row.attempts))
        elif failure in ("matrix", "rejected") and row.attempts < 3:
            # Keep existing lease window for retry up to 3 attempts
            pass
        else:
            row.available_at = None
        return True

    def nearest(
        self,
        *,
        asker: str,
        caller_scope: SearchCallerScope,
        space: str,
        vector: Sequence[float],
        limit: int = 12,
    ) -> list[tuple[MessageRef, float]]:
        allowed_scopes = (
            OUTSIDE_ALLOWED_ROOM_SCOPES if caller_scope == "outside" else INSIDE_ALLOWED_ROOM_SCOPES
        )
        hits: list[tuple[MessageRef, float]] = []
        for row in self._rows.values():
            if row.ref.sender != asker and row.ref.recipient != asker:
                continue
            if row.hidden_from == asker:
                continue
            if row.space != space or row.embedding is None:
                continue
            if row.ref.room_scope not in allowed_scopes:
                continue
            dist = _cosine_distance(row.embedding, vector)
            hits.append((row.ref, dist))
        hits.sort(key=lambda item: (item[1], item[0].event))
        return hits[:limit]

    def search_verified(
        self,
        *,
        asker: str,
        caller_scope: SearchCallerScope,
        space: str,
        vector: Sequence[float],
        reader: MatrixEventReader,
        candidate_limit: int = 12,
        return_limit: int = 5,
    ) -> list[VerifiedSearchHit]:
        """Search up to candidate_limit vectors and live-verify each event as the asker on Matrix."""
        candidates = self.nearest(
            asker=asker,
            caller_scope=caller_scope,
            space=space,
            vector=vector,
            limit=candidate_limit,
        )
        verified: list[VerifiedSearchHit] = []
        for ref, dist in candidates:
            text = reader.read_as(asker, ref)
            if not text:
                continue
            verified.append(
                VerifiedSearchHit(
                    event=ref.event,
                    room=ref.room,
                    sender=ref.sender,
                    recipient=ref.recipient,
                    room_scope=ref.room_scope,
                    text=text,
                    distance=dist,
                )
            )
            if len(verified) >= return_limit:
                break
        return verified

    def forget(self, participant_ids: Iterable[str]) -> None:
        """Delete self-only rows and independently hide shared rows for the requesting participant."""
        ids = set(participant_ids)
        to_delete: list[str] = []
        for event_id, row in self._rows.items():
            s_in = row.ref.sender in ids
            r_in = row.ref.recipient in ids
            if (s_in and r_in) or (s_in and row.hidden_from == row.ref.recipient) or (
                r_in and row.hidden_from == row.ref.sender
            ):
                to_delete.append(event_id)
            elif s_in != r_in and row.hidden_from is None:
                row.hidden_from = row.ref.sender if s_in else row.ref.recipient
        for event_id in to_delete:
            self._rows.pop(event_id, None)

    def health_summary(self) -> dict[str, int]:
        now = self._clock()
        return {
            "ready": sum(1 for r in self._rows.values() if r.available_at is not None and r.available_at <= now),
            "waiting_for_embedder": sum(
                1 for r in self._rows.values() if r.failure == "embedding" and r.available_at is not None
            ),
            "exhausted": sum(
                1 for r in self._rows.values() if r.failure in ("matrix", "rejected") and r.available_at is None
            ),
            "invisible": sum(1 for r in self._rows.values() if r.failure == "invisible"),
            "indexed": sum(1 for r in self._rows.values() if r.embedding is not None),
        }
