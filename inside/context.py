"""Shared context assembly; the Zaum API owns this path for migrated insides."""
import asyncio
import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

import request_funding
from client.client import memory_operation_id
from history.access import require_access
from history.graph import (
    DEFAULT_DECAY,
    DEFAULT_EDGES_PER_CHUNK,
    DEFAULT_HOPS,
    PassiveMemoryGraph,
)
from history.layers import Layers
from inside import notebook, conversations, gate
from history import recall as passive_recall


DEFAULT_SURPRISE_QUERY_THRESHOLD = 0.75


def _iso():
    return datetime.now(timezone.utc).isoformat()


def context_conversations(cfg: dict) -> list[tuple[str, Optional[str]]]:
    """Validate explicit background scopes before any conversation is read."""
    configured = cfg.get('context_conversations', [])
    if not isinstance(configured, list):
        raise ValueError('context_conversations must be a list')
    scopes = []
    for scope in configured:
        if not isinstance(scope, dict) or set(scope) - {'room_id', 'thread'}:
            raise ValueError('context_conversations accepts room_id and optional thread only')
        room, thread = scope.get('room_id'), scope.get('thread')
        if not isinstance(room, str) or not room.startswith('!') or len(room) < 2:
            raise ValueError('context_conversations requires a Matrix room_id')
        if 'thread' in scope and (not isinstance(thread, str) or not thread.startswith('$') or len(thread) < 2):
            raise ValueError('context_conversations thread must be a Matrix event ID; omit it for room history')
        pair = (room, thread)
        if pair not in scopes:
            scopes.append(pair)
    return scopes


def turn_facts(cfg: dict, rooms: dict, memory_id: str, notebook_room: str) -> dict:
    """How a turn works, as facts: what arrives, what starts and ends a turn, where words go, what is kept."""
    self_room = cfg["self_room"]["room_id"]
    joined = self_room in rooms
    members = sorted(rooms[self_room]["members"]) if joined else None
    indexed = memory_id in members if joined else None
    return {
        "context": "Each model call receives this one JSON message, rebuilt from its sources: self, situation, "
                   "tools and results. Nothing else reaches you. What you thought in an earlier turn is here only "
                   "if it was written to one of the places under kept.",
        "start": "Your gate evaluates eligible messages before a turn starts. Held messages stay in history. "
                 "Eligible messages arrive in a Matrix room you have joined, when a message you "
                 "scheduled comes due in your self room, or when your outside writes in your dialogue. What "
                 "started this turn is in incoming.",
        "steps": "Within a turn you are called repeatedly. A call that uses tools finds their results in results "
                 "on the next call. The turn ends when a call uses no tool. "
                 "Nothing requires a turn to answer anyone, and nothing waits on your outside.",
        "words": f"Text outside tool calls, including text alongside tools, is written to your notebook room {notebook_room}. "
                 "No other being belongs to it; only you and the memory indexer can read it. It is sent to no one else. "
                 f"search_memory with scope room_id={notebook_room} finds notes and summaries by meaning. "
                 "The tools that send are send_matrix and ask_outside. "
                 "incoming gives each message's room_id and event_id, and Matrix dialogue messages also carry "
                 "thread for threaded sends. Store dialogue has no threads.",
        "kept": {
            "notebook": {"room_id": notebook_room, "facts": "Your private notes and their summaries; no notebook message starts a turn. search_memory with this room_id searches them by meaning."},
            "self": "The self field is one text, written by you with update_self. It is in every context, whole. "
                    "update_self replaces all of it.",
            "self_room": {
                "room_id": self_room, "joined": joined, "members": members, "in_shared_memory": indexed,
                "facts": "A Matrix room of your own, usable when joined is true; its members can read it. Messages you schedule arrive here "
                         "and start a turn. Messages you send here with send_matrix stay as written and start "
                         "no turn. search_memory reads spans and finds exact words or meaning. It "
                         "finds them by meaning only when in_shared_memory is true."},
            "rooms": "A Matrix room keeps every message sent to it. search_memory reads spans, "
                     "finds exact words, and finds by meaning in the rooms shared memory "
                     "has joined.",
            "record": "Each turn's calls, tool results and text are kept in your store. recall finds the text "
                      "that ended a turn by exact words, and read_store reads any of it. Older history is shown "
                      "as summaries; search_memory span mode with summary_id expands one."},
    }


