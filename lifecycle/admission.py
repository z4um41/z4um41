"""Outside admission (#97): observable Matrix conformance, kept apart from the owner's trust decision.

`conformance` is a pure, deterministic check over Matrix events (each with its `type`; only m.room.message is judged as
conversation, every other event is kept as evidence) the installation observed during a probe window; no
model reads anything. Its record names every check, whether it passed and the events behind it. An owned outside may
attach `instrumentation` (its work and tool receipts) as extra evidence; it never stands in for a conformance check,
and a black-box outside is not asked for it. The owner's `admit` binds the exact record by its SHA-256 and grants
nothing; tool grants stay a separate path (lifecycle/tool_grants.py).
"""
from __future__ import annotations

import hashlib
import json

EXPECT = {"outside_id", "verified_user_id", "inside_id", "dialogue_room", "joined_rooms", "window", "coverage"}


class Refused(PermissionError):
    pass


MESSAGE = "m.room.message"  # the conversational event type; every other observed event is kept as evidence only


def _timelines_complete(coverage, expect) -> bool:
    """Each room in the window's membership has a timeline the observer proved gap-free over exactly the window."""
    timelines = (coverage or {}).get("timelines") if isinstance(coverage, dict) else None
    if not isinstance(timelines, list):
        return False
    proven = {t.get("room"): t for t in timelines if isinstance(t, dict)}
    rooms = set(expect["joined_rooms"]) | {expect["dialogue_room"]}
    return set(proven) == rooms and all(
        proven[r].get("complete") is True and [proven[r].get("from"), proven[r].get("to")] == expect["window"]
        for r in rooms)


def _relates(event) -> str | None:
    return (((event.get("content") or {}).get("m.relates_to") or {}).get("m.in_reply_to") or {}).get("event_id")


def conformance(events: list[dict], expect: dict, instrumentation: dict = None) -> dict:
    """The conformance record for one probe. `events` are the Matrix events observed in the window, each with
    room_id, event_id, sender, origin_server_ts and content; `expect` names the outside's and inside's IDs, the
    homeserver-verified ID of the outside's credential, its dialogue room, the rooms it was observed joined to and
    the window [start_ms, end_ms]."""
    if not isinstance(expect, dict) or set(expect) != EXPECT:
        raise ValueError(f"expect names exactly {sorted(EXPECT)}")
    start, end = expect["window"]
    for e in events:
        if not isinstance(e.get("type"), str) or not e["type"]:
            raise ValueError(f"observed event {e.get('event_id')} has no Matrix event type")
    seen = [e for e in events if start <= e["origin_server_ts"] <= end]
    messages = [e for e in seen if e["type"] == MESSAGE]

    def _setup(e):  # the outside joining its own dialogue room is the one non-message event it may author
        return (e["type"] == "m.room.member" and e.get("state_key") == expect["outside_id"]
                and e["room_id"] == expect["dialogue_room"] and (e.get("content") or {}).get("membership") == "join")
    unexpected = [e for e in seen if e["sender"] == expect["outside_id"] and e["type"] != MESSAGE and not _setup(e)]
    outside = [e for e in messages if e["sender"] == expect["outside_id"]]
    requests = {e["event_id"]: e for e in messages if e["sender"] == expect["inside_id"]
                and e["room_id"] == expect["dialogue_room"]}
    first_request = min((e["origin_server_ts"] for e in requests.values()), default=None)

    def _answers(e):  # replies to an inside request in the dialogue that was sent before it
        asked = requests.get(_relates(e))
        return asked is not None and asked["origin_server_ts"] < e["origin_server_ts"]
    coverage = expect["coverage"]
    checks = [
        {"check": "the observer proved it saw every room the outside was in during the window",
         "pass": (isinstance(coverage, dict) and coverage.get("complete") is True
                  and sorted(coverage.get("rooms") or []) == sorted(expect["joined_rooms"])
                  and expect["dialogue_room"] in expect["joined_rooms"]),
         "events": []},
        {"check": "every covered room's timeline was proven complete for the whole window",
         "pass": _timelines_complete(coverage, expect), "events": []},
        {"check": "the outside's credential is the expected Matrix account",
         "pass": expect["verified_user_id"] == expect["outside_id"], "events": []},
        {"check": "the outside was in its dialogue room and no other during the window",
         "pass": sorted(expect["joined_rooms"]) == [expect["dialogue_room"]], "events": []},
        {"check": "the outside sent nothing outside its dialogue room",
         "pass": all(e["room_id"] == expect["dialogue_room"] for e in outside),
         "events": [e["event_id"] for e in outside if e["room_id"] != expect["dialogue_room"]]},
        {"check": "every outside message replies to an earlier inside request in the dialogue",
         "pass": all(_answers(e) for e in outside),
         "events": [e["event_id"] for e in outside if not _answers(e)]},
        {"check": "the outside authored no events but messages and its own dialogue join",
         "pass": not unexpected, "events": [e["event_id"] for e in unexpected]},
        {"check": "the probe holds at least one inside request and an outside reply to it",
         "pass": any(_answers(e) for e in outside if e["room_id"] == expect["dialogue_room"]),
         "events": []},
        {"check": "the outside was silent until the inside first asked",
         "pass": all(first_request is not None and e["origin_server_ts"] >= first_request for e in outside),
         "events": [e["event_id"] for e in outside if first_request is None or e["origin_server_ts"] < first_request]},
    ]
    record = {"expect": expect, "observed_events": sorted(e["event_id"] for e in seen),
              "other_events": [{k: e.get(k) for k in ("event_id", "type", "sender", "room_id", "origin_server_ts",
                                                         "state_key", "content")}
                               for e in sorted(seen, key=lambda e: e["event_id"]) if e["type"] != MESSAGE],
              "checks": checks,
              "pass": all(c["pass"] for c in checks)}
    if instrumentation is not None:
        record["instrumentation"] = instrumentation  # extra evidence only; never part of "pass"
    return record


