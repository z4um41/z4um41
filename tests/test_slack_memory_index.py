"""Tests for index-once, verify-as-person Slack memory (Batch 2)."""
from __future__ import annotations

from pathlib import Path

from history.slack_index import IndexedSlackMessage, SlackMemoryIndex

ROOT = Path(__file__).resolve().parents[1]


class _FakeVerifier:
    def __init__(self, allowed: dict[tuple[str, str, str], str]) -> None:
        self._allowed = allowed

    def read_as_person(self, *, person_id: str, workspace_id: str, channel_id: str, message_ts: str) -> str | None:
        return self._allowed.get((person_id, channel_id, message_ts))


def test_slack_memory_sql_schema_exists_and_uses_pgvector():
    sql = (ROOT / "history/slack_memory.sql").read_text(encoding="utf-8")
    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql
    assert "slack_memory_messages" in sql
    assert "slack_memory_forgotten" in sql
    assert "vector_cosine_ops" in sql


def test_index_once_and_verify_as_person_blocks_private_channel_leaks():
    idx = SlackMemoryIndex()
    m_pub = IndexedSlackMessage("W1", "C_PUB", "1.0", "U1", "Launch checklist", (1.0, 0.0, 0.0))
    m_priv = IndexedSlackMessage("W1", "C_EXEC", "2.0", "U2", "Board budget", (0.99, 0.1, 0.0))

    assert idx.index_once(m_pub) is True
    assert idx.index_once(m_pub) is False  # idempotent index-once
    assert idx.index_once(m_priv) is True

    verifier = _FakeVerifier({
        ("alice", "C_PUB", "1.0"): "Launch checklist (live)",
        ("bob", "C_PUB", "1.0"): "Launch checklist (live)",
        ("bob", "C_EXEC", "2.0"): "Board budget (live)",
    })

    # Alice cannot see C_EXEC even though it scored high
    alice_hits = idx.search_as_person(person_id="alice", workspace_id="W1", query_embedding=(1.0, 0.0, 0.0), verifier=verifier)
    assert [h.channel_id for h in alice_hits] == ["C_PUB"]
    assert alice_hits[0].live_text == "Launch checklist (live)"

    # Bob sees both
    bob_hits = idx.search_as_person(person_id="bob", workspace_id="W1", query_embedding=(1.0, 0.0, 0.0), verifier=verifier)
    assert [h.channel_id for h in bob_hits] == ["C_PUB", "C_EXEC"]

    # Independent per-person forget does not affect other users
    idx.forget_for_person(person_id="bob", workspace_id="W1", channel_id="C_PUB", message_ts="1.0")
    bob_after = idx.search_as_person(person_id="bob", workspace_id="W1", query_embedding=(1.0, 0.0, 0.0), verifier=verifier)
    assert [h.channel_id for h in bob_after] == ["C_EXEC"]
    alice_after = idx.search_as_person(person_id="alice", workspace_id="W1", query_embedding=(1.0, 0.0, 0.0), verifier=verifier)
    assert [h.channel_id for h in alice_after] == ["C_PUB"]
