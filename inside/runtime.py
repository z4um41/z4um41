"""The generic inside: always on, moved only by Matrix messages and its outside's replies (docs/BEINGS.md).

Each being's inside is this program with its own configuration (beings/<being>/inside.json). Matrix messages go
into the being's queue, and its outside's replies queue themselves; each turn is a unit of work taken from the
queue, saved after every step, and continued from the last saved step if it is interrupted (docs/BEINGS.md,
"The queue"). Events that arrive while a turn runs wait and are taken together in the next turn; events that
arrive while a turn waits to be retried join it.
"""
from __future__ import annotations

import work_stops
from inside import notebook
import asyncio
import httpx
import copy
import importlib
import json
import re
import logging
import model_limits
import funding
import request_funding
import context_composition
from history.access import require_saved_access
from history import results as saved_results
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from client.client import BeingClient, ModelClient, AllowanceRefused, RequestUnfit, ModelCallStopped, memory_operation_id
import runtime_config
import agent_context
from dialogue import MatrixDialogue, DialogueDenied
import dialogue_store
from inside.memory_tool import SEARCH_MEMORY
from inside.extensions import register as register_extensions, definition_sha256
from history.layers import Layers, render_summaries
from history import recall as passive_recall
from inside.matrix import Matrix, MatrixError, invites, room_events, wanted
from inside import github as github_tools
from inside import birth as birth_tools
from rehearsal import inside as rehearsal_fixtures

class SendPending(RuntimeError):
    """Delivery may have committed; retry the saved Matrix transaction."""


SELF = "self"   # Historical private-schedule sentinel, delivered to the configured Matrix self room.

log = logging.getLogger("inside")



def tools_for(cfg: dict, about) -> list:
    """The inside's tools for one being: the same for every being, with what is particular to it filled in. `about`
    is the module its outside's package gives its inside (cfg["outside_about"]): what that outside is and does."""
    said = {"{ask_outside}": "Send a message to your outside in your continuous private Matrix dialogue.",
            "{store_about}": cfg["store_about"], "{outside_code}": about.CODE, "{being}": cfg["being"]}
    tools = copy.deepcopy(TOOLS + [saved_results.TOOL, gate.TOOL])
    for tool in tools:
        for mark, text in said.items():
            tool["function"]["description"] = tool["function"]["description"].replace(mark, text)
    if cfg.get("github"):
        github_definitions = copy.deepcopy(github_tools.TOOLS)
        for definition in github_definitions:
            definition["function"]["description"] += (
                f" Updates are polled every {cfg['github']['poll_s']} seconds (inside.json github.poll_s).")
        tools.extend(github_definitions)
    if "tool_grants" in cfg and "birth_being" in cfg["tool_grants"]:
        if "zaum_api" not in cfg:
            raise ValueError("birth_being requires the Zaum API")
        tools.append(copy.deepcopy(birth_tools.DEFINITION))
    return tools


class ModelUnreachable(RuntimeError):
    pass