class ContextSources:
    async def _context(self) -> dict:
        """Current facts from their sources; no separate biography/prompt template."""
        pointers = await asyncio.to_thread(self.model.pointers)
        spend = await asyncio.to_thread(self.model.spend)
        self.rooms = await self.matrix.joined_rooms()
        for info in self.rooms.values():
            info["wake_cost"] = {
                "member_count": len(info["members"]),
                "other_subscribed_insides": None,
                "source": "Matrix joined membership; peer inside subscriptions and worker state are not reported",
                "estimated_total_usd": None,
            }
        self.notebook_room = await notebook.room(self.cfg, self.matrix)
        inst = json.loads(Path(self.cfg["installation_file"]).read_text(encoding="utf-8"))
        now = _iso()
        previous = self.state.get("previous_engagement")
        elapsed = (datetime.fromisoformat(now) - datetime.fromisoformat(previous)).total_seconds() if previous else None
        return {
            "turn": (turn_facts(self.cfg, self.rooms, inst["memory"]["matrix_id"], self.notebook_room)
                     | {"send_matrix": f"send_matrix_limit={self.settings['send_matrix_limit']} per turn, from runtime settings. "
                        "Each invocation reserves a slot before sending; failed attempts consume a slot. "
                        "Retrying a pending transaction uses its existing slot. Excess calls return an error without sending."}),
            "gate": await gate.read(self.cfg, self.matrix),
            "identity": {"being": self.cfg["being"], "side": "inside", "matrix_id": self.matrix.user_id},
            "installation": {"name": inst["name"], "center": {k: inst["center"][k] for k in ("name", "matrix_id")}},
            **({"origin": self.cfg["origin"]} if "origin" in self.cfg else {}),
            "outside": {"name": self.cfg["outside"], "facts": self.about.facts(self.cfg)},
            "rooms": self.rooms, "models": pointers, "spend": spend,
            "settings": {"source": self.cfg.get("settings_source", f"beings/{self.cfg['being']}/runtime.json"), "values": self.settings},
            "now": now, "previous_engagement": previous, "elapsed_seconds": elapsed,
            "delivery": {"wake_cost": "Room messages can wake every subscribed inside, even without a mention. "
                                      "Each resulting model turn can spend money. Room membership alone does not "
                                      "establish which workers are active or the total downstream price."},
        }

    def _work_model(self, work_id) -> request_funding.AttributedModel:
        """The model client for one work item: every attempt names it (work:<id>), funded by the open envelope."""
        return request_funding.AttributedModel(self.model, f"work:{work_id}")

    def _work_layers(self, work_id) -> Layers:
        """The history summarizer for one work item: its summary quotes and calls name that work item."""
        layers = copy.copy(self.layers)
        layers.model = self._work_model(work_id)
        return layers

    async def _input(self, events: list[dict], work_id: int, only_new: bool = False) -> dict:
        """Exact incoming records and separately identified conversation windows.

        Legacy dialogue references remain readable during migration. Matrix
        dialogue transport and active/passive retrieval are subsequent slices.
        """
        background = context_conversations(self.cfg)
        layers = self._work_layers(work_id)
        await self.dialogue.check_membership()
        authorized = set()
        async def authorize(room):
            if room not in authorized:
                await require_access(self.memory, self.matrix, room)
                authorized.add(room)
        await authorize(self.dialogue.room_id)
        windows = []
        answering = []
        unanswered = []
        scopes = [(self.dialogue.room_id, None), (self.notebook_room, None)]
        matrix = [e for e in events if e["kind"] == "matrix"]
        for event in matrix:
            scope = (event["room_id"], event.get("thread"))
            if scope not in scopes:
                scopes.append(scope)
        for pair in await gate.scopes(self.cfg, self.matrix):
            # Lost membership removes access to this scope, not the gate's other observed rooms.
            if pair[0] in self.rooms and pair not in scopes:
                scopes.append(pair)
        for pair in background:
            if pair not in scopes:
                scopes.append(pair)
        # Resolve explicit reply relations against our own homeserver-authored request.
        # Never infer request identity from order or trust metadata from the outside.
        for event in events:
            if event["kind"] != "dialogue":
                continue
            relation = event.get("relations", {})
            request_id = (relation.get("m.in_reply_to") or {}).get("event_id")
            if not request_id:
                continue
            await self.dialogue.check_membership()
            request = await self.matrix.event(self.dialogue.room_id, request_id)
            if (request.get("sender") != self.matrix.user_id
                    or request.get("event_id") != request_id or request.get("edit")):
                continue
            sources = request.get("dialogue_sources")
            if sources is None:
                continue
            if not isinstance(sources, list):
                raise ValueError("stored dialogue request sources must be a list")
            verified = []
            for source in sources:
                if not isinstance(source, dict) or not isinstance(source.get("event_id"), str):
                    raise ValueError("stored dialogue source needs a Matrix event ID")
                room = source.get("room_id")
                if room not in self.rooms:
                    raise PermissionError("dialogue request source is no longer an authorized joined room")
                await authorize(room)
                original = await self.matrix.event(room, source["event_id"])
                if original.get("event_id") != source["event_id"]:
                    raise ValueError("Matrix returned a different source event")
                verified.append({k: original.get(k) for k in ("room_id", "event_id", "sender", "thread")})
                pair = (room, original.get("thread"))
                if pair not in scopes:
                    scopes.append(pair)
            answering.append({"outside_event_id": event["event_id"], "request_id": request_id,
                              "asked_for": verified})
        # Historical causal links remain readable during migration.
        dialogue = None
        sid = self.state.get("session_id")
        if sid:
            dialogue = await asyncio.to_thread(self.being.session, int(sid))
            by_id = {t["id"]: t for t in dialogue["turns"]}
            for turn in reversed(dialogue["turns"]):
                if turn["speaker"] != "inside":
                    break
                unanswered.insert(0, turn["id"])
            for event in events:
                if event["kind"] != "outside":
                    continue
                turn_id = event["payload"]["id"] if "payload" in event else event["id"]
                for request in ((by_id.get(turn_id) or {}).get("refs") or {}).get("answers", []):
                    if request not in by_id or by_id[request]["speaker"] != "inside":
                        continue
                    answering.append({"outside_event_id": turn_id, "request_id": request,
                                      "asked_for": (by_id[request].get("refs") or {}).get("asked_for", [])})
                    for source in ((by_id.get(request) or {}).get("refs") or {}).get("asked_for", []):
                        pair = (source["room_id"], source.get("thread"))
                        if pair not in scopes:
                            scopes.append(pair)
        for room, thread in scopes:
            await authorize(room)
            if room not in self.rooms:
                raise PermissionError(f"conversation {room} is not an authorized joined room")
            if thread:
                items = await self.matrix.thread(room, thread)
                scope = f"matrix:thread:{room}:{thread}"
            else:
                items = [m for m in await self.matrix.history(room) if not m.get("thread")
                         and not (room == self.notebook_room and m.get("notebook", {}).get("kind") == "summary")]
                scope = f"matrix:room:{room}"
            summaries, raw = await asyncio.to_thread(
                layers.build, scope, [{"key": m["event_id"], **m} for m in items],
                lambda m: json.dumps(m, ensure_ascii=False))
            # This changes presentation only; stored summaries and their schedule stay intact.
            windows.append(conversations.present(
                {"scope": scope, "room_id": room, "thread": thread,
                 "summaries": summaries, "recent": raw}, items, events))
        if dialogue is not None:
            scope = f"dialogue:session:{sid}"
            summaries, raw = await asyncio.to_thread(
                layers.build, scope, [{"key": t["seq"], **t} for t in dialogue["turns"]],
                lambda t: json.dumps(t, ensure_ascii=False))
            windows.append({"scope": scope, "summaries": summaries, "recent": raw})
        windows = conversations.order(windows)
        profiles = self.cfg.get("user_profiles") or self.cfg.get("dossiers")
        if profiles:
            windows = inject_first_appearance_dossiers_into_windows(windows, profiles)
        targets = []
        shown = {m.get("event_id") for w in windows for m in w["recent"]}
        for event in matrix:
            if event.get("reply_to") and event["reply_to"] not in shown:
                await authorize(event["room_id"])
                targets.append(await self.matrix.event(event["room_id"], event["reply_to"]))
                shown.add(event["reply_to"])
        result = {"incoming": copy.deepcopy(events), "conversations": windows,
                  "associative_memory": await asyncio.to_thread(passive_recall.retrieve, self.memory, events,
                                                                notebook_passive(self.cfg, self.notebook_room),
                                                                strict="zaum_api" in self.cfg,
                                                                operation=memory_operation_id(
                                                                    "inside-passive", work_id,
                                                                    [e.get("source_key", e.get("event_id"))
                                                                     for e in events])),
                  "reply_targets": targets, "answering": answering,
                  "unanswered_tail": {"request_ids": unanswered, "worker_state": "unknown"}}
        passive_graph = getattr(self, "passive_graph", None)
        if isinstance(passive_graph, PassiveMemoryGraph):
            context_events = [m for w in windows for m in w.get("recent", []) if isinstance(m, dict)]
            context_events.extend(events)
            surprise_recall = select_surprise_passive_queries(
                passive_graph,
                self.matrix.user_id,
                context_events,
                previous_event_ids=self.state.get("seen_context_event_ids"),
            )
            self.state["seen_context_event_ids"] = surprise_recall["seen_event_ids"]
            result["passive_graph_recall"] = surprise_recall
        return result


