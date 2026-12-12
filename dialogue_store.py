"""The internal dialogue in the being's store, as the runtimes use it (internal-dialogue 1.3, ratified by the human
2026-11-15).

The runtimes reach their dialogue through `MatrixDialogue` and through reads of the dialogue room on their Matrix
client. To move the dialogue into the being's store without rewriting either runtime, three pieces stand in:

- `StoreRoom` shows the store dialogue (being API `/dialogue`) as one Matrix-shaped room, `!dialogue:<being>.zaum`:
  each message is an event `$dialogue-<id>` from the configured side's identity, a reply carries `m.in_reply_to`,
  and the inside's sources and request binding ride as `zaum.dialogue_sources` and `zaum.request_funding`, exactly as the
  Matrix dialogue carried them. Sending stores the message through the being API, which fixes the sender.
- `BeingDialogue` is `MatrixDialogue` over a `StoreRoom`: the same checks (only the inside records sources or funds
  a request, a message names its transaction), and `accept` turns a queued store message into the event a runtime
  takes, the shape `MatrixDialogue.receive` gives.
- `RoutedMatrix` gives the inside one client: the dialogue room is the store, every other room is Matrix.
  `DialogueQueue` hands the runtimes their work with queued dialogue messages already accepted.

Nothing here falls back to Matrix: a store dialogue room is only ever read from and written to the store.
"""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime
from pathlib import Path
from typing import Optional

import request_funding
from dialogue import DialogueDenied, MatrixDialogue
from inside.matrix import message

PREFIX = "$dialogue-"


def room_id_for(being: str) -> str:
    return f"!dialogue:{being}.zaum"


def _message_id(event_id: str) -> int:
    if not isinstance(event_id, str) or not event_id.startswith(PREFIX) or not event_id[len(PREFIX):].isdigit():
        raise ValueError(f"{event_id!r} is not a store dialogue message")
    return int(event_id[len(PREFIX):])


class StoreRoom:
    """The store dialogue as one Matrix-shaped room, read and written through the being API."""

    def __init__(self, being_client, being: str, *, inside_id: str, outside_id: str, side: str) -> None:
        if side not in ("inside", "outside"):
            raise ValueError("a store room belongs to the inside or the outside")
        self.being_client, self.being = being_client, being
        self.room_id = self.store_room_id = room_id_for(being)
        self.ids = {"inside": inside_id, "outside": outside_id}
        self.user_id = self.ids[side]

    def raw(self, m: dict) -> dict:
        """A store message as a Matrix room event."""
        content: dict = {"msgtype": "m.text", "body": m["body"]}
        if m.get("reply_to") is not None:
            content["m.relates_to"] = {"m.in_reply_to": {"event_id": f"{PREFIX}{m['reply_to']}"}}
        if m.get("sources") is not None:
            content["zaum.dialogue_sources"] = copy.deepcopy(m["sources"])
        if m.get("funding") is not None:
            content["zaum.request_funding"] = copy.deepcopy(m["funding"])
        ts = int(datetime.fromisoformat(m["created_at"]).timestamp() * 1000)
        return {"type": "m.room.message", "sender": self.ids[m["speaker"]], "event_id": f"{PREFIX}{m['id']}",
                "origin_server_ts": ts, "content": content}

    def _check(self, room_id: str) -> None:
        if room_id != self.room_id:
            raise DialogueDenied(f"{room_id} is not this being's store dialogue")

    async def joined_members(self, room_id: str) -> list[str]:
        self._check(room_id)
        return sorted(self.ids.values())

    async def _all(self) -> list[dict]:
        out, after = [], 0
        while True:
            page = await asyncio.to_thread(self.being_client.read_dialogue, after, 1000)
            out += page
            if len(page) < 1000:
                return out
            after = page[-1]["seq"]

    async def history(self, room_id: str) -> list[dict]:
        self._check(room_id)
        return [message(room_id, self.raw(m)) for m in await self._all()]

    async def recent(self, room_id: str, limit: int) -> list[dict]:
        return (await self.history(room_id))[-limit:]

    async def page(self, room_id: str, before: Optional[str], limit: int) -> dict:
        msgs = await self.history(room_id)
        end = next((i for i, m in enumerate(msgs) if m["event_id"] == before), len(msgs)) if before else len(msgs)
        start = max(0, end - limit)
        return {"messages": msgs[start:end], "earlier": msgs[start]["event_id"] if start > 0 else None}

    async def event(self, room_id: str, event_id: str) -> dict:
        self._check(room_id)
        m = await asyncio.to_thread(self.being_client.dialogue_message, _message_id(event_id))
        return message(room_id, self.raw(m))

    async def thread(self, room_id: str, root: str) -> list[dict]:
        return [await self.event(room_id, root)]  # the store dialogue has no threads

    async def send(self, room_id: str, text: str, txn: str, reply_to: Optional[str] = None,
                   thread: Optional[str] = None, extra: Optional[dict] = None) -> str:
        self._check(room_id)
        if thread is not None:
            raise ValueError("the store dialogue has no threads")
        extra = extra or {}
        if set(extra) - {"zaum.dialogue_sources", "zaum.request_funding"}:
            raise ValueError(f"the store dialogue carries no {sorted(set(extra))}")
        stored = await asyncio.to_thread(
            self.being_client.send_dialogue, text, txn,
            _message_id(reply_to) if reply_to is not None else None,
            extra.get("zaum.dialogue_sources"), extra.get("zaum.request_funding"))
        return f"{PREFIX}{stored['id']}"


