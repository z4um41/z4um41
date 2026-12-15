"""Index-once, verify-as-person Slack memory search (zero cross-channel leakage)."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Protocol, Sequence


@dataclass(frozen=True)
class IndexedSlackMessage:
    workspace_id: str
    channel_id: str
    message_ts: str
    author_user_id: str
    text: str
    embedding: tuple[float, ...]
    thread_ts: str | None = None
    deleted: bool = False


@dataclass(frozen=True)
class VerifiedSlackHit:
    workspace_id: str
    channel_id: str
    message_ts: str
    thread_ts: str | None
    author_user_id: str
    live_text: str
    score: float


class SlackPermissionVerifier(Protocol):
    """Live per-person permission and message-existence check against Slack."""

    def read_as_person(self, *, person_id: str, workspace_id: str, channel_id: str, message_ts: str) -> str | None:
        """Return live message text if person_id can currently read it and it exists; else None."""
        ...


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class SlackMemoryIndex:
    """In-memory reference & test implementation of index-once, verify-as-person Slack search."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str], IndexedSlackMessage] = {}
        self._forgotten: set[tuple[str, str, str, str]] = set()

    def index_once(self, msg: IndexedSlackMessage) -> bool:
        """Store a message once by (workspace_id, channel_id, message_ts). Returns True if newly indexed."""
        key = (msg.workspace_id, msg.channel_id, msg.message_ts)
        if key in self._records:
            return False
        self._records[key] = msg
        return True

    def mark_deleted(self, *, workspace_id: str, channel_id: str, message_ts: str) -> bool:
        key = (workspace_id, channel_id, message_ts)
        rec = self._records.get(key)
        if rec is None:
            return False
        self._records[key] = IndexedSlackMessage(
            workspace_id=rec.workspace_id,
            channel_id=rec.channel_id,
            message_ts=rec.message_ts,
            author_user_id=rec.author_user_id,
            text="",
            embedding=rec.embedding,
            thread_ts=rec.thread_ts,
            deleted=True,
        )
        return True

    def forget_for_person(self, *, person_id: str, workspace_id: str, channel_id: str, message_ts: str) -> None:
        self._forgotten.add((person_id, workspace_id, channel_id, message_ts))

    def search_as_person(
        self,
        *,
        person_id: str,
        workspace_id: str,
        query_embedding: Sequence[float],
        verifier: SlackPermissionVerifier,
        limit: int = 8,
        min_score: float = 0.1,
    ) -> list[VerifiedSlackHit]:
        """Rank indexed candidates by cosine similarity, then verify each live as person_id."""
        candidates: list[tuple[float, IndexedSlackMessage]] = []
        for rec in self._records.values():
            if rec.workspace_id != workspace_id or rec.deleted:
                continue
            if (person_id, rec.workspace_id, rec.channel_id, rec.message_ts) in self._forgotten:
                continue
            score = _cosine_similarity(query_embedding, rec.embedding)
            if score >= min_score:
                candidates.append((score, rec))

        candidates.sort(key=lambda pair: pair[0], reverse=True)
        verified: list[VerifiedSlackHit] = []
        for score, rec in candidates:
            if len(verified) >= limit:
                break
            live_text = verifier.read_as_person(
                person_id=person_id,
                workspace_id=rec.workspace_id,
                channel_id=rec.channel_id,
                message_ts=rec.message_ts,
            )
            if live_text is None:
                continue
            verified.append(
                VerifiedSlackHit(
                    workspace_id=rec.workspace_id,
                    channel_id=rec.channel_id,
                    message_ts=rec.message_ts,
                    thread_ts=rec.thread_ts,
                    author_user_id=rec.author_user_id,
                    live_text=live_text,
                    score=round(score, 4),
                )
            )
        return verified
