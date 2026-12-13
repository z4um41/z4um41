"""Tests for first-appearance Matrix user dossier injection and surprise passive query selection."""
from __future__ import annotations

import copy
import math
import tempfile
from pathlib import Path

import pytest

from agent_context import SelfDescription, inspect_messages
from history.graph import Chunk, PassiveMemoryGraph
from inside.context import (
    inject_first_appearance_dossiers,
    inject_first_appearance_dossiers_into_windows,
    select_surprise_passive_queries,
)
from tests.harness.grants import provision_inside
from tests.harness.memory import MemoryAccess
from tests.test_inside_turns import (
    CFG,
    DONE,
    MESSAGE as LEGACY_MESSAGE,
    ROOM,
    FakeBeing,
    FakeMatrix,
    FakeModel,
    take,
)


def _unit(*coords: float) -> tuple[float, ...]:
    norm = math.sqrt(sum(c * c for c in coords))
    return tuple(c / norm for c in coords)


def test_first_appearance_dossier_injected_once_per_sender_and_omits_unknown():
    profiles = {
        "@alice:example": {
            "name": "Alice",
            "role": "coordinator",
            "model_dials": {"inside": "deep", "outside": "fast"},
            "standing": "trusted",
            "notes": "Tracks orbital notes.",
        },
        "@bob:example": {
            "name": "Bob",
            "role": "reviewer",
            "standing": "",
            "notes": None,
        },
        "@empty:example": {
            "name": "   ",
            "notes": None,
        },
    }
    events = [
        {"event_id": "$e1", "room_id": "!r1:example", "thread": "$t1", "sender": "@alice:example", "body": "First from Alice"},
        {"event_id": "$e2", "room_id": "!r1:example", "thread": "$t1", "sender": "@unknown:example", "body": "From unknown"},
        {"event_id": "$e3", "room_id": "!r1:example", "thread": "$t1", "sender": "@alice:example", "body": "Second from Alice"},
        {"event_id": "$e4", "room_id": "!r1:example", "thread": "$t2", "sender": "@bob:example", "body": "First from Bob in thread 2"},
        {"event_id": "$e5", "room_id": "!r1:example", "thread": "$t2", "sender": "@alice:example", "body": "Third from Alice in thread 2"},
        {"event_id": "$e6", "room_id": "!r1:example", "thread": "$t2", "sender": "@bob:example", "body": "Second from Bob"},
        {"event_id": "$e7", "room_id": "!r1:example", "thread": "$t2", "sender": "@empty:example", "body": "Empty profile sender"},
    ]
    original_events = copy.deepcopy(events)
    original_profiles = copy.deepcopy(profiles)

    annotated = inject_first_appearance_dossiers(events, profiles)

    # Inputs must not be mutated.
    assert events == original_events
    assert profiles == original_profiles

    # Alice gets dossier only on $e1, never repeated on $e3 or $e5 (even across threads).
    assert annotated[0]["sender_dossier"] == {
        "name": "Alice",
        "role": "coordinator",
        "model_dials": {"inside": "deep", "outside": "fast"},
        "standing": "trusted",
        "notes": "Tracks orbital notes.",
    }
    assert "sender_dossier" not in annotated[2]
    assert "sender_dossier" not in annotated[4]

    # Unknown sender has no dossier and no fabricated fields.
    assert "sender_dossier" not in annotated[1]

    # Bob gets only his non-empty provided fields (no fabricated standing/notes/model_dials).
    assert annotated[3]["sender_dossier"] == {"name": "Bob", "role": "reviewer"}
    assert "sender_dossier" not in annotated[5]

    # Sender with only empty/None fields gets no empty dossier.
    assert "sender_dossier" not in annotated[6]


