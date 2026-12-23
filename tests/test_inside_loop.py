"""Unit tests for the live Matrix-backed inside cadence loop (inside/loop.py)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from inside.loop import InsideLoop


def test_face_inside_polls_room_and_bubbles_trace_proposals_to_prime(tmp_path: Path):
    face_mem = tmp_path / "face_memory"
    face_mem.mkdir()
    trace_env = {
        "resourceSpans": [{
            "scopeSpans": [{
                "spans": [{
                    "traceId": "t1",
                    "name": "presence.live_turn",
                    "attributes": [
                        {"key": "llm.latency_ms", "value": {"doubleValue": 5200.0}},
                        {"key": "llm.model_name", "value": {"stringValue": "test-model"}},
                        {"key": "output.value", "value": {"stringValue": "Couldn't do that."}},
                        {"key": "llm.tool_notes", "value": {"stringValue": json.dumps(["design_voice->error: HTTP 403"])}},
                    ],
                }]
            }]
        }]
    }
    (face_mem / "traces.jsonl").write_text(json.dumps(trace_env) + "\n", encoding="utf-8")

    room_events: dict[str, list[dict]] = {
        "!face:test": [
            {"event_id": "$e1", "type": "m.room.message", "sender": "@zaum-outside-face:test", "content": {"body": "hello"}},
        ],
        "!prime:test": [],
    }

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/messages"):
            room_id = path.split("/rooms/")[1].split("/messages")[0]
            return httpx.Response(200, json={"chunk": list(reversed(room_events.get(room_id, [])))})
        if request.method == "PUT" and "/send/m.room.message/" in path:
            room_id = path.split("/rooms/")[1].split("/send/")[0]
            body = json.loads(request.content.decode("utf-8"))
            eid = f"$sent-{len(room_events[room_id]) + 1}"
            room_events[room_id].append({
                "event_id": eid,
                "type": "m.room.message",
                "sender": request.url.params.get("user_id", "@inside:test"),
                "content": body,
            })
            return httpx.Response(200, json={"event_id": eid})
        return httpx.Response(404, json={})

    face_pair = {"being": "face", "inside": "@zaum-inside-face:test", "outside": "@zaum-outside-face:test", "room": "!face:test", "indexer": "@memory:test"}
    prime_pair = {"being": "prime", "inside": "@zaum-inside-prime:test", "outside": "@zaum-outside-prime:test", "room": "!prime:test", "indexer": "@memory:test"}

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
            face_loop = InsideLoop(
                being="face",
                dsn="postgresql://unused",
                homeserver="http://synapse.test",
                as_token="tok",
                state_path=tmp_path / "inside_state" / "face.json",
                face_memory_dir=face_mem,
                http=http,
            )
            snap1 = await face_loop.tick(pair=face_pair, prime_pair=prime_pair)
            assert snap1["status"] == "awake"
            assert snap1["events_seen"] == 1
            assert snap1["proposals_sent"] == 1
            assert len(room_events["!prime:test"]) == 1
            proposal = json.loads(room_events["!prime:test"][0]["content"]["body"])
            assert proposal["kind"] == "inside_proposal"
            assert proposal["from_being"] == "face"
            assert {f["kind"] for f in proposal["findings"]} == {"slow_turn", "tool_error"}

            # Second tick with no new events/traces is idempotent
            snap2 = await face_loop.tick(pair=face_pair, prime_pair=prime_pair)
            assert snap2["events_seen"] == 1
            assert snap2["proposals_sent"] == 1

            # Prime inside loop picks up the bubbled proposal
            prime_loop = InsideLoop(
                being="prime",
                dsn="postgresql://unused",
                homeserver="http://synapse.test",
                as_token="tok",
                state_path=tmp_path / "inside_state" / "prime.json",
                face_memory_dir=face_mem,
                http=http,
            )
            psnap = await prime_loop.tick(pair=prime_pair)
            assert psnap["status"] == "awake"
            assert psnap["events_seen"] == 1
            assert psnap["proposals_received"] == 1

    asyncio.run(_run())
