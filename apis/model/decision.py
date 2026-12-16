"""Universal Decision-Point Adapter: answer a named decision at the cheapest sufficient rung, and trace every call.

`DecisionAdapter.decide` runs deterministic code first (Rung 0, $0), then asks healthy models from a
`ModelDoctorCatalog` in ascending cost order. An attempt that fails, declines, or reports low confidence escalates
to the next one. Each escalation is logged, returned in `Decision.attempts`, and exported as a span. When nothing
answers, `decide` raises `DecisionExhaustedError`; it never returns a rejected answer.

Rung numbers are the ranks in `dial.RUNG_KIND_ORDER`: 0 deterministic, 1 local, 2 micro, 3 mid, 4 frontier.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field, replace
import inspect
import json
import logging
import math
import os
from pathlib import Path
import threading
import time
from typing import Any, Awaitable, Callable, Collection, Iterable, Literal, Mapping, Optional, Sequence, Union
from urllib.parse import quote

import httpx

from apis.model.dial import RUNG_KIND_ORDER, RUNG_KIND_RANK, DialExhaustedError, EscalationNeeded, RungKind
from apis.model.otel import DecisionSpan, SpanEmitter, new_span_id, new_trace_id
from apis.model.providers import NOT_SENT, ProviderError

log = logging.getLogger(__name__)

Provider = Literal["deterministic", "vertex", "bedrock", "anthropic", "openai", "openai_compat"]
PROVIDERS: tuple[Provider, ...] = ("deterministic", "vertex", "bedrock", "anthropic", "openai", "openai_compat")
MODEL_RUNGS = range(1, len(RUNG_KIND_ORDER))
PARAMS = {"max_tokens", "temperature", "top_p", "stop"}
REQUEST_FAULTS = {400, 413, 422}  # The request is at fault, so these do not count against a model's health.
PROBE_DEADLINE_S = 10.0


# --- What goes in and what comes out ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Verdict:
    """An answer with a confidence from 0 to 1. Return one from `deterministic_fn` or `Prompt.parse`."""

    value: Any
    confidence: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"Verdict.confidence must be between 0 and 1, got {self.confidence!r}")


@dataclass(frozen=True)
class Prompt:
    """A composed prompt. `params` accepts max_tokens, temperature, top_p and stop (a list of strings).

    `parse` turns the model's text into a value or a `Verdict`. If it raises, the decision escalates.
    """

    messages: Sequence[Mapping[str, str]]
    system: Optional[str] = None
    params: Mapping[str, Any] = field(default_factory=dict)
    parse: Optional[Callable[[str], Any]] = None

    def __post_init__(self) -> None:
        if not self.messages:
            raise ValueError("Prompt.messages must not be empty")
        for message in self.messages:
            if message.get("role") not in ("user", "assistant") or not isinstance(message.get("content"), str):
                raise ValueError("Each prompt message needs a 'user' or 'assistant' role and string content")
        unknown = set(self.params) - PARAMS
        if unknown:
            raise ValueError(f"Unsupported prompt params {sorted(unknown)}; use {sorted(PARAMS)}")

    @classmethod
    def of(cls, composed: Any) -> "Prompt":
        """Accept a Prompt, a user message string, or a mapping of Prompt fields."""
        if isinstance(composed, cls):
            return composed
        if isinstance(composed, str):
            return cls(messages=[{"role": "user", "content": composed}])
        if isinstance(composed, Mapping) and "messages" in composed:
            return cls(**composed)
        raise TypeError("Compose a Prompt, a string, or a mapping with 'messages'; pass prompt_builder to convert "
                        f"{type(composed).__name__} input")


def parse_json_verdict(text: str) -> Verdict:
    """A `Prompt.parse` for models told to answer `{"value": ..., "confidence": 0.0-1.0}`."""
    answer = json.loads(text)
    return Verdict(answer["value"], answer["confidence"])


@dataclass(frozen=True)
class Constraints:
    """What a decision requires of a model.

    - `capabilities`: the model must have all of them.
    - `residency`: the regions where data may be processed. A model that states no residency does not qualify.
    - `max_latency_ms`: the limit for each model call. It excludes slower models and shortens the call deadline.
    - `min_confidence`: the lowest acceptable confidence. A plain value from deterministic code counts as certain;
      a model answer without a `Verdict` does not qualify.
    - `timeout_s`: the deadline for each model call.
    """

    capabilities: Collection[str] = frozenset()
    residency: Optional[Collection[str]] = None
    max_latency_ms: Optional[float] = None
    min_confidence: Optional[float] = None
    timeout_s: float = 30.0

    def __post_init__(self) -> None:
        if isinstance(self.capabilities, str) or isinstance(self.residency, str):
            raise TypeError("Constraints.capabilities and residency are collections of strings, not one string")

    @property
    def deadline_s(self) -> float:
        return self.timeout_s if self.max_latency_ms is None else min(self.timeout_s, self.max_latency_ms / 1000)


@dataclass(frozen=True)
class Attempt:
    """One rung call. `cost_usd` is None when the provider reported no usage."""

    candidate: str
    rung: int
    outcome: str
    reason: Optional[str]
    latency_ms: float
    cost_usd: Optional[float]
    span_id: str


@dataclass(frozen=True)
class Decision:
    """An accepted answer. Pass `span_id` to `record_judgment`. `cost_usd` sums the known costs of all attempts."""

    value: Any
    point: str
    rung: int
    rung_kind: RungKind
    provider: str
    model: str
    confidence: Optional[float]
    policy_version: str
    trace_id: str
    span_id: str
    attempts: tuple[Attempt, ...]

    @property
    def cost_usd(self) -> float:
        return sum(attempt.cost_usd or 0.0 for attempt in self.attempts)


class DecisionExhaustedError(DialExhaustedError):
    """No rung gave an acceptable answer."""

    def __init__(self, point: str, attempts: Sequence[Attempt], ineligible: Mapping[str, str]) -> None:
        self.point, self.attempts, self.ineligible = point, tuple(attempts), dict(ineligible)
        reasons = [(a.candidate, a.reason or a.outcome) for a in attempts] + list(ineligible.items())
        trail = "; ".join(f"{name}: {reason}" for name, reason in reasons) or "no rung is available"
        super().__init__(reasons, f"Decision point {point!r} has no acceptable answer ({trail})")


# --- The catalog -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelEntry:
    """One callable model. `source` says where its prices and limits come from, and when they were checked.

    `vertex` needs `project` and `region`, `bedrock` needs `region`, and `openai_compat` needs `base_url`
    (including `/v1`). `api_key_env` names the environment variable that holds the key.
    """

    provider: Provider
    model: str
    kind: RungKind
    input_usd_per_mtok: float
    output_usd_per_mtok: float
    source: str
    capabilities: Collection[str] = frozenset()
    residency: Collection[str] = frozenset()
    expected_latency_ms: Optional[float] = None
    region: Optional[str] = None
    project: Optional[str] = None
    base_url: Optional[str] = None
    api_key_env: Optional[str] = None

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ValueError(f"ModelEntry.provider must be one of {PROVIDERS}, got {self.provider!r}")
        if self.kind not in RUNG_KIND_RANK:
            raise ValueError(f"ModelEntry.kind must be one of {RUNG_KIND_ORDER}, got {self.kind!r}")
        if (self.provider == "deterministic") != (self.kind == "deterministic"):
            raise ValueError("The deterministic provider and the deterministic kind go together")
        if not self.model or not self.source:
            raise ValueError("ModelEntry needs a model and the source of its prices and limits")
        for price in (self.input_usd_per_mtok, self.output_usd_per_mtok):
            if not math.isfinite(price) or price < 0:
                raise ValueError(f"{self.model}: prices must be finite and >= 0, got {price!r}")
        if isinstance(self.capabilities, str) or isinstance(self.residency, str):
            raise TypeError(f"{self.model}: capabilities and residency are collections of strings, not one string")
        needs = {"vertex": ("project", "region"), "bedrock": ("region",), "openai_compat": ("base_url",)}
        missing = [name for name in needs.get(self.provider, ()) if not getattr(self, name)]
        if missing:
            raise ValueError(f"{self.provider}/{self.model} needs {' and '.join(missing)}")
        if self.base_url:
            object.__setattr__(self, "base_url", self.base_url.rstrip("/"))

    @property
    def key(self) -> str:
        place = self.region or self.base_url
        return f"{self.provider}/{self.model}" + (f"@{place}" if place else "")

    @property
    def rung(self) -> int:
        return RUNG_KIND_RANK[self.kind]

    def cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_usd_per_mtok + output_tokens * self.output_usd_per_mtok) / 1_000_000


DETERMINISTIC = ModelEntry("deterministic", "code", "deterministic", 0.0, 0.0, "local code; no inference")


@dataclass
class Health:
    """What the doctor knows about one model."""

    consecutive_failures: int = 0
    unhealthy_until: float = 0.0
    latency_ms: Optional[float] = None
    last_error: Optional[str] = None


CatalogSource = Union[str, Path, Iterable[ModelEntry],
                      Callable[[], Union[Iterable[ModelEntry], Awaitable[Iterable[ModelEntry]]]]]


class ModelDoctorCatalog:
    """The models you can call, their prices, and their current health.

    `source` is a JSON file holding a list of `ModelEntry` fields, a collection of entries, or a sync or async
    callable that returns entries. The catalog reads it again once `refresh_s` seconds pass. If the source is
    unreadable, the error propagates instead of leaving old prices in use.

    After `failure_threshold` failures in a row a model is unhealthy for `cooldown_s` seconds. It then gets one
    trial call, and another failure starts a new cooldown.
    """

    def __init__(self, source: CatalogSource, *, refresh_s: float = 300.0, failure_threshold: int = 2,
                 cooldown_s: float = 30.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._source = source if callable(source) or isinstance(source, (str, Path)) else tuple(source)
        self.refresh_s, self.failure_threshold, self.cooldown_s = refresh_s, failure_threshold, cooldown_s
        self._clock = clock
        self._entries: dict[str, ModelEntry] = {}
        self._health: dict[str, Health] = {}
        self._loaded_at: Optional[float] = None
        self._lock = asyncio.Lock()

    @property
    def entries(self) -> tuple[ModelEntry, ...]:
        """Rung 0, then every model in the last loaded source."""
        return (DETERMINISTIC, *self._entries.values())

    def health(self, entry: ModelEntry) -> Health:
        return self._health.setdefault(entry.key, Health())

    async def refresh(self) -> None:
        """Read the source again. Models that remain keep their failures, but not their observed latency.

        Without that reset, one slow call could exclude a model from latency-constrained decisions for good.
        """
        if isinstance(self._source, (str, Path)):
            loaded = [ModelEntry(**row) for row in json.loads(Path(self._source).read_text(encoding="utf-8"))]
        elif callable(self._source):
            result = self._source()
            loaded = list(await result if inspect.isawaitable(result) else result)
        else:
            loaded = list(self._source)
        entries: dict[str, ModelEntry] = {}
        for entry in loaded:
            if entry.provider == "deterministic":
                raise ValueError("The catalog provides Rung 0 itself; list only models in its source")
            if entry.key in entries:
                raise ValueError(f"The catalog source lists {entry.key} twice")
            entries[entry.key] = entry
        self._entries = entries
        self._health = {key: replace(health, latency_ms=None) for key, health in self._health.items() if key in entries}
        self._loaded_at = self._clock()

    async def ensure_fresh(self) -> None:
        async with self._lock:
            if self._loaded_at is None or self._clock() - self._loaded_at >= self.refresh_s:
                await self.refresh()

    def objection(self, entry: ModelEntry, constraints: Constraints,
                  rungs: Collection[int] = MODEL_RUNGS) -> Optional[str]:
        """Why `entry` cannot serve now, or None if it can."""
        health = self.health(entry)
        if entry.rung not in rungs:
            return f"policy excludes rung {entry.rung}"
        if health.unhealthy_until > self._clock():
            return f"unhealthy: {health.last_error}"
        missing = set(constraints.capabilities) - set(entry.capabilities)
        if missing:
            return f"lacks {sorted(missing)}"
        if constraints.residency is not None:
            if not entry.residency:
                return "states no residency"
            outside = set(entry.residency) - set(constraints.residency)
            if outside:
                return f"processes data in {sorted(outside)}"
        if constraints.max_latency_ms is not None:
            latency = self._latency(entry)
            if latency is None:
                return "states no latency"
            if latency > constraints.max_latency_ms:
                return f"takes about {latency:.0f} ms"
        return None

    def candidates(self, constraints: Constraints = Constraints(), *, rungs: Collection[int] = MODEL_RUNGS,
                   input_tokens: int = 1000, output_tokens: int = 1000) -> list[ModelEntry]:
        """Every model that can serve now, cheapest first for a call of this size, then fastest."""
        def rank(entry: ModelEntry) -> tuple[float, float, str]:
            latency = self._latency(entry)
            return entry.cost_usd(input_tokens, output_tokens), math.inf if latency is None else latency, entry.key
        return sorted((e for e in self._entries.values() if self.objection(e, constraints, rungs) is None), key=rank)

    def select(self, constraints: Constraints = Constraints(), **size: Any) -> Optional[ModelEntry]:
        """The cheapest model that can serve now, or None."""
        return next(iter(self.candidates(constraints, **size)), None)

    def report_success(self, entry: ModelEntry, latency_ms: Optional[float] = None) -> None:
        health = self.health(entry)
        health.consecutive_failures, health.unhealthy_until, health.last_error = 0, 0.0, None
        if latency_ms is not None:
            health.latency_ms = latency_ms if health.latency_ms is None else 0.8 * health.latency_ms + 0.2 * latency_ms

    def report_failure(self, entry: ModelEntry, reason: str, *, certain: bool = False) -> None:
        """Count a failure. If it is `certain`, start the cooldown without waiting for the threshold."""
        health = self.health(entry)
        health.consecutive_failures += 1
        health.last_error = reason
        if certain or health.consecutive_failures >= self.failure_threshold:
            health.unhealthy_until = self._clock() + self.cooldown_s

    def _latency(self, entry: ModelEntry) -> Optional[float]:
        observed = self.health(entry).latency_ms
        return entry.expected_latency_ms if observed is None else observed


# --- Provider wire formats -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Completion:
    text: str
    prompt_tokens: Optional[int]
    completion_tokens: Optional[int]
    stop_reason: Optional[str]


@dataclass(frozen=True)
class Wire:
    """How one provider frames a request and an answer. `complete` lists the stop reasons of a finished answer.

    A GET of `probe_url` costs nothing and fails if the key is refused or, where the provider can tell, the model
    does not exist.
    """

    url: Callable[[ModelEntry], str]
    body: Callable[[str, Prompt], dict[str, Any]]
    read: Callable[[dict[str, Any]], Completion]
    complete: frozenset[str]
    key_env: Optional[str] = None
    key_header: str = "Authorization"
    headers: Mapping[str, str] = field(default_factory=dict)
    probe_url: Optional[Callable[[ModelEntry], str]] = None


def _renamed(params: Mapping[str, Any], names: Mapping[str, str]) -> dict[str, Any]:
    return {names.get(name, name): value for name, value in params.items()}


def _anthropic_body(model: str, prompt: Prompt) -> dict[str, Any]:
    return {"model": model, **({"system": prompt.system} if prompt.system else {}),
            "messages": [dict(m) for m in prompt.messages], **_renamed(prompt.params, {"stop": "stop_sequences"})}


def _anthropic_read(answer: dict[str, Any]) -> Completion:
    usage = answer.get("usage") or {}
    text = "".join(block["text"] for block in answer["content"] if block["type"] == "text")
    return Completion(text, usage.get("input_tokens"), usage.get("output_tokens"), answer["stop_reason"])


def _openai_body(max_tokens_name: str) -> Callable[[str, Prompt], dict[str, Any]]:
    def body(model: str, prompt: Prompt) -> dict[str, Any]:
        system = [{"role": "system", "content": prompt.system}] if prompt.system else []
        return {"model": model, "messages": [*system, *(dict(m) for m in prompt.messages)],
                **_renamed(prompt.params, {"max_tokens": max_tokens_name})}
    return body


def _openai_read(answer: dict[str, Any]) -> Completion:
    choice, usage = answer["choices"][0], answer.get("usage") or {}
    return Completion(choice["message"].get("content") or "", usage.get("prompt_tokens"),
                      usage.get("completion_tokens"), choice["finish_reason"])


def _vertex_url(entry: ModelEntry) -> str:
    host = "aiplatform.googleapis.com" if entry.region == "global" else f"{entry.region}-aiplatform.googleapis.com"
    return (f"{entry.base_url or f'https://{host}'}/v1/projects/{entry.project}/locations/{entry.region}"
            f"/publishers/google/models/{quote(entry.model, safe='')}:generateContent")


def _vertex_body(model: str, prompt: Prompt) -> dict[str, Any]:
    roles = {"user": "user", "assistant": "model"}
    names = {"max_tokens": "maxOutputTokens", "top_p": "topP", "stop": "stopSequences"}
    return {**({"systemInstruction": {"parts": [{"text": prompt.system}]}} if prompt.system else {}),
            "contents": [{"role": roles[m["role"]], "parts": [{"text": m["content"]}]} for m in prompt.messages],
            "generationConfig": _renamed(prompt.params, names)}


def _vertex_read(answer: dict[str, Any]) -> Completion:
    candidate, usage = answer["candidates"][0], answer.get("usageMetadata") or {}
    parts = (candidate.get("content") or {}).get("parts") or []
    output = usage.get("candidatesTokenCount")
    thoughts = usage.get("thoughtsTokenCount")  # Billed as output, but counted apart from the candidates.
    if thoughts is not None:
        output = (output or 0) + thoughts
    text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
    return Completion(text, usage.get("promptTokenCount"), output, candidate["finishReason"])


def _bedrock_url(entry: ModelEntry) -> str:
    host = entry.base_url or f"https://bedrock-runtime.{entry.region}.amazonaws.com"
    return f"{host}/model/{quote(entry.model, safe='')}/converse"


def _bedrock_body(model: str, prompt: Prompt) -> dict[str, Any]:
    names = {"max_tokens": "maxTokens", "top_p": "topP", "stop": "stopSequences"}
    return {**({"system": [{"text": prompt.system}]} if prompt.system else {}),
            "messages": [{"role": m["role"], "content": [{"text": m["content"]}]} for m in prompt.messages],
            "inferenceConfig": _renamed(prompt.params, names)}


def _bedrock_read(answer: dict[str, Any]) -> Completion:
    usage = answer.get("usage") or {}
    text = "".join(block.get("text", "") for block in answer["output"]["message"]["content"])
    return Completion(text, usage.get("inputTokens"), usage.get("outputTokens"), answer["stopReason"])


def _anthropic_base(entry: ModelEntry) -> str:
    return f"{entry.base_url or 'https://api.anthropic.com'}/v1"


def _openai_base(entry: ModelEntry) -> str:
    return entry.base_url or "https://api.openai.com/v1"


WIRES: dict[str, Wire] = {
    "anthropic": Wire(
        url=lambda e: f"{_anthropic_base(e)}/messages", body=_anthropic_body, read=_anthropic_read,
        complete=frozenset({"end_turn", "stop_sequence"}), key_env="ANTHROPIC_API_KEY", key_header="x-api-key",
        headers={"anthropic-version": "2023-06-01"}, probe_url=lambda e: f"{_anthropic_base(e)}/models/{e.model}"),
    "openai": Wire(
        url=lambda e: f"{_openai_base(e)}/chat/completions", body=_openai_body("max_completion_tokens"),
        read=_openai_read, complete=frozenset({"stop"}), key_env="OPENAI_API_KEY",
        probe_url=lambda e: f"{_openai_base(e)}/models/{e.model}"),
    "openai_compat": Wire(
        url=lambda e: f"{e.base_url}/chat/completions", body=_openai_body("max_tokens"), read=_openai_read,
        complete=frozenset({"stop"}), probe_url=lambda e: f"{e.base_url}/models"),
    "vertex": Wire(url=_vertex_url, body=_vertex_body, read=_vertex_read, complete=frozenset({"STOP"})),
    "bedrock": Wire(
        url=_bedrock_url, body=_bedrock_body, read=_bedrock_read, complete=frozenset({"end_turn", "stop_sequence"}),
        key_env="AWS_BEARER_TOKEN_BEDROCK"),
}


class HeaderAuth(httpx.Auth):
    """Send a fixed credential header."""

    def __init__(self, name: str, value: str) -> None:
        self._name, self._value = name, value

    def auth_flow(self, request: httpx.Request):
        request.headers[self._name] = self._value
        yield request


class GoogleApplicationAuth(httpx.Auth):
    """Send an access token from Google application default credentials, and renew it when it expires."""

    def __init__(self) -> None:
        self._credentials: Any = None
        self._lock = threading.Lock()

    def _token(self) -> str:
        import google.auth
        from google.auth.exceptions import GoogleAuthError
        from google.auth.transport.requests import Request
        with self._lock:
            try:
                if self._credentials is None:
                    self._credentials, _ = google.auth.default(
                        scopes=["https://www.googleapis.com/auth/cloud-platform"])
                if not self._credentials.valid:
                    self._credentials.refresh(Request())
            except GoogleAuthError as exc:
                raise ProviderError(f"Google credentials are unavailable: {exc}") from exc
            return self._credentials.token

    async def async_auth_flow(self, request: httpx.Request):
        request.headers["Authorization"] = f"Bearer {await asyncio.to_thread(self._token)}"
        yield request


# --- The policy ------------------------------------------------------------------------------------------------


@dataclass
class PointPolicy:
    """Which rungs one decision point may use. `floor` is the lowest rung to try, so it is also where to start.

    Judgments move the floor. Enough good ones at the rung serving a point lower the floor by one allowed rung,
    and enough poor ones exclude that rung. The floor therefore settles on the cheapest sufficient rung. Each move
    raises `version` and starts a new count of judgments.
    """

    floor: int = 0
    allow_deterministic: bool = True
    insufficient: set[int] = field(default_factory=set)
    version: int = 1
    scores: dict[int, list[float]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.floor not in range(len(RUNG_KIND_ORDER)):
            raise ValueError(f"PointPolicy.floor must be a rung from 0 to {len(RUNG_KIND_ORDER) - 1}")

    @property
    def label(self) -> str:
        return f"v{self.version}"

    @property
    def rungs(self) -> frozenset[int]:
        allowed = set(range(self.floor, len(RUNG_KIND_ORDER))) - self.insufficient
        return frozenset(allowed if self.allow_deterministic else allowed - {0})

    def judge(self, rung: int, score: float, *, escalated: bool, sufficient_score: float, judgments: int) -> None:
        scores = self.scores.setdefault(rung, [])
        scores.append(score)
        if len(scores) < judgments:
            return
        mean = sum(scores) / len(scores)
        scores.clear()
        if mean < sufficient_score:
            self.insufficient.add(rung)
        else:
            lowest = 0 if self.allow_deterministic else 1
            cheaper = [r for r in range(lowest, self.floor) if r not in self.insufficient]
            if escalated or not cheaper:
                return  # A lower rung already had its turn, or none is left to try.
            self.floor = cheaper[-1]
        self.version += 1
        self.scores.clear()


# --- The adapter -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Answer:
    value: Any
    confidence: Optional[float]


@dataclass(frozen=True)
class _Served:
    """An accepted attempt that awaits judgment. `span` is its evaluator span, without the prompt."""

    span: DecisionSpan
    escalated: bool


class _CodeFailed(Exception):
    """The caller's deterministic function raised."""


