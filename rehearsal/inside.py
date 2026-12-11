"""The inside's fixtures for a rehearsal (scripted-mock-tools, ratified 2026-11-15).

In a rehearsal the inside is the real `inside.runtime.Inside`, given fixtures where it would reach the world:

- `FixtureMatrix` stands in for the Matrix client. Rooms, members and events come from the fixture file. A send is
  written to the rehearsal record as a simulated outcome and appended to the in-memory room, which both sides of a
  rehearsing pair may share; it is delivered nowhere. It has no sync: the rehearsal runner queues each input and
  relays what one side said in the dialogue room to the other.
- `FixtureMemory` stands in for the memory API: access to the fixture's rooms, and fixed search results.
- `FixtureTools` runs every tool call. Only the inside's fixture tools run (rehearsal/script.py FIXTURE_TOOLS); a
  call to any other tool is refused and recorded. Reads answer from fixed data keyed by their exact arguments, and
  a read the fixture does not cover fails, so a rehearsal never falls back to a real source. Writes and sends are
  recorded only.

The fixture file is pinned by its SHA-256, which the record states first.

    {"being": "skywatch",
     "rooms": {"!dm:example": {"label": "Owner", "members": ["@skywatch:example", "@owner:example"],
                               "events": [<Matrix room events, oldest first>]}},
     "store": [{"sql": "SELECT ...", "result": <what read_store returns>}],
     "summaries": [{"room_id": "...", "summary_id": "...", "thread": null, "result": <...>}],
     "repo": {"README.md": "..."},
     "memory": [{"query": "...", "scope": {"room_id": "..."}, "found": [...]}],
     "recall": [{"words": "...", "result": "..."}]}
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Optional

import request_funding
from inside.matrix import message
from rehearsal.record import Record
from rehearsal.script import FIXTURE_TOOLS

KEYS = {"being", "rooms", "store", "summaries", "repo", "memory", "recall"}


class FixtureMissing(LookupError):
    """A read the fixture does not cover: it fails rather than reach a real source."""


def load(path: Path) -> tuple[dict, str]:
    raw = Path(path).read_bytes()
    fixtures = json.loads(raw)
    if not isinstance(fixtures, dict) or set(fixtures) - KEYS or "being" not in fixtures:
        raise ValueError(f"inside fixtures take {sorted(KEYS)} and must name the being")
    for room_id, room in (fixtures.get("rooms") or {}).items():
        if not isinstance(room, dict) or not isinstance(room.get("members"), list) \
                or not isinstance(room.get("events", []), list):
            raise ValueError(f"fixture room {room_id} needs members and a list of events")
    return fixtures, hashlib.sha256(raw).hexdigest()


class FixtureMatrix:
    def __init__(self, user_id: str, fixtures: dict, record: Record, rooms: Optional[dict] = None) -> None:
        """`rooms`, when given, is a rooms object shared with the other side's FixtureMatrix."""
        self.user_id, self.record = user_id, record
        self.rooms = rooms if rooms is not None else json.loads(json.dumps(fixtures.get("rooms") or {}))
        self.sent = 0

    def _room(self, room_id: str) -> dict:
        if room_id not in self.rooms:
            raise FixtureMissing(f"the rehearsal fixtures have no room {room_id}")
        return self.rooms[room_id]

    def _messages(self, room_id: str) -> list[dict]:
        return [m for m in (message(room_id, e) for e in self._room(room_id).get("events", [])
                            if e.get("type") == "m.room.message") if not m["edit"]]

    async def verify_identity(self) -> None:
        return None

    async def sync(self, since, timeout_ms=30000):
        raise RuntimeError("a rehearsal has no Matrix sync; its runner queues the inputs")

    async def joined_members(self, room_id: str) -> list[str]:
        return sorted(self._room(room_id)["members"])

    async def joined_rooms(self) -> dict:
        return {r: {"label": room.get("label"), "members": sorted(room["members"])}
                for r, room in self.rooms.items() if self.user_id in room["members"]}

    async def history(self, room_id: str) -> list[dict]:
        return self._messages(room_id)

    async def recent(self, room_id: str, limit: int) -> list[dict]:
        return self._messages(room_id)[-limit:]

    async def page(self, room_id: str, before: Optional[str], limit: int) -> dict:
        msgs = self._messages(room_id)
        end = next((i for i, m in enumerate(msgs) if m["event_id"] == before), len(msgs)) if before else len(msgs)
        start = max(0, end - limit)
        return {"messages": msgs[start:end], "earlier": msgs[start]["event_id"] if start > 0 else None}

    async def event(self, room_id: str, event_id: str) -> dict:
        for e in self._room(room_id).get("events", []):
            if e.get("event_id") == event_id:
                return message(room_id, e)
        raise FixtureMissing(f"the rehearsal fixtures have no event {event_id} in {room_id}")

    async def thread(self, room_id: str, root: str) -> list[dict]:
        return [await self.event(room_id, root)] + [m for m in self._messages(room_id) if m.get("thread") == root]

    async def send(self, room_id: str, text: str, txn: str, reply_to: Optional[str] = None,
                   thread: Optional[str] = None, extra: Optional[dict] = None) -> str:
        room = self._room(room_id)
        if self.user_id not in room["members"]:
            raise PermissionError(f"{self.user_id} is not in {room_id}")
        for e in room.setdefault("events", []):  # Matrix shows a repeated send with the same txn only once
            if e.get("sender") == self.user_id and e.get("unsigned", {}).get("transaction_id") == txn:
                return e["event_id"]
        event_id = f"$rehearsal-{self.record.side}-{self.sent}"  # the same in every run of a script
        self.sent += 1
        content: dict = {"msgtype": "m.text", "body": text, **(extra or {})}
        if thread:
            content["m.relates_to"] = {"rel_type": "m.thread", "event_id": thread, "is_falling_back": not reply_to,
                                       "m.in_reply_to": {"event_id": reply_to or thread}}
        elif reply_to:
            content["m.relates_to"] = {"m.in_reply_to": {"event_id": reply_to}}
        ts = max([e.get("origin_server_ts", 0) for r in self.rooms.values() for e in r.get("events", [])] + [0]) + 1
        room["events"].append({"type": "m.room.message", "sender": self.user_id, "event_id": event_id,
                               "origin_server_ts": ts, "content": content, "unsigned": {"transaction_id": txn}})
        self.record.write("simulated_send", room_id=room_id, text=text, txn=txn, reply_to=reply_to, thread=thread,
                          extra=extra, event_id=event_id, delivered=False)
        return event_id