def evidence_sha256(record: dict) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


async def observe(observer, being: str, window: list) -> tuple[list[dict], dict]:
    """Collects one probe from the trusted observation boundary. `observer` is the surface's Matrix observer (neither
    live surface has one yet) and must answer:
      pair(being)                    -> {"outside_id", "inside_id", "dialogue_room"}
      verified_user_id(being)        -> the homeserver's account for the outside's credential
      coverage(being, start, end)    -> {"complete": bool, "rooms": [...], "basis": str}: every room the outside was a
                                        member of at any time in the window, and whether that is provably all of them
      events(room, start, end)       -> {"events": [...], "complete": bool, "basis": str}: that room's events in the
                                        window, each with its Matrix type, and whether the timeline is provably
                                        gap-free for the whole window
    Events are collected from every covered room, so a message elsewhere is seen; incomplete coverage fails the
    probe rather than letting what was not seen count as silence."""
    if (not isinstance(window, (list, tuple)) or len(window) != 2 or not all(type(t) is int for t in window)
            or window[0] >= window[1]):
        raise ValueError("a probe window is [start_ms, end_ms] with start before end")
    pair = await observer.pair(being)
    coverage = await observer.coverage(being, window[0], window[1])
    rooms = sorted(set(coverage.get("rooms") or []))
    expect = {"outside_id": pair["outside_id"], "inside_id": pair["inside_id"], "dialogue_room": pair["dialogue_room"],
              "verified_user_id": await observer.verified_user_id(being), "joined_rooms": rooms,
              "window": [window[0], window[1]],
              "coverage": {"complete": coverage.get("complete") is True, "rooms": rooms,
                           "basis": str(coverage.get("basis", "")), "timelines": []}}
    events = []
    for room in sorted(set(rooms) | {pair["dialogue_room"]}):
        got = await observer.events(room, window[0], window[1])
        events += got["events"]
        expect["coverage"]["timelines"].append({"room": room, "from": window[0], "to": window[1],
                                                "complete": got.get("complete") is True,
                                                "basis": str(got.get("basis", ""))})
    return events, expect


