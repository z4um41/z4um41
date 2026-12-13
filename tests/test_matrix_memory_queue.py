"""Tests for cloud-agnostic Matrix memory queue, dual-scope search, live verification, and independent forget."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from history.matrix_queue import (
    InMemoryMatrixQueue,
    MessageRef,
    backoff_seconds_for_attempt,
)


class _FakeMatrixReader:
    def __init__(self, visible: dict[tuple[str, str], str]) -> None:
        self._visible = visible

    def read_as(self, asker: str, ref: MessageRef) -> str | None:
        return self._visible.get((asker, ref.event))


def test_enqueue_idempotency_claim_and_backoff():
    now = [datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)]
    q = InMemoryMatrixQueue(clock=lambda: now[0])
    ref = MessageRef(
        event="$ev1",
        room="!pair:local",
        sender="@prime:local",
        recipient="@door:local",
        fingerprint=MessageRef.compute_fingerprint({"body": "hello"}),
        room_scope="pair",
    )
    assert q.enqueue(ref) is True
    assert q.enqueue(ref) is False  # idempotent

    jobs = q.claim()
    assert len(jobs) == 1
    assert jobs[0].attempts == 1

    # Transient embedding failure schedules exponential backoff (90s -> 180s -> ...)
    assert q.finish(jobs[0], failure="embedding") is True
    assert backoff_seconds_for_attempt(1) == 90
    assert backoff_seconds_for_attempt(2) == 180
    assert backoff_seconds_for_attempt(10) == 3600
    assert q.claim() == []

    now[0] += timedelta(seconds=91)
    jobs2 = q.claim()
    assert len(jobs2) == 1
    assert jobs2[0].attempts == 2
    assert q.finish(jobs2[0], space=q.profile().space, vector=[1.0, 0.0, 0.0]) is True
    assert q.health_summary()["indexed"] == 1


def test_dual_scope_isolation_and_live_redaction_filtering():
    q = InMemoryMatrixQueue()
    space = q.profile().space

    pair_ref = MessageRef("$e_pair", "!r1:local", "@prime:local", "@door:local", "fp1", "pair")
    watcher_ref = MessageRef("$e_watch", "!r2:local", "@prime:local", "@watcher:local", "fp2", "watcher")
    peer_ref = MessageRef("$e_peer", "!r3:local", "@prime:local", "@peer_prime:local", "fp3", "prime_peer")
    redacted_ref = MessageRef("$e_redacted", "!r1:local", "@prime:local", "@door:local", "fp4", "pair")

    for r in (pair_ref, watcher_ref, peer_ref, redacted_ref):
        q.enqueue(r)
    for job in q.claim(limit=8):
        q.finish(job, space=space, vector=[1.0, 0.0])

    reader = _FakeMatrixReader({
        ("@prime:local", "$e_pair"): "Pair room message",
        ("@prime:local", "$e_watch"): "Private watcher lookup",
        ("@prime:local", "$e_peer"): "Peer Prime coordination",
        # "$e_redacted" is absent -> redacted/inaccessible on Matrix
    })

    # Outside scope can ONLY see pair room (and never redacted events)
    outside_hits = q.search_verified(
        asker="@prime:local",
        caller_scope="outside",
        space=space,
        vector=[1.0, 0.0],
        reader=reader,
    )
    assert [h.event for h in outside_hits] == ["$e_pair"]

    # Inside scope sees pair + watcher + prime_peer, still skipping redacted
    inside_hits = q.search_verified(
        asker="@prime:local",
        caller_scope="inside",
        space=space,
        vector=[1.0, 0.0],
        reader=reader,
    )
    assert {h.event for h in inside_hits} == {"$e_pair", "$e_watch", "$e_peer"}


def test_independent_participant_forget():
    q = InMemoryMatrixQueue()
    space = q.profile().space
    shared = MessageRef("$e_shared", "!peer:local", "@alice:local", "@bob:local", "fp", "prime_peer")
    q.enqueue(shared)
    for job in q.claim():
        q.finish(job, space=space, vector=[1.0, 0.0])

    # Alice forgets -> hidden for Alice, still visible for Bob
    q.forget(["@alice:local"])
    assert q.nearest(asker="@alice:local", caller_scope="inside", space=space, vector=[1.0, 0.0]) == []
    bob_hits = q.nearest(asker="@bob:local", caller_scope="inside", space=space, vector=[1.0, 0.0])
    assert len(bob_hits) == 1

    # Bob also forgets -> row deleted completely
    q.forget(["@bob:local"])
    assert q.health_summary()["indexed"] == 0