class FixtureMemory:
    def __init__(self, user_id: str, fixtures: dict, record: Record) -> None:
        self.user_id, self.fixtures, self.record = user_id, fixtures, record

    def access(self, room_id: str) -> dict:
        """As the memory API: only a room this side is a member of now."""
        room = (self.fixtures.get("rooms") or {}).get(room_id)
        if room is None:
            raise PermissionError(f"{room_id} is not a rehearsal fixture room")
        if self.user_id not in room["members"]:
            raise PermissionError(f"{self.user_id} is not a member of {room_id}")
        return {"as": self.user_id, "room_id": room_id}

    def search(self, query, count=None, scope=None, *, operation=None) -> dict:
        # Passive recall searches on every turn, so each query needs its fixture entry; "found": [] is how a
        # fixture says a search finds nothing. A miss is recorded, and passive recall shows it as an error in the
        # turn's situation, never as an empty result.
        if isinstance(scope, dict) and "room_id" in scope:
            self.access(scope["room_id"])
        try:
            return _search(self.fixtures, query, scope)
        except FixtureMissing as e:
            self.record.write("fixture_missing", source="memory", query=query, scope=scope, error=str(e))
            raise


class FixtureTools:
    """Every tool call of a rehearsing inside comes here instead of to its real handler."""

    def __init__(self, fixtures: dict, sha256: str, record: Record) -> None:
        self.fixtures, self.record = fixtures, record
        record.write("fixtures", being=fixtures["being"], fixtures_sha256=sha256)

    def _keyed(self, section: str, match: dict) -> Any:
        for item in self.fixtures.get(section) or []:
            if all(item.get(k) == v for k, v in match.items()):
                return item["result"]
        raise FixtureMissing(f"the rehearsal fixtures have no {section} entry for {json.dumps(match)}")

    async def run(self, name: str, args: dict, cause: list[dict], inside, txn: str) -> str:
        """`inside` is the rehearsing Inside: its fixture Matrix, its model client and its dialogue."""
        self.record.write("tool_call", tool=name, arguments=args, txn=txn)
        try:
            result = await self._run(name, args, cause, inside, txn)
        except Exception as e:
            self.record.write("tool_result", tool=name, ok=False, error=f"{type(e).__name__}: {e}")
            raise
        self.record.write("tool_result", tool=name, ok=True, result=result)
        return result

    async def _run(self, name: str, args: dict, cause: list[dict], inside, txn: str) -> str:
        matrix = inside.matrix
        if name not in FIXTURE_TOOLS["inside"]:
            raise PermissionError(f"{name} has no inside fixture; a rehearsal runs only fixture tools")
        if name == "read_store":
            return json.dumps(self._keyed("store", {"sql": args["sql"]}), ensure_ascii=False, default=str)
        if name == "search_memory":
            from history.memory_modes import mode, read
            if mode(args) == 'meaning':
                return json.dumps(_search(self.fixtures, args["query"], args.get("scope")), ensure_ascii=False)
            if 'summary_id' in args:
                return json.dumps(self._keyed("summaries", {"room_id": args['scope']['room_id'],
                    "summary_id": args['summary_id'], "thread": args['scope'].get('thread')}), ensure_ascii=False)
            return json.dumps(await read(matrix, inside.being, inside.memory, args), ensure_ascii=False)
        if name == "recall":
            return self._keyed("recall", {"words": args["words"]})
        if name == "send_matrix":
            if args["room_id"] not in await matrix.joined_rooms():
                raise PermissionError(f"{args['room_id']} is not one of your rooms")
            event = await matrix.send(args["room_id"], args["text"], txn, args.get("reply_to") or None,
                                      args.get("thread") or None)
            return f"Rehearsal: recorded for {args['room_id']} ({event}); not delivered."
        if name == "ask_outside":
            # The real ask: it carries its request binding and no budget (the rehearsal's $0 envelope refuses any
            # paid attempt the outside makes for it); the dialogue send goes to the fixture room, where the runner
            # relays it to the outside.
            sources = [{k: e.get(k) for k in ("room_id", "event_id", "sender", "thread")}
                       for e in cause if e["kind"] == "matrix"]
            result = await request_funding.send_ask(inside.dialogue, task=args["request"], transaction_id=txn,
                                                    sources=sources)
            self.record.write("simulated_dialogue", to="outside", text=args["request"], txn=txn,
                              funding=result, delivered=False)
            return json.dumps({**result, "asked_for": sources, "rehearsal": "relayed by the rehearsal runner, "
                               "not delivered over Matrix"}, ensure_ascii=False)
        if name in ("schedule", "cancel_schedule", "update_self"):
            self.record.write(f"simulated_{name}", arguments=args, txn=txn, applied=False)
            return f"Rehearsal: {name} is recorded; nothing was changed."
        raise PermissionError(f"{name} has no inside fixture handler")


def _search(fixtures: dict, query: str, scope: Optional[dict] = None) -> dict:
    """An entry answers only its exact query in its exact scope; an entry without a scope answers only an unscoped
    search, never a scoped one, so one scope's fixture cannot answer another's."""
    for item in fixtures.get("memory") or []:
        if item["query"] == query and item.get("scope") == scope:
            return {"found": item["found"]}
    raise FixtureMissing(f"the rehearsal fixtures have no memory search for {query!r} in scope {scope}")