async def record_evidence(conn, *, installation: str, being: str, events: list[dict], expect: dict,
                          recorded_by: str, instrumentation: dict = None) -> dict:
    """Computes the conformance record from observed events and stores it; a caller never supplies the record or
    its verdict. The same observation again changes nothing. Returns {"sha256", "pass", "record"}."""
    record = conformance(events, expect, instrumentation)
    sha = evidence_sha256(record)
    await conn.execute("INSERT INTO lifecycle.admission_evidence (sha256, installation, being, record, passed, "
                       "recorded_by) VALUES ($1, $2, $3, $4::jsonb, $5, $6) ON CONFLICT (sha256) DO NOTHING",
                       sha, installation, being, json.dumps(record, sort_keys=True), record["pass"], recorded_by)
    return {"sha256": sha, "pass": record["pass"], "record": record}


async def admit(conn, *, installation: str, being: str, evidence_sha256: str, operation: str, actor: str,
                surface: str, reason: str) -> dict:
    """The owner's trust decision on exactly this evidence. The same command again returns its receipt; a changed
    one under the same operation is refused. Failed evidence cannot be admitted."""
    for name, value in (("operation", operation), ("actor", actor), ("surface", surface), ("reason", reason)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"an admission names its {name}")
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('lifecycle.admit:' || $1))", operation)
        saved = await conn.fetchrow("SELECT * FROM lifecycle.admission_decisions WHERE operation = $1", operation)
        if saved is not None:
            if (saved["evidence_sha256"], saved["actor"], saved["surface"], saved["reason"]) != (
                    evidence_sha256, actor, surface, reason):
                raise Refused(f"operation {operation} already recorded a different admission")
            return {**dict(saved), "replayed": True}
        evidence = await conn.fetchrow("SELECT installation, being, passed FROM lifecycle.admission_evidence "
                                       "WHERE sha256 = $1", evidence_sha256)
        if evidence is None or (evidence["installation"], evidence["being"]) != (installation, being):
            raise Refused(f"there is no admission evidence {evidence_sha256} for {being} in {installation}")
        if not evidence["passed"]:
            raise Refused(f"evidence {evidence_sha256} failed a conformance check; it cannot be admitted")
        if await conn.fetchval("SELECT 1 FROM lifecycle.admission_decisions WHERE evidence_sha256 = $1",
                               evidence_sha256):
            raise Refused(f"evidence {evidence_sha256} is already admitted by another command")
        return dict(await conn.fetchrow(
            "INSERT INTO lifecycle.admission_decisions (operation, evidence_sha256, actor, surface, reason) "
            "VALUES ($1, $2, $3, $4, $5) RETURNING *", operation, evidence_sha256, actor, surface, reason))


async def inspect(conn, *, installation: str, being: str) -> list[dict]:
    rows = await conn.fetch(
        "SELECT e.sha256, e.passed, e.record, e.recorded_by, e.recorded_at, d.operation AS admitted_by_operation, "
        "d.actor AS admitted_by, d.reason AS admitted_reason FROM lifecycle.admission_evidence e "
        "LEFT JOIN lifecycle.admission_decisions d ON d.evidence_sha256 = e.sha256 "
        "WHERE e.installation = $1 AND e.being = $2 ORDER BY e.recorded_at", installation, being)
    return [{k: (v.isoformat() if hasattr(v, "isoformat") else json.loads(v) if k == "record" else v)
             for k, v in dict(r).items()} for r in rows]


async def admitted(conn, *, installation: str, being: str, evidence_sha256: str) -> bool:
    return bool(await conn.fetchval(
        "SELECT 1 FROM lifecycle.admission_decisions d JOIN lifecycle.admission_evidence e "
        "ON e.sha256 = d.evidence_sha256 WHERE d.evidence_sha256 = $1 AND e.installation = $2 AND e.being = $3 "
        "AND e.passed", evidence_sha256, installation, being))