class BeingDialogue(MatrixDialogue):
    """`MatrixDialogue`'s contract over the being's store."""

    def __init__(self, room: StoreRoom, *, stop_path: Path | None = None) -> None:
        super().__init__(room, room_id=room.room_id, inside_id=room.ids["inside"], outside_id=room.ids["outside"],
                         allowed_members=sorted(room.ids.values()), stop_path=stop_path, logical_ids=True)
        self.room = room

    async def check_membership(self) -> None:
        """There is no room membership to lose: the being API admits exactly this being's two signed sides, and
        refuses anything else on every call. A recorded stop still holds."""
        self.ensure_available()

    def accept(self, event: dict) -> dict:
        """A queued store message (work event of kind dialogue) as the event a runtime takes."""
        if event.get("kind") != "dialogue" or "speaker" not in event:
            return event
        m = {**event["payload"]}
        raw = self.room.raw(m)
        if raw["sender"] == self.matrix.user_id:
            raise DialogueDenied("a side is never woken by its own dialogue message")
        relations = raw["content"].get("m.relates_to", {})
        accepted = {"kind": "dialogue", "room_id": self.room_id, "event_id": raw["event_id"],
                    "source_key": event["source_key"], "sender": raw["sender"], "ts": raw["origin_server_ts"],
                    "body": m["body"], "relations": copy.deepcopy(relations)}
        if m.get("funding") is not None:
            if raw["sender"] != self.inside_id:
                raise DialogueDenied("only the inside authorizes a funded request")
            accepted["funding"] = request_funding.arrived(m["funding"], m["body"])
        # The queue's own fields stay, so the work's bookkeeping is unchanged.
        return {**accepted, **{k: event[k] for k in ("id", "taken_on_attempt", "queued_at") if k in event}}


class RoutedMatrix:
    """The inside's one client: its store dialogue room goes to the store, every other room to Matrix."""

    def __init__(self, matrix, room: StoreRoom) -> None:
        if matrix.user_id != room.user_id:
            raise ValueError("the inside's Matrix identity and its store dialogue identity differ")
        self.matrix, self.room = matrix, room
        self.user_id = matrix.user_id
        self.store_room_id = room.room_id

    def __getattr__(self, name):
        return getattr(self.matrix, name)

    def _for(self, room_id: str):
        return self.room if room_id == self.room.room_id else self.matrix

    async def joined_members(self, room_id): return await self._for(room_id).joined_members(room_id)
    async def history(self, room_id): return await self._for(room_id).history(room_id)
    async def recent(self, room_id, limit): return await self._for(room_id).recent(room_id, limit)
    async def page(self, room_id, before, limit): return await self._for(room_id).page(room_id, before, limit)
    async def event(self, room_id, event_id): return await self._for(room_id).event(room_id, event_id)
    async def thread(self, room_id, root): return await self._for(room_id).thread(room_id, root)

    async def send(self, room_id, text, txn, reply_to=None, thread=None, extra=None):
        return await self._for(room_id).send(room_id, text, txn, reply_to, thread, extra)

    async def joined_rooms(self) -> dict:
        rooms = await self.matrix.joined_rooms()
        rooms[self.room.room_id] = {"label": "internal dialogue (being store)",
                                    "members": await self.room.joined_members(self.room.room_id)}
        return rooms


class DialogueQueue:
    """The being client, with each claimed work's queued dialogue messages accepted by the dialogue."""

    def __init__(self, being_client, dialogue: BeingDialogue) -> None:
        self.being_client, self.dialogue = being_client, dialogue

    def __getattr__(self, name):
        return getattr(self.being_client, name)

    def claim(self, owner: str, wait_s: float):
        work = self.being_client.claim(owner, wait_s)
        if work is not None:
            work = {**work, "events": [self.dialogue.accept(e) for e in work["events"]]}
        return work