def test_first_appearance_dossier_deduplicated_across_multi_window_wake():
    profiles = {
        "@alice:example": {
            "name": "Alice",
            "role": "operator",
            "inside_model": "reasoning",
            "outside_model": "light",
            "standing": "peer",
        },
        "@carol:example": {
            "name": "Carol",
            "notes": "Focuses on storage.",
        },
    }
    windows = [
        {
            "scope": "matrix:thread:!r1:example:$t1",
            "room_id": "!r1:example",
            "thread": "$t1",
            "recent": [
                {"event_id": "$m1", "sender": "@alice:example", "body": "Thread 1 message"},
                {"event_id": "$m2", "sender": "@alice:example", "body": "Thread 1 follow-up"},
            ],
        },
        {
            "scope": "matrix:thread:!r2:example:$t2",
            "room_id": "!r2:example",
            "thread": "$t2",
            "recent": [
                {"event_id": "$m3", "sender": "@alice:example", "body": "Thread 2 from Alice"},
                {"event_id": "$m4", "sender": "@carol:example", "body": "Thread 2 from Carol"},
                {"event_id": "$m5", "sender": "@carol:example", "body": "Thread 2 follow-up from Carol"},
            ],
        },
    ]

    result = inject_first_appearance_dossiers_into_windows(windows, profiles)

    # Alice's dossier appears only on $m1 in window 0, NOT on $m2 or $m3 in window 1.
    assert result[0]["recent"][0]["sender_dossier"]["name"] == "Alice"
    assert result[0]["recent"][0]["sender_dossier"]["inside_model"] == "reasoning"
    assert result[0]["recent"][0]["sender_dossier"]["outside_model"] == "light"
    assert "sender_dossier" not in result[0]["recent"][1]
    assert "sender_dossier" not in result[1]["recent"][0]

    # Carol's dossier appears only on $m4, NOT on $m5.
    assert result[1]["recent"][1]["sender_dossier"] == {"name": "Carol", "notes": "Focuses on storage."}
    assert "sender_dossier" not in result[1]["recent"][2]


def test_context_sources_wires_first_appearance_dossiers_into_wake_context():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        self_file = root / "self.json"
        SelfDescription(self_file, CFG["being"], "inside").initialize("My chosen self.")
        matrix = FakeMatrix()
        being = FakeBeing()
        # Trigger on the threaded message $t2 so the room thread window contains two messages
        # from the same sender ($1 and $t2).
        threaded_msg = {
            **LEGACY_MESSAGE,
            "event_id": "$t2",
            "thread": "$1",
            "body": "in a thread",
            "ts": 1794190005000,
        }

        cfg = {
            **CFG,
            "self_file": str(self_file),
            "tool_grants": ["update_self", "send_matrix", "recall"],
            "user_profiles": {
                LEGACY_MESSAGE["sender"]: {
                    "name": "Owner",
                    "role": "principal",
                    "model_dials": {"inside": "balanced", "outside": "fast"},
                    "standing": "owner",
                    "notes": "Directs checks.",
                }
            },
        }
        model = FakeModel([DONE])
        inside = provision_inside(cfg, matrix, being, model, root / "state.json", memory=MemoryAccess(matrix.user_id))
        assert take(inside, being, {"kind": "matrix", **threaded_msg}) == "ended"

        situation = inspect_messages(model.seen[0])["situation"]
        room_window = next(w for w in situation["conversations"] if w["room_id"] == ROOM and w["thread"] == "$1")
        sender_msgs = [m for m in room_window["recent"] if m.get("sender") == LEGACY_MESSAGE["sender"]]
        assert len(sender_msgs) == 2
        assert sender_msgs[0]["sender_dossier"]["name"] == "Owner"
        assert sender_msgs[0]["sender_dossier"]["model_dials"] == {"inside": "balanced", "outside": "fast"}
        assert "sender_dossier" not in sender_msgs[1]


