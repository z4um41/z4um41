"""Continuous background dual-agent Inside loop with CostFloorDial and proactive interjection gating."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import inspect
import math
from pathlib import Path
import re
from typing import Any, Awaitable, Callable, Literal, Mapping, Optional, Sequence

from history.graph import Chunk, PassiveMemoryGraph, SurpriseGate
from outsides.face.tools import FaceToolRegistry, ToolResult

RungKind = Literal["deterministic", "local_model", "micro_model", "mid_model", "frontier_model"]
RUNG_KIND_ORDER: tuple[RungKind, ...] = (
    "deterministic",
    "local_model",
    "micro_model",
    "mid_model",
    "frontier_model",
)
RUNG_KIND_RANK: dict[str, int] = {kind: idx for idx, kind in enumerate(RUNG_KIND_ORDER)}

_EMBEDDING_DIMS = 64
_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "do", "for", "from",
    "has", "have", "he", "her", "his", "how", "i", "if", "in", "is", "it", "its",
    "me", "my", "no", "not", "of", "on", "or", "our", "she", "so", "that", "the",
    "their", "them", "they", "this", "to", "us", "was", "we", "were", "what",
    "when", "where", "who", "why", "will", "with", "you", "your",
})

# Bio fact patterns (deterministic $0 extraction)
_BIO_FACT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("name", re.compile(r"\b(?:my name is|call me)\s+([A-Za-z][A-Za-z0-9 ._-]{0,48}?)(?=\s+(?:and|but|so)\b|[,.;:!?\n]|$)", re.IGNORECASE)),
    ("location", re.compile(r"\b(?:i live in|i(?:'m| am) based in)\s+([^.!?\n]{2,80})", re.IGNORECASE)),
    ("role", re.compile(r"\b(?:i(?:'m| am) a|i work as a?)\s+([A-Za-z][A-Za-z0-9 /&_-]{1,60})", re.IGNORECASE)),
    ("project", re.compile(r"\b(?:i(?:'m| am) working on|i work on)\s+([^.!?\n]{2,120})", re.IGNORECASE)),
    ("preference", re.compile(r"\b(?:i prefer|my favorite [a-z0-9 _-]{1,30} is)\s+([^.!?\n]{2,100})", re.IGNORECASE)),
    ("communication_style", re.compile(r"\b(?:keep replies|please be|talk to me)\s+([^.!?\n]{2,80})", re.IGNORECASE)),
    ("note", re.compile(r"\b(?:remember that|remember:|note that)\s+([^.!?\n]{2,160})", re.IGNORECASE)),
)

# Rung 0 fast-path intent patterns
_STATUS_RE = re.compile(
    r"^(?:status|health|healthz|ping|are you there|system status|face status|how are you running)[?!.\s]*$",
    re.IGNORECASE,
)
_TIME_RE = re.compile(
    r"^(?:what(?:'s| is) the (?:current )?(?:time|date)|what time is it|current time|what day is it|what date is it)[?!.\s]*$",
    re.IGNORECASE,
)
_MEMORY_RE = re.compile(
    r"^(?:what do you remember(?: about me)?|memory summary|what do you know about me|show (?:my )?memory|recall (?:my )?facts)[?!.\s]*$",
    re.IGNORECASE,
)
_BIO_RE = re.compile(
    r"^(?:show (?:my )?bio|bio summary|what(?:'s| is) in my bio|my profile|show (?:my )?profile)[?!.\s]*$",
    re.IGNORECASE,
)
_SCHEDULE_LIST_RE = re.compile(
    r"^(?:show (?:my )?schedule|list (?:my )?reminders|my reminders|show (?:my )?reminders|what(?:'s| is) on my schedule)[?!.\s]*$",
    re.IGNORECASE,
)
_SCHEDULE_ADD_RE = re.compile(
    r"^(?:remind me to|add reminder:?|schedule reminder:?)\s+(.+?)(?:\s+(?:at|on|by)\s+([^.!?\n]{2,40}))?[.!?\s]*$",
    re.IGNORECASE,
)
_SCHEDULE_COMPLETE_RE = re.compile(
    r"^(?:complete reminder|mark reminder|finish reminder)\s+(.+?)(?:\s+(?:done|complete|completed))?[.!?\s]*$",
    re.IGNORECASE,
)
_CONTACTS_LIST_RE = re.compile(
    r"^(?:list (?:my )?contacts|show (?:my )?contacts|my contacts)[?!.\s]*$",
    re.IGNORECASE,
)
_CONTACTS_LOOKUP_RE = re.compile(
    r"^(?:find contact|lookup contact|look up contact|contact info for)\s+([^?!.\n]+)[?!.\s]*$",
    re.IGNORECASE,
)
_CONTACTS_ADD_RE = re.compile(
    r"^add contact\s+([A-Za-z][A-Za-z0-9 ._-]{0,48})(?:\s+(.+))?$",
    re.IGNORECASE,
)
_TRANSCRIPT_SEARCH_RE = re.compile(
    r"^(?:search transcript for|search history for|find in transcript)\s+([^?!.\n]+)[?!.\s]*$",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"\+?[0-9][0-9\-() ]{6,}[0-9]")

_ROUTINE_KINDS = frozenset({"heartbeat", "keepalive", "noop", "ping", "ack", "routine"})
_URGENT_KINDS = frozenset({"reminder_due", "urgent_alert", "deadline", "emergency", "step_up_required"})


def deterministic_embedding(text: str, dims: int = _EMBEDDING_DIMS) -> tuple[float, ...]:
    """Deterministic L2-normalized hashed token vector for passive graph similarity."""
    tokens = [
        tok for tok in re.findall(r"[a-z0-9]+", text.lower())
        if len(tok) >= 2 and tok not in _STOPWORDS
    ]
    if not tokens:
        tokens = re.findall(r"[a-z0-9]+", text.lower())
    vec = [0.0] * dims
    if not tokens:
        vec[0] = 1.0
        return tuple(vec)
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dims
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[0] = 1.0
        return tuple(vec)
    return tuple(v / norm for v in vec)


def extract_bio_facts(text: str) -> list[dict[str, str]]:
    """Deterministically extract user-understanding facts for bio.json ($0)."""
    found: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for kind, pattern in _BIO_FACT_PATTERNS:
        for match in pattern.finditer(text):
            value = match.group(1).strip(" ,.;:!?\"'")
            if not value:
                continue
            key = (kind, value.lower())
            if key in seen:
                continue
            seen.add(key)
            found.append({
                "kind": kind,
                "value": value,
                "source_text": text.strip(),
            })
    return found


# ----------------------------------------------------------------------
# Severable Cost-Floor Dial (mirrors apis/model/dial.py semantics)
# ----------------------------------------------------------------------


class FaceEscalationNeeded(Exception):
    """Explicit signal from a dial rung to escalate to the next cheapest rung."""

    def __init__(self, reason: str, *, detail: Optional[dict[str, Any]] = None) -> None:
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("FaceEscalationNeeded requires a non-empty reason")
        super().__init__(reason)
        self.reason = reason.strip()
        self.detail = detail


class FaceDialExhaustedError(Exception):
    """Raised when every rung on the CostFloorDial explicitly declined."""

    def __init__(self, reasons: Sequence[tuple[str, str]]) -> None:
        self.reasons: tuple[tuple[str, str], ...] = tuple(reasons)
        trail = "; ".join(f"{name}: {reason}" for name, reason in self.reasons)
        super().__init__(f"All dial rungs declined ({trail})" if trail else "No dial rungs configured")


@dataclass(frozen=True)
class FaceDialRung:
    """One explicit tier on the Face CostFloorDial."""

    name: str
    kind: RungKind
    provider: Optional[str] = None
    model: Optional[str] = None
    estimated_cost_usd_per_call: float = 0.0
    handler: Optional[Callable[[Any], Any]] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.kind not in RUNG_KIND_RANK:
            raise ValueError(f"Unsupported rung kind: {self.kind!r}")
        if self.kind == "deterministic" and float(self.estimated_cost_usd_per_call) != 0.0:
            raise ValueError("Deterministic rungs must have estimated_cost_usd_per_call == 0.0")

    def to_spec(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "provider": self.provider,
            "model": self.model,
            "estimated_cost_usd_per_call": float(self.estimated_cost_usd_per_call),
        }


@dataclass(frozen=True)
class FaceDialOutcome:
    """Structured result of resolving a turn through the CostFloorDial."""

    value: Any
    rung_name: str
    rung_kind: RungKind
    provider: Optional[str]
    model: Optional[str]
    escalated_from: list[str]
    inference_skipped: bool
    escalation_reasons: dict[str, str] = field(default_factory=dict)


class FaceCostFloorDial:
    """Ordered escalation ladder: deterministic Rung 0 ($0) first, model rungs only on explicit escalation."""

    def __init__(self, rungs: Sequence[FaceDialRung]) -> None:
        if not rungs:
            raise ValueError("FaceCostFloorDial requires at least one rung")
        indexed = list(enumerate(rungs))
        indexed.sort(
            key=lambda pair: (
                0 if pair[1].kind == "deterministic" else 1,
                float(pair[1].estimated_cost_usd_per_call),
                RUNG_KIND_RANK[pair[1].kind],
                pair[0],
            )
        )
        self._rungs: tuple[FaceDialRung, ...] = tuple(r for _, r in indexed)

    @property
    def rungs(self) -> tuple[FaceDialRung, ...]:
        return self._rungs

    async def resolve(self, payload: Any) -> FaceDialOutcome:
        escalated_from: list[str] = []
        escalation_reasons: dict[str, str] = {}
        declined: list[tuple[str, str]] = []
        for rung in self._rungs:
            if rung.handler is None:
                raise RuntimeError(f"Dial rung {rung.name!r} has no handler")
            try:
                result = rung.handler(payload)
                if inspect.isawaitable(result):
                    result = await result
            except FaceEscalationNeeded as esc:
                escalated_from.append(rung.name)
                escalation_reasons[rung.name] = esc.reason
                declined.append((rung.name, esc.reason))
                continue
            return FaceDialOutcome(
                value=result,
                rung_name=rung.name,
                rung_kind=rung.kind,
                provider=rung.provider,
                model=rung.model,
                escalated_from=escalated_from,
                inference_skipped=(rung.kind == "deterministic"),
                escalation_reasons=escalation_reasons,
            )
        raise FaceDialExhaustedError(declined)

    def to_profile_spec(self) -> dict[str, Any]:
        return {
            "rungs": [r.to_spec() for r in self._rungs],
            "has_deterministic_floor": any(r.kind == "deterministic" for r in self._rungs),
            "min_cost_usd_per_call": self._rungs[0].estimated_cost_usd_per_call,
            "max_cost_usd_per_call": self._rungs[-1].estimated_cost_usd_per_call,
        }


# ----------------------------------------------------------------------
# Dual-agent Inside data models & loop
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class InterjectionDecision:
    """Decision from ContinuousFaceInside on whether to speak proactively or stay quiet."""

    action: Literal["speak", "silent"]
    reason: str
    message: str | None = None
    surprise_score: float = 0.0
    is_bridge: bool = False
    matched_rule: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "reason": self.reason,
            "message": self.message,
            "surprise_score": round(self.surprise_score, 6),
            "is_bridge": self.is_bridge,
            "matched_rule": self.matched_rule,
        }


@dataclass(frozen=True)
class TurnResolution:
    """Structured outcome from ContinuousFaceInside.process_turn()."""

    text: str
    rung: int
    provider: str
    model: str
    inference_skipped: bool
    tool_result: ToolResult | None = None
    bio_updated: bool = False
    facts_extracted: tuple[dict[str, str], ...] = ()
    escalated_from: tuple[str, ...] = ()


class ContinuousFaceInside:
    """Background dual-agent Inside maintaining bio.json, PassiveMemoryGraph, CostFloorDial, and interjections."""

    _SEARCHER_ID = "face"
    _BEING = "face"

    def __init__(
        self,
        *,
        memory_dir: str | Path | None = None,
        graph: PassiveMemoryGraph | None = None,
        tools: FaceToolRegistry | None = None,
        provider: str | None = None,
        model: str = "deterministic",
        rung1_handler: Callable[[Mapping[str, Any]], Awaitable[str] | str] | None = None,
        on_interjection: Callable[[InterjectionDecision], Awaitable[None] | None] | None = None,
        surprise_threshold: float = 0.5,
        wake_percentile: float = 80.0,
    ) -> None:
        self.memory_dir: Path | None = Path(memory_dir) if memory_dir is not None else None
        if graph is not None:
            self.graph = graph
        else:
            self.graph = PassiveMemoryGraph(similar_k=6, similar_max_distance=0.75)
            self.graph.register_searcher(
                self._SEARCHER_ID,
                being=self._BEING,
                can_read_private=True,
            )

        self.tools: FaceToolRegistry = tools or FaceToolRegistry(
            memory_dir=self.memory_dir,
            graph=self.graph,
            searcher_id=self._SEARCHER_ID,
        )
        self.provider = provider
        self.model = model
        self._rung1_handler = rung1_handler
        self._on_interjection = on_interjection
        self.gate = SurpriseGate(
            mode="surprise",
            wake_percentile=wake_percentile,
            cold_start_threshold=surprise_threshold,
            min_history=4,
        )

        self._obs_counter = 0
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self.interjections: list[InterjectionDecision] = []

        self.dial = self._build_dial()

    def _build_dial(self) -> FaceCostFloorDial:
        rungs: list[FaceDialRung] = [
            FaceDialRung(
                name="face_inside_rung0",
                kind="deterministic",
                provider="rung0",
                model="deterministic",
                estimated_cost_usd_per_call=0.0,
                handler=self._rung0_handler,
            ),
            FaceDialRung(
                name="face_inside_rung1",
                kind="micro_model",
                provider=self.provider or "fallback",
                model=self.model,
                estimated_cost_usd_per_call=0.00025 if self.provider else 0.00001,
                handler=self._rung1_dispatch,
            ),
        ]
        return FaceCostFloorDial(rungs)

    # ------------------------------------------------------------------
    # Background bio extraction ($0 deterministic)
    # ------------------------------------------------------------------

    async def extract_and_update_bio(self, user_text: str) -> tuple[bool, list[dict[str, str]]]:
        """Extract user facts deterministically and persist updates into bio.json."""
        extracted = extract_bio_facts(user_text)
        if not extracted:
            return False, []
        bio_args: dict[str, Any] = {"action": "update"}
        preferences: list[str] = []
        projects: list[str] = []
        notes: list[str] = []
        for item in extracted:
            kind = item["kind"]
            val = item["value"]
            if kind in ("name", "location", "role"):
                bio_args[kind] = val
            elif kind == "preference":
                preferences.append(val)
            elif kind == "project":
                projects.append(val)
            elif kind == "communication_style":
                bio_args["communication_style"] = val
            else:
                notes.append(val)
        if preferences:
            bio_args["preferences"] = preferences
        if projects:
            bio_args["active_projects"] = projects
        if notes:
            bio_args["notes"] = notes

        res = await self.tools.execute("update_bio", bio_args)
        changed = bool(res.ok and res.data.get("changed"))
        return changed, extracted

    # ------------------------------------------------------------------
    # CostFloorDial Rung 0 & Rung 1 handlers
    # ------------------------------------------------------------------

    async def _rung0_handler(self, payload: Mapping[str, Any]) -> tuple[str, ToolResult | None]:
        text = str(payload.get("text") or "").strip()
        turns_count = int(payload.get("turns_count", 0))
        facts_count = int(payload.get("facts_count", 0))
        facts: Sequence[Mapping[str, str]] = payload.get("facts") or ()

        if not text:
            return "I'm listening. Tell me what you'd like to talk about.", None

        if _STATUS_RE.match(text):
            provider_desc = f"{self.provider} ({self.model})" if self.provider else "local deterministic mode"
            pending = sum(1 for item in self.tools.schedule if item.get("status") == "pending")
            return (
                f"Zaum Face is alive and running on {provider_desc}. "
                f"I have {turns_count} remembered turns, {facts_count} stored user facts, "
                f"{len(self.tools.contacts)} contacts, and {pending} pending reminders.",
                None,
            )

        if _TIME_RE.match(text):
            now = datetime.now(timezone.utc)
            return f"The current UTC time is {now.strftime('%H:%M UTC on %A, %B %d, %Y')}.", None

        if _BIO_RE.match(text):
            res = await self.tools.execute("update_bio", {"action": "get"})
            return res.summary, res

        if _MEMORY_RE.match(text):
            bio_summary = self.tools.render_bio_summary()
            if not facts and not bio_summary and turns_count <= 1:
                return (
                    "I don't have any saved facts about you yet. Tell me what you're working on and I'll remember it.",
                    None,
                )
            parts: list[str] = []
            if facts:
                fact_bits = [f"{f['kind']}: {f['value']}" for f in facts[-8:]]
                parts.append("Here is what I know about you: " + "; ".join(fact_bits) + ".")
            elif bio_summary:
                parts.append(f"Here is what I know about you: {bio_summary}.")
            parts.append(f"I also have {turns_count} conversation turns indexed in memory.")
            return " ".join(parts), None

        # Schedule tools (Rung 0)
        if _SCHEDULE_LIST_RE.match(text):
            res = await self.tools.execute("manage_schedule", {"action": "list"})
            return res.summary, res

        add_sched = _SCHEDULE_ADD_RE.match(text)
        if add_sched:
            title = add_sched.group(1).strip()
            due_at = (add_sched.group(2) or "").strip()
            res = await self.tools.execute(
                "manage_schedule",
                {"action": "add", "title": title, "due_at": due_at},
            )
            return res.summary, res

        comp_sched = _SCHEDULE_COMPLETE_RE.match(text)
        if comp_sched:
            query = comp_sched.group(1).strip()
            args: dict[str, Any] = {"action": "complete"}
            if query.lower().startswith("sched-"):
                args["id"] = query
            else:
                args["title"] = query
            res = await self.tools.execute("manage_schedule", args)
            return res.summary, res

        # Contact tools (Rung 0)
        if _CONTACTS_LIST_RE.match(text):
            res = await self.tools.execute("manage_contacts", {"action": "list"})
            return res.summary, res

        lookup_contact = _CONTACTS_LOOKUP_RE.match(text)
        if lookup_contact:
            res = await self.tools.execute(
                "manage_contacts",
                {"action": "lookup", "query": lookup_contact.group(1).strip()},
            )
            return res.summary, res

        add_contact = _CONTACTS_ADD_RE.match(text)
        if add_contact:
            name = add_contact.group(1).strip(" ,.;:")
            rest = (add_contact.group(2) or "").strip()
            email_match = _EMAIL_RE.search(rest)
            phone_match = _PHONE_RE.search(rest)
            email = email_match.group(0) if email_match else ""
            phone = phone_match.group(0).strip() if phone_match else ""
            notes = rest
            if email:
                notes = notes.replace(email, "").strip(" ,;-")
            if phone:
                notes = notes.replace(phone, "").strip(" ,;-")
            res = await self.tools.execute(
                "manage_contacts",
                {"action": "add", "name": name, "email": email, "phone": phone, "notes": notes},
            )
            return res.summary, res

        # Transcript search (Rung 0)
        search_tx = _TRANSCRIPT_SEARCH_RE.match(text)
        if search_tx:
            res = await self.tools.execute(
                "search_transcript",
                {"query": search_tx.group(1).strip()},
            )
            return res.summary, res

        raise FaceEscalationNeeded("requires_conversational_reasoning")

    async def _rung1_dispatch(self, payload: Mapping[str, Any]) -> tuple[str, ToolResult | None]:
        if self._rung1_handler is not None:
            result = self._rung1_handler(payload)
            if inspect.isawaitable(result):
                result = await result
            return str(result), None
        text = str(payload.get("text") or "").strip()
        return f"I heard you: {text}", None

    async def process_turn(
        self,
        user_text: str,
        *,
        turns_count: int = 0,
        facts_count: int = 0,
        facts: Sequence[Mapping[str, str]] = (),
        recalled: Sequence[str] = (),
        extra_context: Mapping[str, Any] | None = None,
    ) -> TurnResolution:
        """Run background bio extraction and resolve the turn through CostFloorDial (Rung 0 -> Rung 1)."""
        bio_updated, extracted = await self.extract_and_update_bio(user_text)
        payload: dict[str, Any] = {
            "text": user_text,
            "turns_count": turns_count,
            "facts_count": facts_count,
            "facts": facts,
            "recalled": tuple(recalled),
            "bio_summary": self.tools.render_bio_summary(),
            "bio": self.tools.bio,
        }
        if extra_context:
            payload.update(extra_context)

        outcome = await self.dial.resolve(payload)
        reply_text, tool_result = outcome.value
        rung_num = 0 if outcome.inference_skipped else (1 if self.provider else 0)
        used_provider = "rung0" if outcome.inference_skipped else (self.provider or "fallback")
        used_model = "deterministic" if outcome.inference_skipped else (self.model if self.provider else "echo")

        return TurnResolution(
            text=str(reply_text),
            rung=rung_num,
            provider=used_provider,
            model=used_model,
            inference_skipped=outcome.inference_skipped,
            tool_result=tool_result,
            bio_updated=bio_updated,
            facts_extracted=tuple(extracted),
            escalated_from=tuple(outcome.escalated_from),
        )

    # ------------------------------------------------------------------
    # Context summary for Outside / LLM system prompt
    # ------------------------------------------------------------------

    def build_context_sections(self) -> list[str]:
        """Build live bio, pending schedule, and contacts sections for the conversational prompt."""
        sections: list[str] = []
        bio_summary = self.tools.render_bio_summary()
        if bio_summary:
            sections.append(f"Live user bio (bio.json):\n{bio_summary}")
        pending = [item for item in self.tools.schedule if item.get("status") == "pending"]
        if pending:
            lines = [
                f"- {it['title']}" + (f" (due {it['due_at']})" if it.get("due_at") else "")
                for it in pending[-6:]
            ]
            sections.append("Pending schedule reminders:\n" + "\n".join(lines))
        if self.tools.contacts:
            lines = []
            for c in self.tools.contacts[-8:]:
                bits = [v for v in (c.get("relationship"), c.get("email"), c.get("phone")) if v]
                lines.append(f"- {c['name']}" + (f" ({', '.join(bits)})" if bits else ""))
            sections.append("Known personal contacts:\n" + "\n".join(lines))
        return sections

    # ------------------------------------------------------------------
    # Proactive interjection gating (speak only when noteworthy)
    # ------------------------------------------------------------------

    def decide_interjection(self, observation: Mapping[str, Any] | str) -> InterjectionDecision:
        """Decide whether a background event, reminder, or bridge is noteworthy enough to speak up."""
        obs: dict[str, Any] = (
            {"text": observation} if isinstance(observation, str) else dict(observation)
        )
        kind = str(obs.get("kind") or "observation").strip().lower()
        text = str(obs.get("text") or obs.get("title") or "").strip()
        urgent = bool(obs.get("urgent") or obs.get("due"))

        # Rule 1: Routine noise or empty payload -> stay silent
        if not text or kind in _ROUTINE_KINDS:
            decision = InterjectionDecision(
                action="silent",
                reason="routine_or_empty_observation",
                message=None,
                surprise_score=0.0,
                is_bridge=False,
                matched_rule="routine_noise",
            )
            self.interjections.append(decision)
            return decision

        # Rule 2: Urgent alerts or due reminders -> speak immediately
        if urgent or kind in _URGENT_KINDS:
            due_at = str(obs.get("due_at") or "").strip()
            msg = f"Reminder: {text}" + (f" (due {due_at})" if due_at else "")
            decision = InterjectionDecision(
                action="speak",
                reason="urgent_or_due_reminder",
                message=msg,
                surprise_score=1.0,
                is_bridge=False,
                matched_rule="urgent_or_due",
            )
            self.interjections.append(decision)
            return decision

        # Rule 3: Score against PassiveMemoryGraph + SurpriseGate
        self._obs_counter += 1
        chunk_id = str(obs.get("id") or f"obs-{self._obs_counter:06d}")
        chunk = Chunk(
            chunk_id=chunk_id,
            text=text,
            embedding=deterministic_embedding(text),
            event_id=chunk_id,
            sender=str(obs.get("source") or "background"),
            tier="private",
            owner_being=self._BEING,
            source=kind,
            sent_at=str(obs.get("timestamp") or datetime.now(timezone.utc).isoformat()),
        )
        bridges = self.graph.add_chunk(chunk)
        bridge_report = bridges.get(f"private:{self._BEING}")
        score = self.graph.score_chunk(
            self._SEARCHER_ID,
            chunk_id,
            tier="private",
            use_cache=False,
        )
        # Record in loaded context so immediate duplicates become redundant on subsequent checks
        self.graph.record_loaded_context(self._SEARCHER_ID, [chunk_id], tier="private")

        if score.is_bridge or bridge_report is not None:
            decision = InterjectionDecision(
                action="speak",
                reason="memory_bridge_detected",
                message=f"Noteworthy connection: {text}",
                surprise_score=score.surprise,
                is_bridge=True,
                matched_rule="bridge",
            )
            self.interjections.append(decision)
            return decision

        if score.classification == "redundant":
            decision = InterjectionDecision(
                action="silent",
                reason="redundant_observation",
                message=None,
                surprise_score=score.surprise,
                is_bridge=False,
                matched_rule="redundant",
            )
            self.interjections.append(decision)
            return decision

        gate_decision = self.gate.evaluate(self._SEARCHER_ID, obs, score)
        if gate_decision.wake:
            decision = InterjectionDecision(
                action="speak",
                reason="noteworthy_surprise",
                message=f"Heads up: {text}",
                surprise_score=score.surprise,
                is_bridge=score.is_bridge,
                matched_rule=gate_decision.decided_by,
            )
        else:
            decision = InterjectionDecision(
                action="silent",
                reason="below_surprise_threshold",
                message=None,
                surprise_score=score.surprise,
                is_bridge=score.is_bridge,
                matched_rule=gate_decision.decided_by,
            )
        self.interjections.append(decision)
        return decision

    # ------------------------------------------------------------------
    # Continuous async background loop
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start the continuous background Inside loop."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        """Gracefully stop the continuous background Inside loop."""
        self._running = False
        if self._task is not None:
            await self._queue.put({"_stop": True})
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def enqueue_observation(self, observation: Mapping[str, Any] | str) -> None:
        """Enqueue a background observation for asynchronous interjection evaluation."""
        payload = {"text": observation} if isinstance(observation, str) else dict(observation)
        await self._queue.put({"_kind": "observation", "payload": payload})

    async def enqueue_bio_extraction(self, user_text: str) -> None:
        """Enqueue a user utterance for non-blocking background bio.json extraction."""
        await self._queue.put({"_kind": "bio", "text": user_text})

    async def flush(self) -> None:
        """Wait until all queued background items have been processed."""
        await self._queue.join()

    async def _run_loop(self) -> None:
        while self._running:
            item = await self._queue.get()
            try:
                if item.get("_stop"):
                    return
                item_kind = item.get("_kind")
                if item_kind == "bio":
                    await self.extract_and_update_bio(str(item.get("text") or ""))
                elif item_kind == "observation":
                    decision = self.decide_interjection(item.get("payload") or {})
                    if decision.action == "speak" and self._on_interjection is not None:
                        res = self._on_interjection(decision)
                        if inspect.isawaitable(res):
                            await res
            finally:
                self._queue.task_done()
