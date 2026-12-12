"""Private Matrix dialogue boundary, independent of either side's implementation.

Room provisioning and account authority belong to the lifecycle service. This
adapter checks the configured relationship and current room membership at use;
it does not certify an outside's hidden behavior or restrict other credentials.
"""
from __future__ import annotations

import copy
import request_funding
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timezone


class DialogueDenied(PermissionError):
    pass


class MatrixDialogue:
    """One account's connection to its peer in one private, continuous room.

    No model call is required to receive/send, and there is no open/close method.
    Silence has no state transition. Callers persist Matrix cursors and enqueue
    accepted event IDs idempotently; receipt alone does not dispatch any action.
    """

    def __init__(self, matrix, *, room_id: str, inside_id: str, outside_id: str,
                 allowed_members: list[str], stop_path: Path | None = None, logical_ids: bool = False, stop_store=None):
        if not isinstance(room_id, str) or not room_id.startswith("!"):
            raise ValueError("dialogue requires a configured room-shaped identifier")
        def valid_id(value):
            if not isinstance(value, str) or not value or len(value) > 255:
                return False
            if logical_ids:
                return all(char.isalnum() or char in "@:_-." for char in value)
            return value.startswith("@")
        if (not valid_id(inside_id) or not valid_id(outside_id) or inside_id == outside_id):
            kind = "logical" if logical_ids else "Matrix"
            raise ValueError(f"dialogue requires distinct inside and outside {kind} identities")
        if matrix.user_id not in (inside_id, outside_id):
            raise DialogueDenied("this account is not a side of the dialogue")
        if (not isinstance(allowed_members, list)
                or any(not valid_id(m) for m in allowed_members)
                or len(set(allowed_members)) != len(allowed_members)
                or not {inside_id, outside_id}.issubset(allowed_members)):
            raise ValueError("allowed_members must explicitly include both sides without duplicates")
        self.matrix = matrix
        self.room_id = room_id
        self.inside_id, self.outside_id = inside_id, outside_id
        self.peer_id = outside_id if matrix.user_id == inside_id else inside_id
        self.allowed_members = frozenset(allowed_members)
        self.stop_path = stop_path
        self.stop_store = stop_store

    def stopped(self) -> dict | None:
        if self.stop_store is not None:
            return self.stop_store.stopped()
        if self.stop_path is None or not self.stop_path.exists():
            return None
        record = json.loads(self.stop_path.read_text())
        if record.get("room_id") != self.room_id or record.get("matrix_id") != self.matrix.user_id:
            raise ValueError("dialogue stop record belongs to another identity or room")
        return record

    def ensure_available(self):
        record = self.stopped()
        if record is not None:
            raise DialogueDenied(f"dialogue is stopped pending owner recovery: {record['reason']}")

    def _remember_denial(self, error):
        if (self.stop_path is None and self.stop_store is None) or self.stopped() is not None:
            return
        record = {"room_id": self.room_id, "matrix_id": self.matrix.user_id,
                  "at": datetime.now(timezone.utc).isoformat(), "reason": str(error)}
        if self.stop_store is not None:
            self.stop_store.stop(record)
            return
        # Publish the first reason atomically; a crash must not leave a partial record.
        fd, temporary = tempfile.mkstemp(dir=self.stop_path.parent)
        try:
            with os.fdopen(fd, 'w') as handle:
                json.dump(record, handle)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, self.stop_path)
            except FileExistsError:
                self.stopped()  # Validate the concurrently published record.
            directory = os.open(self.stop_path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            os.unlink(temporary)

    async def check_membership(self) -> None:
        """Do not continue a revoked or unexpectedly shared relationship."""
        self.ensure_available()
        try:
            try:
                members = set(await self.matrix.joined_members(self.room_id))
            except PermissionError as error:
                raise DialogueDenied(str(error)) from error
            if not {self.matrix.user_id, self.peer_id}.issubset(members):
                raise DialogueDenied("a dialogue side is no longer a joined member")
            if not members.issubset(self.allowed_members):
                raise DialogueDenied("dialogue room contains an unauthorized member")
        except DialogueDenied as error:
            self._remember_denial(error)
            raise

    async def receive(self, room_id: str, event: dict) -> dict | None:
        try:
            return await self._receive(room_id, event)
        except DialogueDenied as error:
            self._remember_denial(error)
            raise

    async def _receive(self, room_id: str, event: dict) -> dict | None:
        """Accept a homeserver event from the peer; never trust identity in text.

        Input must come from the authenticated Matrix sync/history client, not
        arbitrary outside JSON. Own sends and non-message events do not wake a
        side. Edits are retained by Matrix but do not re-execute previous work.
        """
        if room_id != self.room_id:
            raise DialogueDenied("event is outside the configured dialogue room")
        await self.check_membership()
        if event.get("sender") == self.matrix.user_id or event.get("type") != "m.room.message":
            return None
        if event.get("sender") != self.peer_id:
            if event.get("sender") in self.allowed_members:
                return None  # An admitted observer is not a peer message or an authorization failure.
            raise DialogueDenied("message sender is outside the allowed dialogue membership")
        content = event.get("content")
        if not isinstance(content, dict) or not isinstance(content.get("body"), str):
            raise ValueError("dialogue message needs a text body")
        relations = content.get("m.relates_to", {})
        if not isinstance(relations, dict):
            raise ValueError("message relations must be an object")
        if relations.get("rel_type") == "m.replace":
            return None
        if (not isinstance(event.get("event_id"), str) or not event["event_id"].startswith("$")
                or type(event.get("origin_server_ts")) is not int):
            raise ValueError("dialogue message needs its Matrix event ID and timestamp")
        funded = {}
        if "zaum.request_funding" in content:
            if event["sender"] != self.inside_id:
                raise DialogueDenied("only the inside authorizes a funded request")
            funded["funding"] = request_funding.arrived(content["zaum.request_funding"], content["body"])
        return {**funded, "kind": "dialogue", "room_id": room_id, "event_id": event["event_id"],
                "source_key": f"matrix:{event['event_id']}", "sender": event["sender"],
                "ts": event["origin_server_ts"], "body": content["body"],
                "relations": copy.deepcopy(relations),
                "thread": relations.get("event_id") if relations.get("rel_type") == "m.thread" else None}

    async def send(self, body: str, *, transaction_id: str, reply_to: str | None = None, sources: list[dict] | None = None, funding: dict | None = None) -> str:
        """Send only to the peer room; reuse the work's transaction ID on retry."""
        if not isinstance(body, str) or not isinstance(transaction_id, str) or not transaction_id:
            raise ValueError("send requires text and a stable, nonempty transaction ID")
        if reply_to is not None and (not isinstance(reply_to, str) or not reply_to.startswith("$")):
            raise ValueError("reply_to must be a Matrix event ID")
        await self.check_membership()
        extra = {}
        if sources is not None:
            if self.matrix.user_id != self.inside_id:
                raise DialogueDenied("only the inside records request sources")
            extra["extra"] = {"zaum.dialogue_sources": copy.deepcopy(sources)}
        if funding is not None:
            if self.matrix.user_id != self.inside_id:
                raise DialogueDenied("only the inside authorizes a funded request")
            extra.setdefault("extra", {})["zaum.request_funding"] = request_funding.envelope(funding, body)
        return await self.matrix.send(self.room_id, body, transaction_id, reply_to=reply_to, **extra)