TOOLS = [
    {"type": "function", "function": {
        "name": "update_self", "description": "Replace the single text value you tell yourself about yourself.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "ask_outside",
        "description": "{ask_outside}",
        "parameters": {"type": "object", "properties": {"request": {"type": "string"}},
            "required": ["request"], "additionalProperties": False}}},
    {"type": "function", "function": {
        "name": "read_store",
        "description": "Read your own store with one read-only SQL query (PostgreSQL): your sessions and internal "
                       "dialogue (schema being){store_about}. Your private archive is not here; use "
                       "ask_outside for archive work. information_schema describes the tables.",
        "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}}},
    {"type": "function", "function": {
        "name": "schedule",
        "description": "Schedule the exact text of a message to your future self in your private Matrix self room. "
                       "at is an ISO time with offset; every_minutes optionally repeats it. The reminder itself "
                       "is not sent to the owner or other agents. Its Matrix event wakes you.",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string"}, "at": {"type": "string"},
            "every_minutes": {"type": "integer", "minimum": 1}, "why": {"type": "string"}},
            "required": ["text", "at"]}}},
    {"type": "function", "function": {
        "name": "cancel_schedule",
        "description": "Cancel a scheduled message by its id; it stays in your store, cancelled.",
        "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}}},
    {"type": "function", "function": {
        "name": "recall",
        "description": "Look through your own memory for some words: your internal dialogue in every session, the "
                       "summaries that stand in for your older history, the notes you closed your turns with, and "
                       "the messages you scheduled. Newest first, each with where it is from, when, and the passage "
                       "around the words (your setting archive_passage_chars either side); read_store reads any of "
                       "them whole. At most recall_items come back at a time (a setting); `before`, a time, reads "
                       "further back. It asks nothing of your outside and wakes no one. Your Matrix rooms are read "
                       "with read_matrix; ask your outside about what its private archive holds.",
        "parameters": {"type": "object", "properties": {
            "words": {"type": "string"}, "before": {"type": "string", "description": "An ISO time; only what is "
                                                                                    "older than it."}},
            "required": ["words"]}}},
    SEARCH_MEMORY,
    {"type": "function", "function": {
        "name": "send_matrix",
        "description": "Send composed text to an explicitly chosen joined Matrix room, including after a private "
                       "schedule or outside event. By room id, optionally as a "
                       "reply to a message (`reply_to`, its id) or in a thread (`thread`, its first message's id). "
                       "A reply to a message in a thread goes into that thread.",
        "parameters": {"type": "object", "properties": {
            "room_id": {"type": "string"}, "text": {"type": "string"}, "reply_to": {"type": "string"},
            "thread": {"type": "string"}}, "required": ["room_id", "text"]}}},
]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat()




def _line(m: dict, new_ids: set) -> str:
    mark = "NEW " if m["event_id"] in new_ids else ""
    reply = f" (replying to {m['reply_to']})" if m.get("reply_to") else ""
    return f"{mark}[{_when(m['ts'])}] {m['event_id']} {m['sender']}{reply}: {m['body']}"


def _shown(text: str, limit: int, rest: str) -> str:
    """`text` as it is shown by default: whole up to `limit` characters (the setting shown_chars); past that, its
    first `limit` characters and `rest`, which says how to read the remainder. Nothing is cut from what is stored."""
    if len(text) <= limit:
        return text
    return (f"{text[:limit]}\n[Shown: the first {limit} of {len(text)} characters (your setting shown_chars). "
            f"{rest}]")


def _turn_text(t: dict, limit: int) -> str:
    tools = (t.get("refs") or {}).get("tools_run")
    ran = "" if t["speaker"] != "outside" or tools is None else (f" (ran {', '.join(tools)})" if tools else " (ran no tools)")
    body = _shown(t["body"], limit, f"The rest is in your store: read_store with SELECT substr(body, {limit + 1}, "
                                    f"{limit}) FROM being.dialogue WHERE id = {t['id']}, and so on.")
    at = t.get("created_at")
    when = f" {datetime.fromisoformat(at).astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC" if at else ""
    return f"[{t['seq']}]{when} {t['speaker']}{ran}: {body}"


def too_large(error: str) -> bool:
    """True when every route the model API tried refused the request as too large (HTTP 413): the request, not the
    model's reachability, is what failed."""
    statuses = re.findall(r'"status":\s*(\d+)', error)
    return bool(statuses) and all(s == "413" for s in statuses)


def _when(ms: Optional[int]) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if ms else "?"


def pending_inputs(work: dict, call: dict) -> list[dict]:
    """Bind a resumed action to the input of its recorded model decision."""
    decisions = [step['model'] for step in work['steps'] if 'model' in step
                 and any(c.get('id') == call['id'] for c in (step['model'].get('tool_calls') or []))]
    if len(decisions) > 1:
        raise ValueError('pending tool has ambiguous model decisions')
    if decisions:
        decision = decisions[0]
        if call not in decision['tool_calls']:
            raise ValueError('pending tool differs from its recorded model decision')
        return recorded_inputs(work, decision, 'pending tool')
    # Historical work without recorded context is unambiguous only when its
    # queue has a single event. New events never replace assigned queue rows.
    if len(work['events']) == 1:
        return copy.deepcopy(work['events'])
    raise ValueError('legacy pending tool has ambiguous input; owner inspection required')


def recorded_inputs(work: dict, decision: dict, what: str) -> list[dict]:
    """A recorded model decision's incoming events, each found exactly once in this work."""
    incoming = decision.get('context', {}).get('situation', {}).get('incoming')
    if not isinstance(incoming, list) or not incoming:
        raise ValueError(f'{what} lacks its recorded incoming events')
    if any(sum(_same_event(current, event) for current in work['events']) != 1 for event in incoming):
        raise ValueError(f'{what} input is absent or ambiguous in this work')
    return copy.deepcopy(incoming)


def _same_event(current: dict, recorded: dict) -> bool:
    # Older dialogue decisions kept relations without this derived convenience
    # field. Accept only the exact enrichment; all original fields still match.
    if current.get('kind') == 'dialogue' and isinstance(current.get('relations'), dict):
        relations = current['relations']
        derived = {'thread': relations.get('event_id') if relations.get('rel_type') == 'm.thread' else None}
        current = {k: v for k, v in current.items()
                   if not (k in derived and k not in recorded and v == derived[k])}
    if current == recorded:
        return True
    # The queue API added a payload envelope. Older saved decisions did
    # not contain it; every pre-existing field must still match exactly.
    # In particular, never reinterpret a changed server ID/kind/source.
    return ('payload' not in recorded and isinstance(current.get('payload'), dict)
            and {k: v for k, v in current.items() if k != 'payload'} == recorded)


def unanswered_inputs(work: dict) -> list[dict]:
    """The work's events that no model decision has seen: those absent from the incoming events recorded with its
    last model decision. Historical work saved before decisions recorded their input counts the events taken on this
    claim attempt instead."""
    steps = work['steps']
    last = max((i for i, step in enumerate(steps) if 'model' in step), default=None)
    if last is None:
        return [e for e in work['events'] if e.get('taken_on_attempt') == work['attempt']]
    seen = recorded_inputs(work, steps[last]['model'], 'last decision')
    return [e for e in work['events'] if not any(_same_event(e, r) for r in seen)]


from inside.context import ContextSources, context_conversations
from inside import gate


class Inside(ContextSources):
    def __init__(self, cfg: dict, matrix: Matrix, being: BeingClient, model: ModelClient, state_path: Path,
                 memory=None, github=None, extensions=(), rehearsal=None, *, state_store=None, runtime_settings=None) -> None:
        notebook.configuration(cfg)
        context_conversations(cfg)
        # A rehearsal (scripted-mock-tools): every tool call goes to rehearsal.FixtureTools, and Matrix and memory
        # are the rehearsal's fixtures, so nothing reaches the world.
        if rehearsal is not None and not (isinstance(matrix, rehearsal_fixtures.FixtureMatrix)
                                          and isinstance(memory, rehearsal_fixtures.FixtureMemory)
                                          and isinstance(rehearsal, rehearsal_fixtures.FixtureTools)):
            raise ValueError("a rehearsing inside needs FixtureTools, FixtureMatrix and FixtureMemory")
        self.rehearsal = rehearsal
        self.output_limits = model_limits.outputs(cfg)
        self.github = github
        passive_recall.validate(cfg.get("passive_memory"))
        if cfg.get("passive_memory") is not None and memory is None:
            raise ValueError("passive_memory requires a memory client")
        self.memory = memory  # ЗАУМ's shared memory (client.MemoryClient)
        self.about = importlib.import_module(cfg["outside_about"])
        self.tools, self.extension_handlers = register_extensions(tools_for(cfg, self.about), extensions)
        self.cfg, self.matrix, self.being, self.model = cfg, matrix, being, model
        self.state_store = state_store
        stop_path = Path(cfg["self_file"]).with_suffix(".dialogue-stop.json") if state_store is None else None
        settings = dict(cfg["dialogue"])
        transport = settings.pop("transport", "matrix")
        if transport == "store":
            # internal-dialogue: the dialogue with the outside lives in the being's store; Matrix keeps the
            # conversations with people and beings, the self room and alerts.
            room = dialogue_store.StoreRoom(being, cfg["being"], inside_id=settings["inside_id"],
                                            outside_id=settings["outside_id"], side="inside")
            if settings["room_id"] != room.room_id:
                raise ValueError(f"a store dialogue's room_id is {room.room_id}")
            self.matrix = dialogue_store.RoutedMatrix(matrix, room)
            self.dialogue = dialogue_store.BeingDialogue(room, stop_path=stop_path)
            self.being = dialogue_store.DialogueQueue(being, self.dialogue)
        elif transport == "matrix":
            self.dialogue = MatrixDialogue(matrix, **settings, stop_path=stop_path, stop_store=state_store)
        else:
            raise ValueError("dialogue.transport is matrix or store")
        self.self_description = (agent_context.SelfDescription(Path(cfg["self_file"]), cfg["being"], "inside")
                                 if state_store is None else state_store)
        self.self_description.read()  # Birth/migration must explicitly initialize this side.
        self.state_path = state_path
        self.state = state_store.state if state_store is not None else (json.loads(state_path.read_text()) if state_path.exists() else {})
        if "since" not in self.state:
            initial = cfg.get("initial_matrix_cursor")
            if not isinstance(initial, str) or not initial:
                raise ValueError("birth must supply initial_matrix_cursor for an inside without a saved cursor")
            self.state["since"] = initial
            if state_store is None:
                self._save()
            else:
                state_store.flush()
        elif not isinstance(self.state["since"], str) or not self.state["since"]:
            raise ValueError("saved inside Matrix cursor is invalid")
        self.owner = f"{cfg['being']}-inside@{socket.gethostname()}"
        self.settings = runtime_config.being(cfg["being"]) if runtime_settings is None else runtime_settings
        from inside.send_budget import limit
        limit(self.settings)
        self.layers = Layers(cfg["being"], "inside", being, model, max_output_tokens=self.output_limits["summary"],
                             block=self.settings["history_block"], budget=self.settings["context_budget_tokens"]["inside"])
        self.rooms: dict = {}

    def _save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state))
        tmp.replace(self.state_path)

    async def _persist(self):
        if self.state_store is None:
            self._save()
        else:
            await asyncio.to_thread(self.state_store.flush)

    # Sources of events

    async def matrix_loop(self) -> None:
        since = self.state["since"]
        while True:
            if self.dialogue.stopped() is not None:
                await asyncio.sleep(self.settings["after_failure_s"])
                continue
            try:
                sync = await self.matrix.sync(since, self.settings["matrix_sync_timeout_ms"])
            except Exception as e:
                log.error("Matrix sync failed, retrying after after_failure_s: %s", e)
                await asyncio.sleep(self.settings["after_failure_s"])
                continue
            try:
                await self.queue_matrix(sync, since)
                for room in invites(sync):
                    await asyncio.to_thread(self.being.enqueue, f"invite:{room}:{since}", "invite",
                                            {"room_id": room})
            except Exception as e:
                # Not saving `since` means the same messages are offered again; the queue takes each once.
                log.error("queueing Matrix events failed, retrying after after_failure_s: %s", e)
                await asyncio.sleep(self.settings["after_failure_s"])
                continue
            since = sync["next_batch"]
            self.state["since"] = since
            await self._persist()

    async def queue_matrix(self, sync: dict, since: str) -> None:
        """Both conversation sources enter the same durable, idempotent queue."""
        target = await notebook.room(self.cfg, self.matrix)
        pending = []
        for room_id, room in (sync.get("rooms", {}).get("join") or {}).items():
            if room_id == target:
                continue
            raw = await room_events(self.matrix, room_id, room.get("timeline") or {}, since)
            if room_id == self.dialogue.room_id:
                imported = None
                for event in raw:
                    if 'zaum.import' in event.get('content', {}):
                        if imported is None:
                            imported = await self.matrix.imported_events(room_id, self.cfg["being"])
                        if event['event_id'] not in imported:
                            raise ValueError('Historical event is absent from the import manifest')
                        continue
                    accepted = await self.dialogue.receive(room_id, event)
                    if accepted is not None:
                        pending.append(accepted)
            else:
                for msg in wanted(room_id, raw, self.matrix.user_id):
                    pending.append({**msg, "kind": "matrix", "source_key": f"matrix:{msg['event_id']}"})
        for event in pending:
            if await gate.admit(self, event):
                await asyncio.to_thread(self.being.enqueue, event["source_key"], event["kind"], event)

    # A turn

    async def _available_tools(self, events: list[dict]) -> list:
        """Resolve grants on each round and again immediately before dispatch."""
        grants = await asyncio.to_thread(self.being.tool_grants)
        if not isinstance(grants, list):
            raise ValueError('tool-grants must return a list of active grants')
        allowed, ids = set(), set()
        for grant in grants:
            if (not isinstance(grant, dict) or type(grant.get('grant_id')) is not int
                    or grant['grant_id'] <= 0 or grant['grant_id'] in ids
                    or not isinstance(grant.get('tool'), str)
                    or not isinstance(grant.get('definition_sha256'), str)
                    or not re.fullmatch('[0-9a-f]{64}', grant['definition_sha256'])):
                raise ValueError('tool-grants returned an invalid or duplicate grant')
            ids.add(grant['grant_id'])
            allowed.add((grant['tool'], grant['definition_sha256']))
        return [t for t in self.tools if (t['function']['name'], definition_sha256(t)) in allowed]

    async def _assemble(self, events: list[dict], saved: list[dict], work_id: int) -> dict:
        if 'zaum_api' in self.cfg:
            result = await asyncio.to_thread(self.memory.context, work_id, [e['source_key'] for e in events],
                                            self.state.get('previous_engagement'), self.state.get('session_id'))
            facts = result['situation']
            if facts['incoming'] != events:
                raise ValueError('API context inputs differ from this claimed work')
            self.rooms = facts['rooms']
        else:
            facts = await self._context()
            facts.update(await self._input(events, work_id))
        facts["work_id"] = work_id
        facts["model_output_limits"] = {"source": "inside configuration max_output_tokens",
                                         "values": dict(self.output_limits)}
        calls = {}
        results = []
        decisions = []
        for message in saved:
            if message["role"] == "assistant":
                decisions.append(copy.deepcopy(message))
                for call in message.get("tool_calls", []):
                    if call["id"] in calls:
                        raise ValueError("duplicate tool invocation ID in saved work")
                    calls[call["id"]] = call
            elif message["role"] == "tool":
                call = calls[message["tool_call_id"]]
                results.append({"invocation_id": call["id"], "tool": call["function"]["name"],
                                "arguments": call["function"]["arguments"],
                                "status": message.get("status", "unknown"), "output": message["content"],
                                "source": saved_results.source(work_id, call, message)})
        facts["current_run_decisions"] = decisions
        return agent_context.assemble(self_text=self.self_description.read(), situation=facts,
                                      tools=await self._available_tools(events), results=results)

    async def _tool(self, name: str, args: dict, cause: list[dict], txn: str = "", memory_operation: str = "") -> str:
        await self.dialogue.check_membership()
        if name not in {t["function"]["name"] for t in await self._available_tools(cause)}:
            raise PermissionError(f"tool {name} is not available for this engagement")
        if self.rehearsal is not None:
            return await self.rehearsal.run(name, args, cause, self, txn)
        if name in self.extension_handlers:
            result = await self.extension_handlers[name](copy.deepcopy(args), txn)
            if not isinstance(result, str):
                raise ValueError("inside extension returns a text tool result")
            return result
        if name == "birth_being":
            if args["parent"] != self.cfg["being"] or args["conversation"]["room_id"] != self.dialogue.room_id:
                raise PermissionError("Birth must name this inside and its pair conversation")
            result = await asyncio.to_thread(self.memory.birth, args)
            if result['parent'] != self.cfg['being'] or result['being'] != args['being']:
                raise ValueError('Birth receipt differs from the requested parent and child')
            from urllib.parse import quote
            joined = await self.matrix._req('POST', '/join/'+quote(result['parent_room'], safe=''), json={})
            if joined['room_id'] != result['parent_room']:
                raise ValueError('Birth parent joined another room')
            return json.dumps(result, ensure_ascii=False)
        if name == "update_gate":
            return json.dumps(await gate.update(self.cfg, self.matrix, args, txn))
        if name == "update_self":
            await asyncio.to_thread(self.self_description.update,args["text"])
            return "Your self-description is stored for subsequent rounds."
        if name in github_tools.NAMES:
            if self.github is None:
                raise RuntimeError("GitHub participation is not configured for this member")
            return json.dumps(await asyncio.to_thread(self.github.call, name, args, txn), ensure_ascii=False)
        if name == "ask_outside":
            sources = [{k: e.get(k) for k in ("room_id", "event_id", "sender", "thread")}
                       for e in cause if e["kind"] == "matrix"]
            result = await request_funding.send_ask(self.dialogue, task=args["request"], transaction_id=txn,
                                                    sources=sources)
            return json.dumps({**result, "asked_for": sources}, ensure_ascii=False)
        if name == "read_work_result":
            return json.dumps(await saved_results.read(self.being, "inside", args, authorize=
                lambda work: require_saved_access(self.memory, self.matrix, work, self.dialogue.room_id)), ensure_ascii=False)
        if name == "read_store":
            got = await asyncio.to_thread(self.being.query_store, args["sql"])
            return json.dumps(got, ensure_ascii=False, default=str)
        if name == "schedule":
            room = await self._self_room()
            if args.get("room_id") not in (None, SELF, room):
                raise PermissionError("a self-reminder cannot target another conversation")
            every = int(args["every_minutes"]) * 60 if args.get("every_minutes") else None
            got = await asyncio.to_thread(self.being.schedule, args["text"], room, args["at"], every, args.get("why"))
            return json.dumps({"schedule_id": got["id"], "next_at": got["next_at"], "self_room": room})
        if name == "cancel_schedule":
            got = await asyncio.to_thread(self.being.cancel_schedule, int(args["id"]))
            return f"Scheduled message {got['id']} cancelled."
        if name == "search_memory":
            from history.memory_modes import mode, read
            if mode(args) == 'meaning':
                search = self.memory.tool_search if "zaum_api" in self.cfg else self.memory.search
                got = await asyncio.to_thread(search, args["query"], args.get("count"), args.get("scope"),
                                               operation=memory_operation)
            elif "zaum_api" in self.cfg:
                got = await asyncio.to_thread(self.memory.remember, args, operation=memory_operation)
            else:
                got = await read(self.matrix, self.being, self.memory, args)
            return json.dumps(got, ensure_ascii=False)
        if name == "recall":
            return await asyncio.to_thread(self._recall, args["words"], args.get("before"))
        if name == "send_matrix":
            # Pending tools run before context assembly after a restart. Check
            # current membership rather than a process-local context cache.
            if args["room_id"] not in await self.matrix.joined_rooms():
                raise PermissionError(f"{args['room_id']} is not one of your rooms")
            try:
                event = await self.matrix.send(args["room_id"], args["text"], txn, args.get("reply_to") or None,
                                               args.get("thread") or None)
            except (httpx.TransportError, ConnectionError, TimeoutError) as error:
                raise SendPending(f"Matrix delivery pending: {error}") from error
            except MatrixError as error:
                if error.status >= 500:
                    raise SendPending(f"Matrix delivery pending: {error}") from error
                raise
            return f"Sent in {args['room_id']} as {event}."
        return f"There is no tool named {name}."

    async def turn(self, work: dict) -> tuple[str, dict]:
        """One attempt at a unit of work, recorded in full whatever its outcome. Returns how it ended: ended,
        retry (the model could not be reached) or failed."""
        if 'zaum_api' in self.cfg:
            self.memory.bind_work(work['id'])
        record = {"work_id": work["id"], "started_at": _iso(), "session_id": self.state.get("session_id"),
                  "steps": [], "trigger": {"attempt": work["attempt"], "events": work["events"]},
                  "note": None, "outcome": "failed", "error": None, "cost_usd": 0.0}
        budget_refused = False
        context_unfit = False
        model_stopped = False
        retired_tool = False
        try:
            await self._turn(work, record)
            record["outcome"] = "ended"
        except RetiredToolPending as error:
            record["error"] = str(error)
            retired_tool = True
            log.error("work %s: %s", work["id"], error)
        except ModelCallStopped as error:
            if next((step for step in reversed(work['steps']) if 'model_api_stopped' in step), None) is None:
                await self._save_step(work, record, [], [{'model_api_stopped': {'reason': str(error)}}])
            record['error'] = str(error)
            model_stopped = True
        except RequestUnfit as error:
            await context_composition.stop(work, record, error, self._save_step)
            context_unfit = True
        except AllowanceRefused as error:
            installation = json.loads(Path(self.cfg['installation_file']).read_text(encoding='utf-8'))
            owner = installation['center']['matrix_id']
            notices = funding.owner_notices(work, owner, self.cfg['being'])
            await funding.stop(work, record, error, self._save_step, notices=notices)
            try:
                for index, notice in enumerate(notices):
                    if notice['owner'] != owner:
                        raise PermissionError('owner changed since budget notice was prepared')
                    members = await self.matrix.joined_members(notice['room_id'])
                    if not {owner, self.matrix.user_id}.issubset(members):
                        raise PermissionError('owner notice room is no longer joined by both parties')
                    await self.matrix.send(notice['room_id'], notice['body'],
                        f"{self.cfg['being']}-w{work['id']}-budget-notice{work_stops.report_suffix(work, record)}-{index}",
                        notice['reply_to'], notice['thread'])
                budget_refused = True
            except Exception as delivery_error:
                record['error'] += f"; budget notice delivery pending: {type(delivery_error).__name__}: {delivery_error}"

        except ModelUnreachable as e:
            record["outcome"], record["error"] = "model_unreachable", str(e)
            if too_large(str(e)):
                # Not an outage: every route refused the request for its size. The record's error says that, with
                # the sizes (its outcome stays model_unreachable, the only such value the store's check allows), and
                # whoever wrote in Matrix is told once; the work goes back to be continued, so nothing is lost.
                sizes = sorted(((len(json.dumps(m)), m.get("role")) for m in getattr(self, "last_request", [])),
                               reverse=True)
                record["error"] = (f"every model route refused this turn's request as too large (HTTP 413): it is "
                                   f"{sum(n for n, _ in sizes)} bytes in {len(sizes)} messages, the largest "
                                   f"{sizes[:3]}. {e}")
                log.error("work %s: %s", work["id"], record["error"][:600])
                matrix = [ev for ev in work["events"] if ev["kind"] == "matrix"]
                if matrix:
                    to = matrix[-1]
                    try:
                        await self.matrix.send(
                            to["room_id"], f"A notice from {self.cfg['being']}'s code, not a composed reply: this "
                            f"turn's request to its model is {sum(n for n, _ in sizes)} bytes, and every model "
                            "route refuses it as too large (HTTP 413). The turn is kept and retried; it will keep "
                            "failing until the request is smaller.", f"{self.cfg['being']}-w{work['id']}-too-large",
                            to["event_id"], to.get("thread") or None)
                    except Exception as said:
                        log.error("the too-large notice was not sent: %s", said)
        except Exception as e:
            log.exception("turn failed")
            record["error"] = f"{type(e).__name__}: {e}"
        record["ended_at"] = _iso()
        turn_recorded = False
        try:
            saved = await asyncio.to_thread(self.being.record_turn, record)
            turn_recorded = True
            log.info("work %s attempt %s %s, recorded as loop turn %s", work["id"], work["attempt"],
                     record["outcome"], saved["id"])
        except Exception as e:
            log.error("recording the turn failed: %s: %s; the turn was: %s", type(e).__name__, e,
                      json.dumps(record, default=str))
        if turn_recorded:
            self.state["previous_engagement"] = record["started_at"]
            await self._persist()
        # A failure goes back to be retried too, with its error recorded, so a fault fixed later loses nothing.
        return ("failed" if budget_refused or context_unfit or model_stopped or retired_tool else "ended" if record["outcome"] == "ended" else "retry"), record

    def _recall(self, words: str, before: Optional[str]) -> str:
        """The being's own memory, searched for `words`: everything its read-only view of its store holds as text."""
        has = lambda column: f"strpos(lower({column}), lower($1)) > 0"
        older = " WHERE at < $2::timestamptz" if before else ""
        params = [words, before] if before else [words]
        limit, around = self.settings["recall_items"], self.settings["archive_passage_chars"]
        sql = f"""SELECT * FROM (
            SELECT 'being.dialogue' AS source, id, created_at AS at,
                   'session ' || session_id || ', turn ' || seq || ', ' || speaker AS what, body AS text
              FROM being.dialogue WHERE {has('body')}
            UNION ALL SELECT 'being.summaries', id, created_at, 'a summary of ' || scope || ', level ' || level, text
              FROM being.summaries WHERE {has('text')}
            UNION ALL SELECT 'being.loop_turns', id, ended_at, 'the note you closed a turn with'
                   || coalesce(', session ' || session_id, ''), note
              FROM being.loop_turns WHERE side = 'inside' AND {has('note')}
            UNION ALL SELECT 'being.schedule', id, created_at, 'a message you scheduled',
                   text || coalesce(' (why: ' || why || ')', '')
              FROM being.schedule WHERE {has("text || coalesce(' ' || why, '')")}
            ) m{older} ORDER BY at DESC LIMIT {limit + 1}"""
        rows = self.being.query_store(sql, params=params)["rows"]
        more, rows = len(rows) > limit, rows[:limit]
        lines = []
        for r in rows:
            text = r["text"] or ""
            at = text.lower().find(words.lower())
            start, end = max(0, at - around), min(len(text), at + len(words) + around)
            lines.append(f"- {r['at']}, {r['what']} ({r['source']} id {r['id']}, {len(text)} characters): "
                         f"{'…' if start else ''}{text[start:end]}{'…' if end < len(text) else ''}")
        if not lines:
            return f"Nothing in your memory holds {words!r}."
        tail = (f"\n\nMore, older: recall with before={rows[-1]['at']} (your setting recall_items is {limit})."
                if more else "\n\nThat is all.")
        return (f"{len(rows)} place(s) in your memory hold {words!r}, newest first. read_store reads any whole, "
                "such as SELECT body FROM being.dialogue WHERE id = N.\n" + "\n".join(lines) + tail)

    async def _save_step(self, work: dict, record: dict, messages: list, steps: list) -> None:
        await asyncio.to_thread(self.being.append_work, work["id"], self.owner, messages, steps,
                                self.state.get("session_id"))
        record["steps"].extend(steps)
        record["session_id"] = record["session_id"] or self.state.get("session_id")

    async def _run_tool(self, work: dict, record: dict, call: dict, events: list[dict], step: int) -> dict:
        name = call["function"]["name"]
        arguments = call["function"].get("arguments") or "{}"
        status = "ok"
        try:
            if name == "send_matrix":
                from inside.send_budget import reserve
                await reserve(self, work, record, step)
            result = await self._tool(name, json.loads(arguments), events,
                                      txn=f"{self.cfg['being']}-w{work['id']}-s{step}",
                                      memory_operation=memory_operation_id("inside-tool", work["id"], call["id"]))
        except (DialogueDenied, AllowanceRefused, request_funding.AskPending, SendPending):
            raise  # Preserve pending work for delivery retry or explicit owner recovery.
        except Exception as e:
            status = "error"
            result = f"{name} failed: {type(e).__name__}: {e}"
        log.info("tool %s", name)
        message = {"role": "tool", "tool_call_id": call["id"], "content": result, "status": status}
        await self._save_step(work, record, [message],
                              [{"tool": {"name": name, "arguments": arguments, "result": result, "position": step, "status": status}}])
        return message

    async def _turn(self, work: dict, record: dict) -> None:
        stopped = next((step for step in reversed(work['steps']) if 'model_api_stopped' in step), None)
        if stopped is not None:
            raise ModelCallStopped(stopped['model_api_stopped']['reason'])
        funding.check_work(work)
        context_composition.check_work(work)
        await self.dialogue.check_membership()
        events = work["events"]
        if self.rehearsal is not None:
            self.rehearsal.record.write("input", work_id=work["id"], attempt=work["attempt"], events=events)
        saved = list(work["messages"])
        unfinished = saved_results.pending_invocations(saved)
        for call in unfinished:
            name = call["function"]["name"]
            if name in {"do_nothing", "read_repo", "read_matrix", "search_matrix", "read_summary"}:
                raise RetiredToolPending(f"Saved pending {name} call: retired invocation cannot resume; decision preserved")
        await require_saved_access(self.memory, self.matrix, work, self.dialogue.room_id)
        # Only executed model/tool positions name transactions. Audit/stop
        # records remain in history but cannot renumber a pending action.
        steps = sum('model' in entry or 'tool' in entry for entry in work["steps"])
        spoke = [e for e in events if e["kind"] == "outside"]
        if spoke and not self.state.get("session_id"):
            # Retain a historical source reference only; closed status never gates work.
            self.state["session_id"] = spoke[-1]["session_id"]
            await self._persist()
        # Validate the entire pending batch before any effect, then use each
        # decision's original input rather than newly joined messages.
        await notebook.pending(self, work, record)
        pending = [(call, pending_inputs(work, call)) for call in unfinished]
        for call, original_events in pending:
            saved.append(await self._run_tool(work, record, call, original_events, steps))
            steps += 1
        if (saved and saved[-1]["role"] == "assistant" and not saved[-1].get("tool_calls")
                and not unanswered_inputs(work)):
            record["note"] = saved[-1].get("content")
            return
        while True:
            await require_saved_access(self.memory, self.matrix,
                {"messages": saved, "steps": work.get("steps", []) + record["steps"]}, self.dialogue.room_id)
            context = await self._assemble(events, saved, work["id"])
            model = self._work_model(work["id"])
            prepared = await context_composition.prepare(model, context, self.output_limits["chat"],
                                                         history=self._work_layers(work["id"]))
            context = prepared["context"]
            await notebook.summaries(self, context)
            messages = agent_context.messages(context)
            turn_tools = context["tools"]
            self.last_request = messages
            try:
                r = await asyncio.to_thread(model.chat, messages, turn_tools, max_tokens=self.output_limits["chat"])
            except (AllowanceRefused, RequestUnfit, ModelCallStopped):
                raise
            except Exception as e:
                log.error("the model could not be reached for this turn: %s", e)
                raise ModelUnreachable(str(e)) from e
            cost = r.get("cost_usd")
            record["cost_usd"] = None if cost is None or record["cost_usd"] is None else record["cost_usd"] + cost
            message = r["message"] or {}
            provider_calls = message.get("tool_calls") or []
            calls = saved_results.bind_invocations(provider_calls, saved)
            assistant = {"role": "assistant", "content": message.get("content") or ""}
            if calls:
                assistant["tool_calls"] = calls
            # The exact context of this call: the saved messages before it, plus this system text and tool list.
            await self._save_step(work, record, [assistant], [{"model": {
                k: r.get(k) for k in ("call_id", "route", "fallback_used", "finish_reason", "usage", "cost_usd")}
                | {"content": message.get("content"), "tool_calls": calls, "provider_tool_calls": provider_calls, "context": context,
                   "tools": [d["function"]["name"] for d in turn_tools],
                   "context_fit": prepared["accounting"], "context_reductions": prepared["reductions"]}}])
            steps += 1
            saved.append(assistant)
            await notebook.pending(self, work, record)
            if not calls:
                record["note"] = message.get("content")
                log.info("turn ended")
                return
            for call in calls:
                saved.append(await self._run_tool(work, record, call, events, steps))
                steps += 1


    async def _self_room(self) -> str:
        configured = self.cfg["self_room"]
        room = configured["room_id"]
        from inside.self_room import allowed as self_members
        allowed, _ = self_members(self.cfg)
        if (not isinstance(room, str) or not room.startswith("!") or room == self.dialogue.room_id
                or not isinstance(allowed, list) or any(not isinstance(m, str) for m in allowed)
                or len(set(allowed)) != len(allowed) or self.matrix.user_id not in allowed):
            raise ValueError("self_room requires a distinct room and explicit membership including this inside")
        rooms = await self.matrix.joined_rooms()
        if room not in rooms or self.matrix.user_id not in rooms[room]["members"]:
            raise PermissionError("the configured self room is not joined")
        if not set(rooms[room]["members"]).issubset(allowed):
            raise PermissionError("the self room contains an unauthorized member")
        return room

    async def deliver_schedules(self) -> None:
        """Publish stored reminders; sync, not this method, enqueues their wake."""
        self.dialogue.ensure_available()
        room = await self._self_room()
        for item in await asyncio.to_thread(self.being.due_schedule):
            if item["room_id"] not in (SELF, room):
                raise PermissionError(f"schedule {item['id']} targets another conversation; explicit migration required")
            n = item["sent_count"] + 1
            event = await self.matrix.send(room, item["text"],
                                           f"{self.cfg['being']}-sched-{item['id']}-{n}",
                                           extra={"zaum.scheduled": item["id"]})
            await asyncio.to_thread(self.being.schedule_sent, item["id"], event)
            log.info("delivered self-message %s (%s)", item["id"], event)

    async def schedule_loop(self) -> None:
        while True:
            if self.dialogue.stopped() is not None:
                await asyncio.sleep(self.settings["after_failure_s"])
                continue
            try:
                await self.deliver_schedules()
            except Exception as e:
                log.error("delivering scheduled self-messages failed: %s", e)
            await asyncio.sleep(self.settings["schedule_check_s"])

    async def worker(self) -> None:
        """Takes the next unit of work from the queue. If the model cannot be reached, or the turn fails, the work
        is put back to be continued after 30 s, 2, 5, then every 10 minutes; events that arrive meanwhile join it."""
        while True:
            if self.dialogue.stopped() is not None:
                await asyncio.sleep(self.settings["after_failure_s"])
                continue
            try:
                work = await asyncio.to_thread(self.being.claim, self.owner, self.settings["claim_wait_s"])
            except Exception as e:
                log.error("taking work from the queue failed, retrying after after_failure_s: %s", e)
                await asyncio.sleep(self.settings["after_failure_s"])
                continue
            if work is None:
                continue
            log.info("work %s attempt %s: %s", work["id"], work["attempt"],
                     ", ".join(e["kind"] for e in work["events"]))
            outcome, record = await self.turn(work)
            delays = self.settings["retry_delays_s"]
            delay = delays[min(work["attempt"], len(delays)) - 1]
            while True:
                try:
                    await asyncio.to_thread(self.being.finish_work, work["id"], self.owner, outcome,
                                            record["note"], record["error"], delay)
                    break
                except Exception as e:
                    log.error("finishing work %s failed, retrying after after_failure_s: %s", work["id"], e)
                    await asyncio.sleep(self.settings["after_failure_s"])
            if outcome == "retry":
                log.error("work %s goes back to the queue; it continues in %d s", work["id"], delay)

    async def run(self) -> None:
        await notebook.start(self.cfg, self.matrix)
        from inside.self_room import start as start_self_room
        await start_self_room(self.cfg, self.matrix)
        if not callable(getattr(self.model, 'wake', None)):
            raise ValueError('The inside gate requires the Zaum API model adapter')
        await gate.read(self.cfg, self.matrix, initialize=True)
        # Events the earlier runtime kept in its state file move into the queue, once each.
        for e in self.state.get("pending") or []:
            key = f"matrix:{e['event_id']}" if e["kind"] == "matrix" else f"dialogue:{e.get('id')}"
            await asyncio.to_thread(self.being.enqueue, key, e["kind"], e)
        if "pending" in self.state or "outside_cursor" in self.state:
            self.state.pop("pending", None)
            self.state.pop("outside_cursor", None)
            await self._persist()
        log.info("%s inside listening as %s", self.cfg["being"], self.matrix.user_id)
        if self.rehearsal is not None:  # no Matrix sync and no schedule delivery: the runner queues the inputs
            await self.worker()
            return
        loops = [self.matrix_loop(), self.worker(), self.schedule_loop()]
        if self.github is not None:
            loops.append(github_tools.updates_loop(self.github, self.being, self.cfg["github"]["poll_s"]))
        await asyncio.gather(*loops)


class RetiredToolPending(RuntimeError):
    """Saved work needs an explicit owner recovery after tool retirement."""
