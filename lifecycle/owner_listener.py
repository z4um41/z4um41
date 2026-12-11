"""Reads the owner's control room and carries out owner commands (#97).

Events come only from this account's authenticated Matrix sync of the bound control room. Each message is checked
by owner_commands.from_matrix (bound room, bound owner, real event id, not an edit); anything else is not a
command. Effects are replay-safe by their own contracts, not by this cursor: allowance controls are receipted by
the command's event id, a dialogue clear names the exact record, and inspection changes nothing. Each command gets
one reply in the control room, sent with a transaction id derived from the command's event, so a resend after a
lost acknowledgement shows once. The cursor is saved only after every event in the batch was handled.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from inside.matrix import room_events
from lifecycle import owner_commands


class OwnerListener:
    def __init__(self, matrix, binding, installation: dict, state_path, connect, initial_since: str = None,
                 provider=None, observer=None, connect_memory=None):
        """`connect` is an async callable returning a model database connection as zaum_models (for allowance
        verbs). Birth supplies the first sync cursor; the listener never starts 'from now' on its own."""
        self.matrix, self.binding, self.installation, self.connect = matrix, binding, installation, connect
        self.provider = provider  # provisioning provider for apply-plan; None refuses it
        self.observer = observer  # Matrix observer for record-admission; None refuses it
        self.connect_memory = connect_memory  # read-only zaum_memory_owner connection; absent uses bound DSN
        self.path = Path(state_path)
        identity = {"matrix_id": matrix.user_id, "control_room_id": binding.control_room_id}
        if self.path.exists():
            self.state = json.loads(self.path.read_text())
            if self.state.get("identity") != identity:
                raise ValueError("listener state belongs to another account or control room")
        else:
            if not isinstance(initial_since, str) or not initial_since:
                raise ValueError("setup must supply the initial Matrix sync cursor")
            self.state = {"identity": identity, "since": initial_since}
            self._save()

    def _save(self):
        fd, temporary = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump(self.state, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    async def _reply(self, event_id: str, text: str):
        await self.matrix.send(self.binding.control_room_id, text, f"owner-reply-{event_id}", reply_to=event_id)

    async def handle(self, event: dict) -> str:
        """One control-room event: 'ignored' (not an owner message), 'refused' (an owner message that isn't a
        valid command, answered with why) or 'done'/'failed' (a command, answered with its result or error)."""
        if event.get("type") != "m.room.message" or event.get("sender") != self.binding.owner_matrix_id:
            return "ignored"
        try:
            command = owner_commands.from_matrix(self.binding.control_room_id, event, self.binding)
        except owner_commands.NotACommand as error:
            if (event.get("content") or {}).get("m.relates_to", {}).get("rel_type") == "m.replace":
                return "ignored"
            await self._reply(event["event_id"], f"Not a command: {error}")
            return "refused"
        conn = None
        memory_conn = None
        try:
            if command.verb in owner_commands.MODEL_DB_VERBS:
                conn = await self.connect()
            if command.verb in owner_commands.MEMORY_DB_VERBS:
                if self.connect_memory is None:
                    import asyncpg
                    memory_conn = await asyncpg.connect(self.binding.memory_store_dsn())
                else:
                    memory_conn = await self.connect_memory()
            result = await owner_commands.execute(
                command, binding=self.binding, installation=self.installation, conn=conn,
                being_conn=lambda being: owner_commands.connect_being_store(self.binding, being),
                provider=self.provider, observer=self.observer, memory_conn=memory_conn)
            outcome, text = "done", json.dumps(result, ensure_ascii=False, default=str, sort_keys=True)
        except Exception as error:  # a refused or failed command is answered, never silently dropped
            outcome, text = "failed", f"{command.verb} refused: {type(error).__name__}: {error}"
        finally:
            if memory_conn is not None:
                await memory_conn.close()
            if conn is not None:
                await conn.close()
        await self._reply(event["event_id"], text)
        return outcome

    async def sync_once(self, timeout_ms: int) -> list:
        room_id = self.binding.control_room_id
        sync = await self.matrix.sync(self.state["since"], timeout_ms)
        timeline = (sync.get("rooms", {}).get("join") or {}).get(room_id, {}).get("timeline") or {}
        events = await room_events(self.matrix, room_id, timeline, self.state["since"])
        outcomes = [(e.get("event_id"), await self.handle(e)) for e in events]
        self.state["since"] = sync["next_batch"]
        self._save()  # only after every event in the batch was handled
        return outcomes