class DecisionAdapter:
    """Answer decision points. Use it as an async context manager, or call `aclose`, to send the last spans.

    - `emitter`: where spans go. By default, the OTEL_* environment variables decide.
    - `policies`: starting policies by decision point. Save `adapter.policies` to keep what judgments taught it.
    - `auth`: an `httpx.Auth` for each provider that replaces its default credential, such as a SigV4 signer for
      `bedrock`. The defaults are an API key from the environment, and application default credentials for `vertex`.
    - `sufficient_score` and `judgments_per_step`: the mean score, and the number of judgments, that move a policy.
    - `max_output_tokens`: applies when a prompt sets no `max_tokens`.
    - `max_judgeable`: how many recent decisions stay open to judgment.
    """

    def __init__(self, catalog: ModelDoctorCatalog, *, emitter: Optional[SpanEmitter] = None,
                 transport: Optional[httpx.AsyncBaseTransport] = None,
                 auth: Optional[Mapping[str, httpx.Auth]] = None, env: Mapping[str, str] = os.environ,
                 policies: Optional[Mapping[str, PointPolicy]] = None, sufficient_score: float = 0.8,
                 judgments_per_step: int = 5, max_output_tokens: int = 1024, max_judgeable: int = 10_000) -> None:
        self.catalog = catalog
        self.emitter = emitter if emitter is not None else SpanEmitter.from_env(env)
        self.policies: dict[str, PointPolicy] = dict(policies or {})
        self.sufficient_score, self.judgments_per_step = sufficient_score, judgments_per_step
        self.max_output_tokens, self.max_judgeable = max_output_tokens, max_judgeable
        self._http = httpx.AsyncClient(transport=transport)
        self._env = env
        self._auth: dict[str, httpx.Auth] = {"vertex": GoogleApplicationAuth(), **(auth or {})}
        self._served: OrderedDict[str, _Served] = OrderedDict()

    async def __aenter__(self) -> "DecisionAdapter":
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()
        await self.emitter.aclose()

    def policy(self, point: str) -> PointPolicy:
        return self.policies.setdefault(point, PointPolicy())

    async def decide(self, point: str, input_data: Any, *, deterministic_fn: Optional[Callable[[Any], Any]] = None,
                     prompt_builder: Optional[Callable[[Any], Any]] = None, context_recipe: Any = None,
                     constraints: Optional[Constraints] = None) -> Decision:
        """Answer `point` for `input_data` at the cheapest rung that gives an acceptable answer.

        `deterministic_fn` takes `input_data` and returns a value or a `Verdict`, or raises `EscalationNeeded` to
        decline. `prompt_builder` takes `input_data` and returns what `Prompt.of` accepts; it runs only if a model
        is needed. Both can be async. `context_recipe` describes how you assembled the context, and goes on every
        span. Raises `DecisionExhaustedError` when no rung gives an acceptable answer.
        """
        constraints = constraints or Constraints()
        policy = self.policy(point)
        rungs = policy.rungs
        root = DecisionSpan(name=f"decision {point}", kind="CHAIN", point=point, policy_version=policy.label,
                            trace_id=new_trace_id(), span_id=new_span_id(), start_ns=time.time_ns(),
                            context_recipe=context_recipe, input=input_data, outcome="cancelled", error="cancelled")
        attempts: list[Attempt] = []
        started = time.perf_counter()
        try:
            if deterministic_fn is not None and 0 in rungs:
                span = self._child(root, DETERMINISTIC, "TOOL", input=input_data, prompt_tokens=0,
                                   completion_tokens=0, cost_usd=0.0,
                                   model=getattr(deterministic_fn, "__name__", DETERMINISTIC.model))
                answer = await self._attempt(span, attempts, DETERMINISTIC, constraints,
                                             self._run_code(span, deterministic_fn, input_data))
                if answer:
                    return self._accept(root, span, attempts, answer)

            prompt = await self._compose(prompt_builder, input_data)
            await self.catalog.ensure_fresh()
            characters = len(prompt.system or "") + sum(len(m["content"]) for m in prompt.messages)
            candidates = self.catalog.candidates(
                constraints, rungs=rungs, output_tokens=prompt.params["max_tokens"],
                input_tokens=characters // 4)  # About 4 characters a token: enough to rank, never recorded.
            ineligible = {entry.key: reason for entry in self.catalog.entries[1:]
                          if (reason := self.catalog.objection(entry, constraints, rungs))}
            for entry in candidates:
                span = self._child(root, entry, "LLM", model=entry.model, system=prompt.system,
                                   messages=prompt.messages, params=prompt.params)
                answer = await self._attempt(span, attempts, entry, constraints,
                                             self._ask(span, entry, prompt, constraints.deadline_s))
                if answer:
                    return self._accept(root, span, attempts, answer)
            raise DecisionExhaustedError(point, attempts, ineligible)
        except Exception as exc:
            root.outcome, root.error = "failed", _describe(exc)
            raise
        finally:
            root.latency_ms = _elapsed_ms(started)
            self.emitter.emit(root)

    async def record_judgment(self, span_id: str, score: float) -> PointPolicy:
        """Score an accepted decision from 0 (wrong) to 1 (right), and return the point's policy.

        A decision can be judged once. The score goes to the same trace as an evaluator span. It moves the policy
        only if the policy has not changed since the decision: older evidence says nothing about the current floor.
        """
        if isinstance(score, bool) or not 0.0 <= score <= 1.0:
            raise ValueError(f"A judgment score must be a number from 0 to 1, got {score!r}")
        if span_id not in self._served:
            raise KeyError(f"Span {span_id!r} is not an accepted decision awaiting judgment")
        served = self._served.pop(span_id)
        span, policy = served.span, self.policy(served.span.point)
        if span.policy_version == policy.label:
            policy.judge(span.rung, score, escalated=served.escalated, sufficient_score=self.sufficient_score,
                         judgments=self.judgments_per_step)
            if policy.label != span.policy_version:
                log.info("Decision point %s moved to policy %s: rungs %s", span.point, policy.label,
                         sorted(policy.rungs))
        self.emitter.emit(replace(span, start_ns=time.time_ns(), score=float(score)))
        return policy

    async def examine(self) -> dict[str, str]:
        """Read the catalog source again, probe every model that has a free endpoint, and return each one's health.

        `vertex` and `bedrock` are not probed; their health comes from decisions.
        """
        await self.catalog.refresh()
        entries = self.catalog.entries[1:]
        return dict(zip((entry.key for entry in entries), await asyncio.gather(*map(self._probe, entries))))

    async def _probe(self, entry: ModelEntry) -> str:
        wire = WIRES[entry.provider]
        if wire.probe_url is None:
            return "not probed"
        try:
            await self._call("GET", wire.probe_url(entry), entry, wire, deadline_s=PROBE_DEADLINE_S)
        except ProviderError as exc:
            self.catalog.report_failure(entry, str(exc)[:500], certain=True)
            return f"unhealthy: {exc}"[:500]
        self.catalog.report_success(entry)
        return "healthy"

    async def _compose(self, prompt_builder: Optional[Callable[[Any], Any]], input_data: Any) -> Prompt:
        composed = input_data if prompt_builder is None else prompt_builder(input_data)
        prompt = Prompt.of(await composed if inspect.isawaitable(composed) else composed)
        return replace(prompt, params={"max_tokens": self.max_output_tokens, **prompt.params})

    def _child(self, root: DecisionSpan, entry: ModelEntry, kind: str, **fields: Any) -> DecisionSpan:
        return replace(root, **{
            "name": f"{root.point} {entry.key}", "kind": kind, "span_id": new_span_id(),
            "parent_span_id": root.span_id, "start_ns": time.time_ns(), "rung": entry.rung, "rung_kind": entry.kind,
            "provider": entry.provider, "input": None, **fields})

    async def _attempt(self, span: DecisionSpan, attempts: list[Attempt], entry: ModelEntry,
                       constraints: Constraints, call: Awaitable[_Answer]) -> Optional[_Answer]:
        """Await one rung and record how it went. Returns None when the decision must escalate."""
        started = time.perf_counter()
        try:
            answer = await call
            span.confidence = answer.confidence
            if constraints.min_confidence is not None:
                if answer.confidence is None:
                    raise EscalationNeeded("reported no confidence; return a Verdict from Prompt.parse")
                if answer.confidence < constraints.min_confidence:
                    raise EscalationNeeded(f"confidence {answer.confidence} is below {constraints.min_confidence}")
            span.outcome, span.error = "accepted", None
            return answer
        except EscalationNeeded as exc:
            span.outcome, span.reason, span.error = "declined", exc.reason, None
            log.info("Decision point %s: %s declined: %s", span.point, entry.key, exc.reason)
        except (ProviderError, _CodeFailed) as exc:
            span.outcome, span.reason = "failed", str(exc)[:500]
            span.error = span.reason
            log.warning("Decision point %s: %s failed: %s", span.point, entry.key, span.reason)
        finally:
            span.latency_ms = _elapsed_ms(started)
            attempts.append(Attempt(entry.key, entry.rung, span.outcome, span.reason, span.latency_ms,
                                    span.cost_usd, span.span_id))
            self.emitter.emit(span)
        return None

    async def _run_code(self, span: DecisionSpan, code: Callable[[Any], Any], input_data: Any) -> _Answer:
        try:
            result = code(input_data)
            if inspect.isawaitable(result):
                result = await result
        except EscalationNeeded:
            raise
        except Exception as exc:
            raise _CodeFailed(_describe(exc)) from exc
        answer = _Answer(result.value, result.confidence) if isinstance(result, Verdict) else _Answer(result, 1.0)
        span.output = answer.value
        return answer

    async def _ask(self, span: DecisionSpan, entry: ModelEntry, prompt: Prompt, deadline_s: float) -> _Answer:
        wire = WIRES[entry.provider]
        body = wire.body(entry.model, prompt)
        span.input = body  # The exact request body, as sent.
        started = time.perf_counter()
        try:
            answer = await self._call("POST", wire.url(entry), entry, wire, deadline_s=deadline_s, body=body)
            try:
                completion = wire.read(answer)
            except (KeyError, IndexError, TypeError, AttributeError) as exc:
                raise ProviderError(f"unreadable answer ({_describe(exc)}): {str(answer)[:300]}") from exc
        except ProviderError as exc:
            if exc.status not in REQUEST_FAULTS:
                self.catalog.report_failure(entry, str(exc)[:500])
            raise
        self.catalog.report_success(entry, _elapsed_ms(started))
        span.output = completion.text
        span.prompt_tokens, span.completion_tokens = completion.prompt_tokens, completion.completion_tokens
        if completion.prompt_tokens is not None and completion.completion_tokens is not None:
            span.cost_usd = entry.cost_usd(completion.prompt_tokens, completion.completion_tokens)
        if completion.stop_reason not in wire.complete:
            raise EscalationNeeded(f"the answer is incomplete: stopped by {completion.stop_reason}")
        if prompt.parse is None:
            return _Answer(completion.text, None)
        try:
            value = prompt.parse(completion.text)
        except EscalationNeeded:
            raise
        except Exception as exc:
            raise EscalationNeeded(f"the answer does not parse: {_describe(exc)}") from exc
        return _Answer(value.value, value.confidence) if isinstance(value, Verdict) else _Answer(value, None)

    async def _call(self, method: str, url: str, entry: ModelEntry, wire: Wire, *, deadline_s: float,
                    body: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        auth = self._auth_for(entry, wire)
        try:
            async with asyncio.timeout(deadline_s):
                answer = await self._http.request(method, url, json=body, headers=wire.headers, auth=auth,
                                                  timeout=deadline_s)
        except (TimeoutError, httpx.TimeoutException):
            raise ProviderError(f"no answer within the {deadline_s} s deadline", uncertain=True) from None
        except httpx.HTTPError as exc:
            raise ProviderError(_describe(exc), uncertain=not isinstance(exc, NOT_SENT)) from None
        if answer.status_code != 200:
            raise ProviderError(f"HTTP {answer.status_code}: {answer.text[:500]}", answer.status_code)
        try:
            return answer.json()
        except ValueError:
            raise ProviderError(f"the answer is not JSON: {answer.text[:300]}") from None

    def _auth_for(self, entry: ModelEntry, wire: Wire) -> Optional[httpx.Auth]:
        if entry.api_key_env is None and entry.provider in self._auth:
            return self._auth[entry.provider]
        name = entry.api_key_env or wire.key_env
        if name is None:
            return None
        key = self._env.get(name)
        if not key:
            raise ProviderError(f"the environment holds no {name}")
        return HeaderAuth(wire.key_header, f"Bearer {key}" if wire.key_header == "Authorization" else key)

    def _accept(self, root: DecisionSpan, span: DecisionSpan, attempts: list[Attempt], answer: _Answer) -> Decision:
        root.outcome, root.error, root.output = "accepted", None, span.output
        root.rung, root.rung_kind, root.confidence = span.rung, span.rung_kind, span.confidence
        judgment = replace(span, name=f"judgment {span.point}", kind="EVALUATOR", span_id=new_span_id(),
                           parent_span_id=span.span_id, latency_ms=0.0, outcome=None, system=None, messages=(),
                           params=None, input=span.output, output=None, prompt_tokens=None, completion_tokens=None,
                           cost_usd=None)
        self._served[span.span_id] = _Served(judgment, escalated=len(attempts) > 1)
        while len(self._served) > self.max_judgeable:
            self._served.popitem(last=False)
        return Decision(value=answer.value, point=span.point, rung=span.rung, rung_kind=span.rung_kind,
                        provider=span.provider, model=span.model, confidence=answer.confidence,
                        policy_version=span.policy_version, trace_id=span.trace_id, span_id=span.span_id,
                        attempts=tuple(attempts))


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


def _describe(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:500]