def _prune_dossier_value(value: Any) -> Any:
    """Return a clean copy of a profile field value, or None if empty."""
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    if isinstance(value, Mapping):
        cleaned = {}
        for key, item in value.items():
            pruned = _prune_dossier_value(item)
            if pruned is not None:
                cleaned[key] = pruned
        return cleaned if cleaned else None
    if isinstance(value, (list, tuple)):
        cleaned_list = []
        for item in value:
            pruned = _prune_dossier_value(item)
            if pruned is not None:
                cleaned_list.append(pruned)
        return cleaned_list if cleaned_list else None
    return copy.deepcopy(value)


def _build_dossier(profile: Any) -> Optional[dict[str, Any]]:
    """Build a concise user dossier without fabricating missing or empty fields."""
    if not isinstance(profile, Mapping) or not profile:
        return None
    dossier = _prune_dossier_value(profile)
    return dossier if isinstance(dossier, dict) and dossier else None


def inject_first_appearance_dossiers(
    events: Sequence[Mapping[str, Any]],
    profiles: Optional[Mapping[str, Mapping[str, Any]]],
    *,
    seen_senders: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Attach each sender's concise dossier once on their first appearance in ordered events.

    Never repeats a dossier for subsequent messages from the same sender in the same wake,
    and gracefully omits the dossier when a sender has no profile entry (never fabricating fields).
    Pass a shared ``seen_senders`` set to deduplicate first appearances across multiple threads
    or conversation windows within one wake.
    """
    seen = seen_senders if seen_senders is not None else set()
    profile_map = profiles if isinstance(profiles, Mapping) else {}
    annotated: list[dict[str, Any]] = []
    for event in events:
        item = copy.deepcopy(dict(event))
        sender = item.get("sender")
        if isinstance(sender, str) and sender and sender not in seen:
            seen.add(sender)
            dossier = _build_dossier(profile_map.get(sender))
            if dossier is not None:
                item["sender_dossier"] = dossier
        annotated.append(item)
    return annotated


def inject_first_appearance_dossiers_into_windows(
    windows: Sequence[Mapping[str, Any]],
    profiles: Optional[Mapping[str, Mapping[str, Any]]],
) -> list[dict[str, Any]]:
    """Inject first-appearance sender dossiers across ordered conversation windows for one wake."""
    seen_senders: set[str] = set()
    updated: list[dict[str, Any]] = []
    for window in windows:
        window_copy = copy.deepcopy(dict(window))
        recent = window_copy.get("recent")
        if isinstance(recent, list) and "room_id" in window_copy:
            window_copy["recent"] = inject_first_appearance_dossiers(
                recent,
                profiles,
                seen_senders=seen_senders,
            )
        updated.append(window_copy)
    return updated


def _extract_event_ids(events: Optional[Iterable[Any]]) -> list[str]:
    """Extract ordered, non-empty event/chunk IDs from raw strings or event dicts."""
    if events is None:
        return []
    extracted: list[str] = []
    for item in events:
        if isinstance(item, str):
            if item:
                extracted.append(item)
        elif isinstance(item, Mapping):
            ref = item.get("chunk_id") or item.get("event_id")
            if isinstance(ref, str) and ref:
                extracted.append(ref)
        else:
            raise ValueError("each event must be an ID string or a mapping with chunk_id/event_id")
    return extracted


def _dedupe_ordered(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            ordered.append(value)
    return ordered


def select_surprise_passive_queries(
    graph: PassiveMemoryGraph,
    searcher_id: str,
    current_events: Sequence[Any],
    *,
    previous_event_ids: Optional[Sequence[Any]] = None,
    tier: str = "shared",
    owner_being: Optional[str] = None,
    hops: int = DEFAULT_HOPS,
    edges_per_chunk: int = DEFAULT_EDGES_PER_CHUNK,
    decay: float = DEFAULT_DECAY,
    edge_kinds: Optional[Iterable[str]] = None,
    surprise_threshold: Optional[float] = DEFAULT_SURPRISE_QUERY_THRESHOLD,
    record_context: bool = True,
) -> dict[str, Any]:
    """Isolate newly arrived wake events, score deterministically, and walk surprising/reminding queries.

    Uses ``PassiveMemoryGraph.diff_context_events`` to skip unchanged events from prior rounds,
    computes deterministic novelty/familiarity/surprise scores in code (zero LLM calls),
    selects only ``reminds``, ``bridge``, or high-surprise chunks as passive memory queries,
    runs bounded-walk passive recall with explicit edge paths, and returns both the recalled
    items and the updated ``seen_event_ids`` retaining prior round event IDs for the next wake.
    """
    if not isinstance(graph, PassiveMemoryGraph):
        raise TypeError("select_surprise_passive_queries requires a PassiveMemoryGraph instance")
    if surprise_threshold is not None and not 0.0 <= float(surprise_threshold) <= 2.0:
        raise ValueError("surprise_threshold must be between 0.0 and 2.0")

    current_ids = _extract_event_ids(current_events)
    prior_ids = _extract_event_ids(previous_event_ids)
    existing_recent = graph.recent_context_ids(searcher_id, tier=tier, owner_being=owner_being)

    # If the caller supplied prior round event IDs for a graph with no recorded context yet
    # (for example after restart), seed the graph so diffing and novelty scoring share prior state.
    if prior_ids and not existing_recent:
        graph.record_loaded_context(searcher_id, prior_ids, tier=tier, owner_being=owner_being)
        existing_recent = graph.recent_context_ids(searcher_id, tier=tier, owner_being=owner_being)

    resolved_prior: list[str] = []
    if prior_ids:
        prior_added, prior_unchanged = graph.diff_context_events(
            searcher_id, prior_ids, tier=tier, owner_being=owner_being
        )
        resolved_prior = _dedupe_ordered([*prior_unchanged, *prior_added])
    resolved_prior_set = set(resolved_prior)

    diff_added, diff_unchanged = graph.diff_context_events(
        searcher_id, current_ids, tier=tier, owner_being=owner_being
    )
    added: list[str] = []
    unchanged: list[str] = list(diff_unchanged)
    for cid in diff_added:
        if cid in resolved_prior_set:
            unchanged.append(cid)
        else:
            added.append(cid)
    added = _dedupe_ordered(added)
    unchanged = _dedupe_ordered(unchanged)

    scores = {}
    reminds: list[str] = []
    news: list[str] = []
    redundant: list[str] = []
    bridges = []
    added_visible: list[str] = []
    selected_queries: list[str] = []
    selection_reasons: dict[str, list[str]] = {}

    for cid in added:
        try:
            chunk_score = graph.score_chunk(
                searcher_id, cid, tier=tier, owner_being=owner_being
            )
        except KeyError:
            continue
        added_visible.append(cid)
        scores[cid] = chunk_score
        if chunk_score.classification == "reminds":
            reminds.append(cid)
        elif chunk_score.classification == "news":
            news.append(cid)
        else:
            redundant.append(cid)
        if chunk_score.bridge is not None:
            bridges.append(chunk_score.bridge)

        reasons: list[str] = []
        if chunk_score.classification == "reminds":
            reasons.append("reminds")
        if chunk_score.is_bridge:
            reasons.append("bridge")
        if (
            surprise_threshold is not None
            and chunk_score.classification != "redundant"
            and chunk_score.surprise >= float(surprise_threshold)
        ):
            reasons.append("high_surprise")
        if reasons:
            selected_queries.append(cid)
            selection_reasons[cid] = reasons

    selected_queries.sort(
        key=lambda cid: (
            not scores[cid].is_bridge,
            scores[cid].classification != "reminds",
            -scores[cid].surprise,
            -scores[cid].familiarity,
            cid,
        )
    )

    walk_result = graph.walk(
        searcher_id,
        selected_queries,
        tier=tier,
        owner_being=owner_being,
        hops=hops,
        edges_per_chunk=edges_per_chunk,
        decay=decay,
        edge_kinds=edge_kinds,
    )
    walk_payload = walk_result.to_dict()

    # Retain prior round event IDs alongside current wake IDs for subsequent wakes.
    prior_retained = resolved_prior if prior_ids else existing_recent
    seen_event_ids = _dedupe_ordered([*prior_retained, *unchanged, *added])

    if record_context and seen_event_ids:
        graph.record_loaded_context(
            searcher_id, seen_event_ids, tier=tier, owner_being=owner_being
        )

    return {
        "status": "ok",
        "kind": "recalled_history_not_new_observation",
        "query_source": "passive_memory_graph_surprise_walk; no inference",
        "searcher_id": searcher_id,
        "tier": tier,
        "new_event_ids": added_visible,
        "unchanged_event_ids": unchanged,
        "seen_event_ids": seen_event_ids,
        "selected_queries": selected_queries,
        "selection_reasons": selection_reasons,
        "scores": {cid: score.to_dict() for cid, score in scores.items()},
        "classifications": {
            "reminds": reminds,
            "news": news,
            "redundant": redundant,
        },
        "bridges": [b.to_dict() for b in bridges],
        "items": walk_payload["results"],
        "walk": walk_payload,
        "settings": {
            "hops": hops,
            "edges_per_chunk": edges_per_chunk,
            "decay": decay,
            "surprise_threshold": surprise_threshold,
            "recency_window": graph.recency_window,
            "novelty_threshold": graph.novelty_threshold,
            "familiarity_threshold": graph.familiarity_threshold,
        },
    }



def notebook_passive(cfg, room):
    value = copy.deepcopy(cfg['passive_memory'])
    if value.get('source') == 'own-dialogue':
        raise ValueError('inside notebook requires explicit Matrix passive-memory scopes')
    if {'room_id': room} not in value['scopes']:
        value['scopes'].append({'room_id': room})
    return value