def test_incremental_wake_diff_round1_to_round2_and_bounded_walk_paths():
    graph = PassiveMemoryGraph()
    searcher = "@inside:example"
    room = "!shared:example"
    graph.register_searcher(searcher, visible_rooms=[room])

    # Historical memory cluster A (topic A) and cluster B (topic B with 2-hop chain).
    graph.add_chunk(
        Chunk("hist_a", event_id="$ha", room_id=room, sender="@alice:example", text="Archive A", embedding=_unit(1.0, 0.0, 0.0))
    )
    graph.add_chunk(
        Chunk("hist_b1", event_id="$hb1", room_id=room, sender="@bob:example", text="Archive B hop 1", embedding=_unit(0.0, 1.0, 0.0))
    )
    graph.add_chunk(
        Chunk("hist_b2", event_id="$hb2", room_id=room, sender="@carol:example", reply_to="$hb1", text="Archive B hop 2", embedding=_unit(0.0, 0.0, 1.0))
    )

    # Round 1 event: reminds of hist_a.
    graph.add_chunk(
        Chunk("r1_msg", event_id="$r1", room_id=room, sender="@alice:example", text="Round 1 on topic A", embedding=_unit(0.99, 0.1, 0.0))
    )
    r1 = select_surprise_passive_queries(
        graph,
        searcher,
        [{"event_id": "$r1", "room_id": room, "sender": "@alice:example"}],
    )
    assert r1["status"] == "ok"
    assert r1["kind"] == "recalled_history_not_new_observation"
    assert r1["new_event_ids"] == ["r1_msg"]
    assert r1["unchanged_event_ids"] == []
    assert r1["selected_queries"] == ["r1_msg"]
    assert "reminds" in r1["selection_reasons"]["r1_msg"]
    assert r1["seen_event_ids"] == ["r1_msg"]
    assert r1["settings"]["hops"] == 2
    assert r1["settings"]["edges_per_chunk"] == 6
    assert r1["settings"]["decay"] == 0.5
    assert any(item["chunk_id"] == "hist_a" and len(item["path"]) == 1 for item in r1["items"])

    # Round 2 adds:
    # - r1_msg (unchanged from round 1 -> must be skipped!)
    # - r2_redundant (near-duplicate of r1_msg -> redundant, must NOT trigger walk)
    # - r2_reminds_b (novel vs round 1, familiar to hist_b1 -> reminds, triggers 2-hop walk to hist_b1 & hist_b2)
    graph.add_chunk(
        Chunk("r2_redundant", event_id="$r2_red", room_id=room, sender="@dave:example", text="Still on topic A", embedding=_unit(0.985, 0.12, 0.0))
    )
    graph.add_chunk(
        Chunk("r2_reminds_b", event_id="$r2_rem", room_id=room, sender="@erin:example", text="Sudden shift to topic B", embedding=_unit(0.05, 0.99, 0.0))
    )

    r2 = select_surprise_passive_queries(
        graph,
        searcher,
        [
            {"event_id": "$r1", "room_id": room},
            {"event_id": "$r2_red", "room_id": room},
            {"event_id": "$r2_rem", "room_id": room},
        ],
        previous_event_ids=r1["seen_event_ids"],
    )

    # Unchanged round 1 event is skipped, not re-scored.
    assert r2["unchanged_event_ids"] == ["r1_msg"]
    assert "r1_msg" not in r2["new_event_ids"]
    assert "r1_msg" not in r2["scores"]

    # Redundant event is classified as redundant and excluded from passive queries.
    assert "r2_redundant" in r2["classifications"]["redundant"]
    assert "r2_redundant" not in r2["selected_queries"]

    # Newly arrived reminds event triggers bounded walk with explicit paths to both 1-hop and 2-hop items.
    assert r2["selected_queries"] == ["r2_reminds_b"]
    items_by_id = {item["chunk_id"]: item for item in r2["items"]}
    assert "hist_b1" in items_by_id
    assert items_by_id["hist_b1"]["hop"] == 1
    assert items_by_id["hist_b1"]["path"][0]["kind"] == "similar"
    assert items_by_id["hist_b1"]["path_tokens"] == ["r2_reminds_b", "similar", "hist_b1"]

    assert "hist_b2" in items_by_id
    assert items_by_id["hist_b2"]["hop"] == 2
    assert [edge["kind"] for edge in items_by_id["hist_b2"]["path"]] == ["similar", "reply_to"]
    assert items_by_id["hist_b2"]["path_tokens"] == ["r2_reminds_b", "similar", "hist_b1", "reply_to", "hist_b2"]

    # Round 3 drops $r1 from current_events; seen_event_ids must still retain r1_msg.
    r3 = select_surprise_passive_queries(
        graph,
        searcher,
        [{"event_id": "$r2_rem", "room_id": room}],
        previous_event_ids=r2["seen_event_ids"],
    )
    assert r3["new_event_ids"] == []
    assert r3["selected_queries"] == []
    assert r3["items"] == []
    assert r3["seen_event_ids"] == ["r1_msg", "r2_redundant", "r2_reminds_b"]


