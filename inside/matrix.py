"""The Matrix calls an inside needs: sync, read a room's recent messages and threads, and send, as a reply or in a
thread. Plain HTTP to the homeserver."""
from __future__ import annotations

import json
from typing import Optional
from urllib.parse import quote

import httpx

FILTER = json.dumps({"presence": {"types": []}, "account_data": {"types": []},
                     "room": {"timeline": {"limit": 50}, "state": {"lazy_load_members": True},
                              "ephemeral": {"types": []}}})


# The relations API is served under v1 only; paths starting with this leave the v3 base.
V1 = "/_matrix/client/v1"


class MatrixError(RuntimeError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


class Matrix:
    def __init__(self, homeserver: str, token: str, user_id: str) -> None:
        self.user_id = user_id
        self.http = httpx.AsyncClient(base_url=homeserver.rstrip("/"),
                                      headers={"Authorization": f"Bearer {token}"}, timeout=90)

    async def _req(self, method: str, path: str, **kw) -> dict:
        r = await self.http.request(method, path if path.startswith(V1) else "/_matrix/client/v3" + path, **kw)
        if r.status_code != 200:
            raise MatrixError(f"Matrix {method} {path.split('?')[0]}: HTTP {r.status_code}: {r.text}", r.status_code)
        return r.json()

    async def verify_identity(self) -> None:
        """Match the configured side to the homeserver-authenticated token owner."""
        identity = await self._req("GET", "/account/whoami")
        if identity.get("user_id") != self.user_id:
            raise PermissionError("Matrix token does not belong to the configured side")

    async def sync(self, since: Optional[str], timeout_ms: int = 30000) -> dict:
        params = {"filter": FILTER, "timeout": str(timeout_ms if since else 0)}
        if since:
            params["since"] = since
        return await self._req("GET", "/sync", params=params)

    async def imported_events(self, room_id, being):
        value = await self._req('GET', '/rooms/' + quote(room_id, safe='') + '/state/zaum.history_import/' + quote(being, safe=''))
        if value.get('being') != being or not isinstance(value.get('events'), dict):
            raise ValueError('Invalid dialogue import manifest')
        return set(value['events'].values())

    async def joined_members(self, room_id: str) -> list[str]:
        """Current members of one room; a forbidden lookup is a membership denial."""
        try:
            data = await self._req("GET", f"/rooms/{quote(room_id, safe='')}/joined_members")
        except MatrixError as error:
            if error.status == 403:
                raise PermissionError("dialogue room membership access was denied") from error
            raise
        joined = data["joined"]
        if not isinstance(joined, dict) or not all(isinstance(k, str) and k.startswith("@") for k in joined):
            raise ValueError("Matrix joined_members returned malformed membership")
        return sorted(joined)

    async def active_members(self, room_id):
        state = await self._req('GET', '/rooms/' + quote(room_id, safe='') + '/members')
        return {e['state_key']: e['content']['membership'] for e in state['chunk']
                if e.get('type') == 'm.room.member' and e['content']['membership'] in ('join', 'invite')}

    async def joined_rooms(self) -> dict:
        """Each joined room's id, label and members."""
        out = {}
        for room in (await self._req("GET", "/joined_rooms"))["joined_rooms"]:
            q = quote(room, safe="")
            label = None
            for event, key in (("m.room.canonical_alias", "alias"), ("m.room.name", "name")):
                try:
                    label = label or (await self._req("GET", f"/rooms/{q}/state/{event}")).get(key)
                except RuntimeError:
                    pass
            members = sorted((await self._req("GET", f"/rooms/{q}/joined_members"))["joined"])
            out[room] = {"label": label, "members": members}
        return out

    async def recent(self, room_id: str, limit: int) -> list[dict]:
        q = quote(room_id, safe="")
        chunk = (await self._req("GET", f"/rooms/{q}/messages", params={"dir": "b", "limit": str(limit)}))["chunk"]
        msgs = [message(room_id, e) for e in reversed(chunk) if e.get("type") == "m.room.message"]
        return [m for m in msgs if not m["edit"]]

    async def history(self, room_id: str) -> list[dict]:
        """A room's whole history, oldest first, paged back to its start."""
        q, out, cursor = quote(room_id, safe=""), [], None
        while True:
            params = {"dir": "b", "limit": "100"}
            if cursor:
                params["from"] = cursor
            got = await self._req("GET", f"/rooms/{q}/messages", params=params)
            chunk = got.get("chunk") or []
            out += [message(room_id, e) for e in chunk if e.get("type") == "m.room.message"]
            cursor = got.get("end")
            if not chunk or not cursor:
                break
        return [m for m in reversed(out) if not m["edit"]]

    async def gap(self, room_id: str, prev_batch: str, since: str) -> list[dict]:
        """The events a sync skipped in a room (its timeline was limited): from the sync's prev_batch back to the
        position of the sync before, so every message reaches the inside."""
        q, out, cursor = quote(room_id, safe=""), [], prev_batch
        while cursor:
            got = await self._req("GET", f"/rooms/{q}/messages",
                                  params={"dir": "b", "limit": "100", "from": cursor, "to": since})
            chunk = got.get("chunk") or []
            out += chunk
            cursor = got.get("end") if chunk else None
        return list(reversed(out))

    async def page(self, room_id: str, before: Optional[str], limit: int) -> dict:
        """Messages before a position (newest first from the room's end when `before` is empty), oldest first,
        and the position to page further back from."""
        q = quote(room_id, safe="")
        params = {"dir": "b", "limit": str(limit)}
        if before:
            params["from"] = before
        got = await self._req("GET", f"/rooms/{q}/messages", params=params)
        msgs = [m for m in (message(room_id, e) for e in reversed(got.get("chunk") or [])
                            if e.get("type") == "m.room.message") if not m["edit"]]
        return {"messages": msgs, "earlier": got.get("end")}

    async def event(self, room_id: str, event_id: str) -> dict:
        q, e = quote(room_id, safe=""), quote(event_id, safe="")
        return message(room_id, await self._req("GET", f"/rooms/{q}/event/{e}"))

    async def thread(self, room_id: str, root: str) -> list[dict]:
        """A thread whole, oldest first: its root, then every message in it."""
        q, e = quote(room_id, safe=""), quote(root, safe="")
        replies, cursor = [], None
        while True:
            params = {"dir": "b", "limit": "100"}
            if cursor:
                params["from"] = cursor
            got = await self._req("GET", f"{V1}/rooms/{q}/relations/{e}/m.thread", params=params)
            replies += [message(room_id, ev) for ev in got.get("chunk") or [] if ev.get("type") == "m.room.message"]
            cursor = got.get("next_batch")
            if not cursor:
                break
        return [await self.event(room_id, root)] + sorted(replies, key=lambda m: m["ts"] or 0)

    async def send(self, room_id: str, text: str, txn: str, reply_to: Optional[str] = None,
                   thread: Optional[str] = None, extra: Optional[dict] = None) -> str:
        """Sends text, as a reply to a message, in a thread, or both. A reply to a message in a thread, or to the
        message a thread grows from, goes into that thread. Matrix shows a repeated send with the same txn, from the same account, only once."""
        q = quote(room_id, safe="")
        body: dict = {"msgtype": "m.text", "body": text, **(extra or {})}
        target = await self.event(room_id, reply_to) if reply_to else None
        thread = thread or (target or {}).get("thread") or None
        if not thread and reply_to:
            # A reply to a thread's first message belongs in that thread.
            e = quote(reply_to, safe="")
            rel = await self._req("GET", f"{V1}/rooms/{q}/relations/{e}/m.thread", params={"limit": "1"})
            if rel.get("chunk"):
                thread = reply_to
        if thread:
            latest = reply_to or (await self.thread(room_id, thread))[-1]["event_id"]
            body["m.relates_to"] = {"rel_type": "m.thread", "event_id": thread, "is_falling_back": not reply_to,
                                    "m.in_reply_to": {"event_id": latest}}
        elif reply_to:
            body["m.relates_to"] = {"m.in_reply_to": {"event_id": reply_to}}
        if target and target["sender"] != self.user_id:
            body["m.mentions"] = {"user_ids": [target["sender"]]}
        return (await self._req("PUT", f"/rooms/{q}/send/m.room.message/{txn}", json=body))["event_id"]


def message(room_id: str, event: dict) -> dict:
    """A message with what it relates to: `thread` is its thread's root, `reply_to` the message it answers (in a
    thread, only when it answers one message there). A reply's quoted fallback is taken off its body."""
    content = event.get("content") or {}
    rel = content.get("m.relates_to") or {}
    thread = rel.get("event_id") if rel.get("rel_type") == "m.thread" else None
    reply_to = (rel.get("m.in_reply_to") or {}).get("event_id")
    if thread and rel.get("is_falling_back", True):
        reply_to = None
    body = content.get("body", "")
    if reply_to and body.startswith("> "):
        lines = body.split("\n")
        while lines and lines[0].startswith(">"):
            lines.pop(0)
        body = "\n".join(lines).lstrip("\n")
    return {"room_id": room_id, "event_id": event.get("event_id"), "sender": event.get("sender"),
            "ts": event.get("origin_server_ts"), "body": body,
            **({"imported_from": content["zaum.import"]} if "zaum.import" in content else {}), "msgtype": content.get("msgtype"),
            "thread": thread, "reply_to": reply_to, "edit": rel.get("rel_type") == "m.replace",
            "scheduled": content.get("zaum.scheduled"),
            **({"notebook": content["zaum.notebook"]} if "zaum.notebook" in content else {}),
            "dialogue_sources": content.get("zaum.dialogue_sources")}


async def room_events(matrix, room_id: str, timeline: dict, since: str) -> list[dict]:
    """Recover and deduplicate one room's events without inventing timestamp order."""
    earlier = []
    if timeline.get("limited"):
        previous = timeline.get("prev_batch")
        if not isinstance(previous, str) or not previous:
            raise ValueError("limited Matrix timeline has no gap cursor")
        earlier = await matrix.gap(room_id, previous, since)
    events, seen = [], set()
    for event in earlier + list(timeline.get("events") or []):
        event_id = event.get("event_id")
        if not isinstance(event_id, str) or not event_id.startswith("$"):
            raise ValueError("Matrix timeline event lacks an event ID")
        if event_id not in seen:
            seen.add(event_id)
            events.append(event)
    return events


def limited_rooms(sync: dict) -> list[tuple[str, str]]:
    """Rooms whose timeline in this sync left events out, with the position to page back from."""
    return [(room_id, (room.get("timeline") or {}).get("prev_batch"))
            for room_id, room in (sync.get("rooms", {}).get("join") or {}).items()
            if (room.get("timeline") or {}).get("limited") and (room.get("timeline") or {}).get("prev_batch")]


def wanted(room_id: str, events: list[dict], me: str) -> list[dict]:
    """Messages from others, and the account's own scheduled messages to itself, in order."""
    out = []
    for e in events:
        if e.get("type") == "m.room.message":
            m = message(room_id, e)
            if not m["edit"] and not ("notebook" in m and e.get("sender") == me) and (e.get("sender") != me or m["scheduled"] is not None):
                out.append(m)
    return out


def new_messages(sync: dict, me: str) -> list[dict]:
    """Messages from others in joined rooms, and the account's own scheduled messages to itself, in order."""
    out = []
    for room_id, room in (sync.get("rooms", {}).get("join") or {}).items():
        for e in (room.get("timeline") or {}).get("events") or []:
            if e.get("type") == "m.room.message":
                m = message(room_id, e)
                if not m["edit"] and not ("notebook" in m and e.get("sender") == me) and (e.get("sender") != me or m["scheduled"] is not None):
                    out.append(m)
    return sorted(out, key=lambda m: m["ts"] or 0)


def invites(sync: dict) -> list[str]:
    return list((sync.get("rooms", {}).get("invite") or {}).keys())