def test_select_surprise_passive_queries_selects_bridges_and_high_surprise_but_skips_low_surprise_news():
    graph = PassiveMemoryGraph(similar_max_distance=0.35)
    searcher = "@inside:example"
    room = "!shared:example"
    graph.register_searcher(searcher, visible_rooms=[room])

    # Two unconnected clusters: cluster X and cluster Y in 4D space.
    graph.add_chunk(Chunk("x1", event_id="$x1", room_id=room, text="Cluster X", embedding=_unit(1.0, 0.0, 0.0, 0.0)))
    graph.add_chunk(Chunk("y1", event_id="$y1", room_id=room, text="Cluster Y", embedding=_unit(0.0, 1.0, 0.0, 0.0)))

    # Seed loaded context with x1 so novelty is measured relative to x1.
    graph.record_loaded_context(searcher, ["x1"])

    # Bridge chunk: connects x1 (explicit reply_to) and y1 (explicit mention).
    graph.add_chunk(
        Chunk(
            "bridge_xy",
            event_id="$bxy",
            room_id=room,
            reply_to="$x1",
            mentions=("$y1",),
            text="Connects X and Y",
            embedding=_unit(0.7, 0.7, 0.0, 0.0),
        )
    )
    # Low-surprise news chunk: distance ~0.55 from x1 -> novelty=0.55, familiarity=0.45 (<0.5 => news),
    # surprise = 0.55 * (1 - 0.3 * 0.45) = 0.47575 < 0.75.
    graph.add_chunk(
        Chunk(
            "low_news",
            event_id="$lnews",
            room_id=room,
            text="Mildly new aside",
            embedding=_unit(0.45, 0.0, 0.893, 0.0),
        )
    )
    # High-surprise news chunk: orthogonal to all prior chunks -> novelty=1.0, familiarity=0.0, surprise=1.0 >= 0.75.
    graph.add_chunk(
        Chunk(
            "high_news",
            event_id="$hnews",
            room_id=room,
            text="Completely unexpected topic W",
            embedding=_unit(0.0, 0.0, 0.0, 1.0),
        )
    )

    result = select_surprise_passive_queries(
        graph,
        searcher,
        ["$x1", "$bxy", "$lnews", "$hnews"],
        previous_event_ids=["$x1"],
    )

    assert result["unchanged_event_ids"] == ["x1"]
    assert "bridge_xy" in result["selected_queries"]
    assert "bridge" in result["selection_reasons"]["bridge_xy"]
    assert "high_news" in result["selected_queries"]
    assert "high_surprise" in result["selection_reasons"]["high_news"]
    assert "low_news" in result["classifications"]["news"]
    assert "low_news" not in result["selected_queries"]

    # Bridge walk recalls y1 via explicit mention path.
    recalled_ids = {item["chunk_id"] for item in result["items"]}
    assert "y1" in recalled_ids


def test_select_surprise_passive_queries_respects_visibility_and_restart_seed():
    graph = PassiveMemoryGraph()
    graph.register_searcher("@alice:example", visible_rooms=["!public:example"])
    graph.register_searcher("@bob:example", visible_rooms=["!public:example", "!secret:example"])

    graph.add_chunk(Chunk("pub1", event_id="$p1", room_id="!public:example", text="Public 1", embedding=_unit(1.0, 0.0)))
    graph.add_chunk(Chunk("pub2", event_id="$p2", room_id="!public:example", text="Public 2", embedding=_unit(0.98, 0.2)))
    graph.add_chunk(Chunk("sec1", event_id="$s1", room_id="!secret:example", text="Secret 1", embedding=_unit(0.99, 0.1)))

    # Simulate a restart where prior round saw $p1, passed via previous_event_ids to a fresh graph.
    res = select_surprise_passive_queries(
        graph,
        "@alice:example",
        ["$p1", "$p2", "$s1"],
        previous_event_ids=["$p1"],
    )

    # $p1 was seeded as prior context -> unchanged.
    assert res["unchanged_event_ids"] == ["pub1"]
    # $s1 is invisible to @alice:example -> never scored, never recalled.
    assert "sec1" not in res["scores"]
    assert all(item["chunk_id"] != "sec1" for item in res["items"])
    # $p2 is near-duplicate of seeded $p1 -> redundant, zero walks.
    assert "pub2" in res["classifications"]["redundant"]
    assert res["selected_queries"] == []
