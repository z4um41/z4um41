"""Judge decision points from the local trace file: what they cost, how often they surprise, and how they turned out.

`TraceJudgeCycle` reads the JSONL file that `apis.model.otel` writes, so it needs no trace server. Each `run` gives
every decision point one verdict:

- `snap_down`: decisions cost a lot and keep giving the same answer. The cycle records good judgments, which lower the
  point's policy through `DecisionAdapter.record_judgment`, and proposes a Rung 0 table for inputs that repeat.
- `protect`: a surprising decision turned out well. The cycle leaves the policy alone.
- `review`: decisions turned out badly. The cycle records poor judgments where a higher rung can take over, and
  otherwise asks for a review.
- `observe` and `insufficient_evidence`: nothing to do yet.

Each line of the trace file is a complete OTLP request. To keep the local file and also send spans to a collector such
as Arize Phoenix, give the adapter a `LocalTraceEmitter` with an endpoint.

A low-surprise decision is consistent, which is not proof that it is right. Record outcomes, because one poor outcome
stops a point from snapping down.

Reports quote inputs and outputs. Send them only where the traces themselves are allowed to go.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
import re
import time
from typing import Any, Callable, Iterator, Literal, Mapping, Optional, Sequence

from apis.model.decision import DecisionAdapter
from apis.model.dial import EscalationNeeded
from apis.model.otel import DecisionSpan, SpanEmitter, _text, export_request, jsonl_sink, new_span_id

log = logging.getLogger(__name__)

Outcome = Literal["protective", "resource", "neutral", "false_alarm"]
Verdict = Literal["snap_down", "protect", "review", "observe", "insufficient_evidence"]
ActionKind = Literal["snap_down", "record_judgment", "recommend_snap_down", "propose_rung0", "protect", "dampen",
                     "escalate_for_review"]
OUTCOME_REWARD: dict[str, float] = {"protective": 1.0, "resource": 1.0, "neutral": 0.0, "false_alarm": -1.0}
WORD = re.compile(r"[^\W_]+")


class TraceFileError(ValueError):
    """The trace file holds a line that is not an export request."""


class LocalTraceEmitter(SpanEmitter):
    """Append every span to a local JSONL file and, if you give an endpoint, also send it there over OTLP.

    It takes the same options as `SpanEmitter`, except `sink`.
    """

    def __init__(self, path: str | Path, endpoint: Optional[str] = None, **options: Any) -> None:
        super().__init__(endpoint, **options)
        self._local = jsonl_sink(path)

    def emit(self, span: DecisionSpan) -> None:
        """Export `span`. Never raises."""
        try:
            self._local(export_request(span, self.service_name))
        except Exception as exc:
            self._failed(exc)
        super().emit(span)


# --- What the cycle reports ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class JudgeSettings:
    """Thresholds for a verdict. The defaults are starting points, and none is measured.

    - `window`: how many of a point's most recent decisions to read.
    - `min_decisions`: how many decisions under the current policy a point needs before it can snap down.
    - `high_cost_usd`: the mean cost of a decision, in US dollars, at or above which it is worth making cheaper.
    - `low_surprise`: the mean surprise at or below which a point keeps giving the same answers.
    - `high_surprise`: the surprise at or above which one decision counts as surprising.
    - `min_repeats`: how often an input must repeat, always with the same answer, to enter a Rung 0 table.
    """

    window: int = 200
    min_decisions: int = 5
    high_cost_usd: float = 0.001
    low_surprise: float = 0.2
    high_surprise: float = 0.5
    min_repeats: int = 3

    def __post_init__(self) -> None:
        if self.min_decisions < 2 or self.min_repeats < 2:
            raise ValueError("min_decisions and min_repeats must be at least 2, or nothing has repeated")
        if self.window < self.min_decisions:
            raise ValueError("window must be at least min_decisions")
        if not 0.0 <= self.low_surprise < self.high_surprise <= 1.0:
            raise ValueError("The surprise thresholds must satisfy 0 <= low_surprise < high_surprise <= 1")
        if not math.isfinite(self.high_cost_usd) or self.high_cost_usd <= 0:
            raise ValueError("high_cost_usd must be a positive number")


@dataclass(frozen=True)
class PointMetrics:
    """A point's decisions under its current policy.

    Costs cover only decisions whose cost is known, and `unpriced` counts the others. `mean_surprise` leaves out the
    first decision in the window, which has nothing to compare with. A mean is None when nothing supports it.
    """

    policy_version: str
    decisions: int
    failures: int
    unpriced: int
    total_cost_usd: float
    mean_cost_usd: Optional[float]
    mean_surprise: Optional[float]
    mean_input_novelty: Optional[float]
    decisions_by_rung: Mapping[int, int]


@dataclass(frozen=True)
class RewardSignal:
    """A surprising decision whose outcome is known, worth keeping in memory."""

    point: str
    trace_id: str
    span_id: str
    outcome: str
    reward: float
    surprise: float
    input: Optional[str]
    output: Optional[str]


@dataclass(frozen=True)
class RewardSummary:
    """A point's outcomes over the whole trace file, with the surprising ones from the window in `signals`."""

    outcomes: Mapping[str, int]
    total_reward: float
    mean_reward: Optional[float]
    signals: Sequence[RewardSignal]


@dataclass(frozen=True)
class Rung0Candidate:
    """A proposed lookup table from exact inputs to answers. Review it, then pass `as_function()` to `decide`.

    `coverage` is the share of the point's recent decisions that the table would have answered. `constant_answer` is
    set when every recent decision gave the same answer, which suggests a simpler rule than a table.
    """

    point: str
    answers: Mapping[str, str]
    coverage: float
    constant_answer: Optional[str]

    def as_function(self, parse: Optional[Callable[[str], Any]] = None) -> Callable[[Any], Any]:
        """A `deterministic_fn` that answers known inputs and escalates the rest.

        The table holds the model's text. If the point's prompt has a `parse`, pass the same one here.
        """
        answers = dict(self.answers)

        def rung0_table(input_data: Any) -> Any:
            key = _text(input_data)
            if key not in answers:
                raise EscalationNeeded("the Rung 0 table does not hold this input")
            return answers[key] if parse is None else parse(answers[key])

        return rung0_table


@dataclass(frozen=True)
class JudgeAction:
    """What the cycle did or asks for. `span_ids` names the decisions that it judged."""

    kind: ActionKind
    reason: str
    span_ids: Sequence[str] = ()


@dataclass(frozen=True)
class PointReport:
    point: str
    verdict: Verdict
    reason: str
    metrics: PointMetrics
    reward: RewardSummary
    actions: Sequence[JudgeAction] = ()
    rung0_candidate: Optional[Rung0Candidate] = None


@dataclass(frozen=True)
class JudgeReport:
    """One run of the cycle.

    `ignored_spans` counts spans with no decision point. `incomplete_tail` is true when the last line was still being
    written; the next run reads it.
    """

    judged_at: str
    trace_path: str
    settings: JudgeSettings
    spans_read: int
    ignored_spans: int
    incomplete_tail: bool
    points: Sequence[PointReport]

    def point(self, name: str) -> PointReport:
        for report in self.points:
            if report.point == name:
                return report
        raise KeyError(f"The trace file has no decision at point {name!r}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --- Reading the trace file ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Span:
    trace_id: str
    span_id: str
    parent_span_id: Optional[str]
    start_ns: int
    attributes: Mapping[str, Any]


@dataclass
class _Trace:
    """One decision. `span_id` is the accepted attempt, which is what `Decision.span_id` holds."""

    trace_id: str
    span_id: Optional[str]
    policy_version: str
    rung: Optional[int]
    input: Optional[str]
    output: Optional[str]
    cost_usd: Optional[float]
    outcome: Optional[str] = None
    reward: Optional[float] = None
    judgments: list[float] = field(default_factory=list)
    surprise: Optional[float] = None
    input_novelty: Optional[float] = None

    @property
    def accepted(self) -> bool:
        return self.span_id is not None

    @property
    def poor(self) -> bool:
        """Whether it turned out badly, by its outcome or, without one, by a judgment."""
        if self.reward is not None:
            return self.reward < 0
        return any(score < 0.5 for score in self.judgments)


@dataclass
class _Tally:
    outcomes: Counter = field(default_factory=Counter)
    total_reward: float = 0.0


def _decode(value: Mapping[str, Any]) -> Any:
    (kind, raw), = value.items()
    return int(raw) if kind == "intValue" else raw


class _Reader:
    """The spans of one trace file, in the order they were written."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.spans_read = 0
        self.incomplete_tail = False

    def __iter__(self) -> Iterator[_Span]:
        with open(self.path, encoding="utf-8") as file:
            for number, line in enumerate(file, 1):
                if not line.endswith("\n"):
                    self.incomplete_tail = True  # The writer ends every line, so it is still writing this one.
                    return
                try:
                    spans = [_Span(span["traceId"], span["spanId"], span.get("parentSpanId"),
                                   int(span["startTimeUnixNano"]),
                                   {a["key"]: _decode(a["value"]) for a in span["attributes"]})
                             for resource in json.loads(line)["resourceSpans"]
                             for scope in resource["scopeSpans"] for span in scope["spans"]]
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    raise TraceFileError(f"{self.path}, line {number}: not an OTLP export request "
                                         f"({type(exc).__name__}: {exc})") from exc
                self.spans_read += len(spans)
                yield from spans


def _trace(root: _Span, attempts: Sequence[_Span]) -> _Trace:
    """One decision from its root span and its attempts."""
    accepted = next((a for a in attempts if a.attributes.get("decision.outcome") == "accepted"), None)
    costs = [a.attributes["cost_usd"] for a in attempts if "cost_usd" in a.attributes]
    unpriced = any("output.value" in a.attributes and "cost_usd" not in a.attributes for a in attempts)
    found = root.attributes
    return _Trace(
        trace_id=root.trace_id, span_id=accepted.span_id if accepted else None,
        policy_version=found["decision.policy_version"], rung=found.get("decision.rung"),
        input=found.get("input.value"), output=found.get("output.value") if accepted else None,
        cost_usd=None if unpriced else float(sum(costs)))


# --- Surprise --------------------------------------------------------------------------------------------------


def _words(text: Optional[str]) -> frozenset[str]:
    return frozenset(WORD.findall((text or "").casefold()))


def _answer_features(output: Optional[str]) -> frozenset[str]:
    """What to compare of an answer: the leaves of a JSON answer, or the words of any other.

    In a `{"value": ..., "confidence": ...}` answer only the value counts. Otherwise two opposite verdicts would look
    alike because they share the same keys, and equal verdicts would differ by their confidence.
    """
    if output is None:
        return frozenset()
    try:
        answer = json.loads(output)
    except ValueError:
        return _words(output) or frozenset({output})
    if isinstance(answer, dict) and "value" in answer:
        answer = answer["value"]
    leaves: set[str] = set()

    def walk(path: str, value: Any) -> None:
        if isinstance(value, (dict, list)) and value:
            for name, item in (value.items() if isinstance(value, dict) else enumerate(value)):
                walk(f"{path}/{name}", item)
        else:
            leaves.add(f"{path}={json.dumps(value, ensure_ascii=False)}")

    walk("", answer)
    return frozenset(leaves)


def _distance(a: frozenset[str], b: frozenset[str]) -> float:
    """Cosine distance between two sets of features, from 0 to 1."""
    if a == b:
        return 0.0
    if not a or not b:
        return 1.0
    return 1.0 - len(a & b) / math.sqrt(len(a) * len(b))


def _score_surprise(traces: Sequence[_Trace]) -> None:
    """Compare each decision with the earlier one whose input is most alike.

    Input novelty is how far apart the inputs are. Surprise is how far apart the answers are: how badly the earlier
    decision would have predicted this one. A new input with the usual answer is therefore novel, but not surprising.
    """
    earlier: list[tuple[frozenset[str], frozenset[str]]] = []
    for trace in traces:
        asked, answered = _words(trace.input), _answer_features(trace.output)
        if earlier:
            # On a tie, the most recent decision is the better predictor.
            distance, _, predicted = min(((_distance(asked, a), -i, b) for i, (a, b) in enumerate(earlier)),
                                         key=lambda candidate: candidate[:2])
            trace.input_novelty, trace.surprise = round(distance, 6), round(_distance(answered, predicted), 6)
        earlier.append((asked, answered))


def _mean(values: Sequence[float]) -> Optional[float]:
    return round(sum(values) / len(values), 9) if values else None


# --- The cycle -------------------------------------------------------------------------------------------------


class TraceJudgeCycle:
    """Judge every decision point in a trace file. Call `run` as often as you want verdicts.

    Give it the `adapter` that made the decisions to let verdicts move its policies. Without one, or for decisions
    that the adapter no longer holds open, the cycle only recommends.
    """

    def __init__(self, trace_path: str | Path, *, adapter: Optional[DecisionAdapter] = None,
                 settings: JudgeSettings = JudgeSettings()) -> None:
        self.trace_path, self.adapter, self.settings = Path(trace_path), adapter, settings

    def record_outcome(self, span_id: str, outcome: Outcome, score: float = 1.0, *, reason: Optional[str] = None
                       ) -> DecisionSpan:
        """Say how a decision turned out, once. Pass `Decision.span_id`; the decision can be from an earlier process.

        `score` is how strongly the outcome holds, from 0 to 1. The outcome joins the decision's trace as an evaluator
        span, whose score runs from 0 (bad) through 0.5 (neutral) to 1 (good). It also goes to the adapter's
        collector, if it has one. Unlike a judgment, an outcome does not itself move the policy.
        """
        if outcome not in OUTCOME_REWARD:
            raise ValueError(f"An outcome must be one of {sorted(OUTCOME_REWARD)}, got {outcome!r}")
        if isinstance(score, bool) or not 0.0 <= score <= 1.0:
            raise ValueError(f"An outcome's score must be a number from 0 to 1, got {score!r}")
        decided: Optional[_Span] = None
        for span in _Reader(self.trace_path):
            if span.span_id == span_id and span.attributes.get("decision.outcome") == "accepted":
                decided = span
            elif span.parent_span_id == span_id and span.attributes.get("decision.outcome") in OUTCOME_REWARD:
                raise ValueError(f"Decision {span_id} already has the outcome "
                                 f"{span.attributes['decision.outcome']!r}")
        if decided is None or decided.attributes["openinference.span.kind"] == "CHAIN":
            raise KeyError(f"{self.trace_path} has no accepted decision with span {span_id!r}")
        found = decided.attributes
        evaluation = DecisionSpan(
            name=f"outcome {found['decision.point']}", kind="EVALUATOR", point=found["decision.point"],
            policy_version=found["decision.policy_version"], trace_id=decided.trace_id, span_id=new_span_id(),
            parent_span_id=span_id, start_ns=time.time_ns(), rung=found.get("decision.rung"),
            rung_kind=found.get("decision.rung_kind"), outcome=outcome, reason=reason,
            score=(1.0 + OUTCOME_REWARD[outcome] * score) / 2)
        emitter = self.adapter.emitter if self.adapter else None
        service = {"service_name": emitter.service_name} if emitter else {"service_name": "trace-judge"}
        jsonl_sink(self.trace_path)(export_request(evaluation, **service))  # Not best-effort: a lost outcome misleads.
        if emitter and emitter.endpoint:
            emitter.emit(evaluation)  # A LocalTraceEmitter writes it to the file again; `_read` counts it once.
        return evaluation

    async def run(self) -> JudgeReport:
        """Read the trace file, judge each point, and act on the verdicts."""
        reader = _Reader(self.trace_path)
        windows, tallies, ignored = self._read(reader)
        points = [await self._judge(point, list(windows[point]), tallies[point]) for point in sorted(windows)]
        return JudgeReport(
            judged_at=datetime.now(timezone.utc).isoformat(), trace_path=str(self.trace_path), settings=self.settings,
            spans_read=reader.spans_read, ignored_spans=ignored, incomplete_tail=reader.incomplete_tail,
            points=tuple(points))

    def _read(self, reader: _Reader) -> tuple[dict[str, deque[_Trace]], dict[str, _Tally], int]:
        """Each point's recent decisions, its outcomes over the whole file, and how many spans were not decisions."""
        windows: dict[str, deque[_Trace]] = defaultdict(deque)
        tallies: dict[str, _Tally] = defaultdict(_Tally)
        attempts: dict[str, list[_Span]] = defaultdict(list)
        by_span: dict[str, _Trace] = {}
        evaluations: set[str] = set()
        ignored = 0
        for span in reader:
            found = span.attributes
            point, kind = found.get("decision.point"), found.get("openinference.span.kind")
            if point is None:
                ignored += 1
            elif kind == "CHAIN":  # The adapter writes a decision's root after its attempts.
                trace, window = _trace(span, attempts.pop(span.trace_id, ())), windows[point]
                window.append(trace)
                if trace.span_id:
                    by_span[trace.span_id] = trace
                if len(window) > self.settings.window:
                    by_span.pop(window.popleft().span_id or "", None)
            elif kind != "EVALUATOR":
                attempts[span.trace_id].append(span)
            elif span.span_id not in evaluations:
                evaluations.add(span.span_id)
                self._evaluate(span, by_span.get(span.parent_span_id or ""), tallies[point])
        return windows, tallies, ignored

    @staticmethod
    def _evaluate(span: _Span, trace: Optional[_Trace], tally: _Tally) -> None:
        outcome, score = span.attributes.get("decision.outcome"), span.attributes.get("decision.judgment.score")
        if outcome in OUTCOME_REWARD and score is not None:
            reward = 2 * score - 1
            tally.outcomes[outcome] += 1
            tally.total_reward += reward
            if trace:
                trace.outcome, trace.reward = outcome, reward
        elif trace and score is not None:
            trace.judgments.append(score)

    async def _judge(self, point: str, window: list[_Trace], tally: _Tally) -> PointReport:
        settings = self.settings
        accepted = [trace for trace in window if trace.accepted]
        _score_surprise(accepted)
        # After a policy moves, older decisions say nothing about what it does now.
        policy = self.adapter.policies.get(point) if self.adapter else None
        version = policy.label if policy else window[-1].policy_version
        current = [trace for trace in window if trace.policy_version == version]
        answered = [trace for trace in current if trace.accepted]
        priced = [trace.cost_usd for trace in current if trace.cost_usd is not None]
        compared = [trace for trace in answered if trace.surprise is not None]
        metrics = PointMetrics(
            policy_version=version, decisions=len(current), failures=len(current) - len(answered),
            unpriced=len(current) - len(priced), total_cost_usd=sum(priced), mean_cost_usd=_mean(priced),
            mean_surprise=_mean([trace.surprise for trace in compared]),
            mean_input_novelty=_mean([trace.input_novelty for trace in compared]),
            decisions_by_rung=dict(Counter(trace.rung for trace in answered)))

        signals = tuple(
            RewardSignal(point, trace.trace_id, trace.span_id, trace.outcome, trace.reward, trace.surprise,
                         trace.input, trace.output)
            for trace in accepted
            if trace.reward and trace.surprise is not None and trace.surprise >= settings.high_surprise)
        count = sum(tally.outcomes.values())
        reward = RewardSummary(dict(tally.outcomes), tally.total_reward,
                               tally.total_reward / count if count else None, signals)

        def report(verdict: Verdict, reason: str, *actions: JudgeAction,
                   candidate: Optional[Rung0Candidate] = None) -> PointReport:
            return PointReport(point, verdict, reason, metrics, reward, actions, candidate)

        poor = [trace for trace in answered if trace.poor]
        rewards = sum(trace.reward or 0.0 for trace in answered)
        if poor and rewards <= 0:
            surprising = sum(1 for trace in poor if (trace.surprise or 0.0) >= settings.high_surprise)
            reason = f"{len(poor)} of {len(answered)} decisions turned out badly, {surprising} of them surprising"
            return report("review", reason, *await self._dampen(point, poor, reason))
        good = [signal for signal in signals if signal.reward > 0]
        if good:
            reason = f"{len(good)} surprising decisions turned out well, so the point keeps its current rungs"
            return report("protect", reason, JudgeAction("protect", reason, tuple(s.span_id for s in good)))
        if len(answered) < settings.min_decisions:
            return report("insufficient_evidence", f"policy {version} has {len(answered)} answered decisions; a verdict "
                                                   f"needs {settings.min_decisions}")
        if poor:
            return report("observe", f"outcomes are mixed: {len(poor)} of {len(answered)} decisions turned out badly")
        cost, surprise = metrics.mean_cost_usd, metrics.mean_surprise
        if cost is None:
            return report("observe", "no decision reported its cost")
        if cost < settings.high_cost_usd or surprise is None or surprise > settings.low_surprise:
            return report("observe", f"a mean cost of ${cost:.6f} and a mean surprise of {surprise} do not call for a "
                                     "cheaper rung")
        reason = f"a mean cost of ${cost:.6f} buys a mean surprise of only {surprise}"
        candidate = self._rung0_candidate(point, answered)
        actions = [await self._snap_down(point, answered, 1.0 - surprise, reason)]
        if candidate:
            actions.append(JudgeAction("propose_rung0", f"a table of {len(candidate.answers)} inputs would have "
                                                        f"answered {candidate.coverage:.0%} of recent decisions"))
        return report("snap_down", reason, *actions, candidate=candidate)

    async def _snap_down(self, point: str, answered: Sequence[_Trace], score: float, reason: str) -> JudgeAction:
        """Lower the point's policy by at most one rung, using its consistency as the score."""
        adapter = self.adapter
        if adapter is None:
            return JudgeAction("recommend_snap_down", f"{reason}; no adapter is connected")
        policy = adapter.policy(point)
        score = round(score, 6)
        if score < adapter.sufficient_score:  # The adapter would take this score as a reason to move up.
            return JudgeAction("recommend_snap_down", f"{reason}; the score {score} is below the adapter's "
                                                      f"sufficient_score of {adapter.sufficient_score}")
        lowest = 0 if policy.allow_deterministic else 1
        if all(rung in policy.insufficient for rung in range(lowest, policy.floor)):
            return JudgeAction("recommend_snap_down", f"{reason}; the policy already allows every sufficient cheaper "
                                                      "rung, so add a cheaper model or a Rung 0 function")
        floor, version = policy.floor, policy.version
        judged = await self._record([trace for trace in answered if not trace.judgments], score,
                                    until=lambda: policy.version != version)
        if policy.floor < floor:
            return JudgeAction("snap_down", f"{reason}; the floor moved from rung {floor} to rung {policy.floor}",
                               judged)
        if judged:
            return JudgeAction("record_judgment", f"{reason}; recorded {len(judged)} good judgments, and the policy "
                                                  "has not moved down", judged)
        return JudgeAction("recommend_snap_down", f"{reason}; the adapter holds none of these decisions open")

    async def _dampen(self, point: str, poor: Sequence[_Trace], reason: str) -> list[JudgeAction]:
        """Record poor judgments for decisions that a higher rung could take over, and escalate the rest."""
        judged, stuck = [], []
        for trace in poor:
            if trace.judgments:
                continue
            if not self._has_higher_rung(point, trace):
                stuck.append(trace.span_id)
                continue
            judged += await self._record([trace], (1.0 + (trace.reward or 0.0)) / 2) or ()
        actions = []
        if judged:
            actions.append(JudgeAction("dampen", f"{reason}; recorded {len(judged)} poor judgments", tuple(judged)))
        if stuck or not judged:
            why = "no higher rung can take over" if stuck else "there is no open decision left to judge"
            actions.append(JudgeAction("escalate_for_review", f"{reason}; {why}",
                                       tuple(stuck) or tuple(trace.span_id for trace in poor)))
        return actions

    def _has_higher_rung(self, point: str, trace: _Trace) -> bool:
        """Whether a model sits above the rung that answered.

        Poor judgments exclude a rung. If nothing sat above it, the point would be left with nothing to answer it.
        """
        if self.adapter is None or trace.rung is None:
            return False
        allowed = self.adapter.policy(point).rungs
        return any(entry.rung > trace.rung and entry.rung in allowed for entry in self.adapter.catalog.entries)

    async def _record(self, traces: Sequence[_Trace], score: float,
                      until: Callable[[], bool] = lambda: False) -> tuple[str, ...]:
        """Judge the decisions that the adapter still holds open, stopping once `until` is true."""
        judged = []
        for trace in traces:
            if until():
                break
            try:
                await self.adapter.record_judgment(trace.span_id, score)
            except KeyError:
                log.info("Decision %s is no longer open to judgment", trace.span_id)
                continue
            judged.append(trace.span_id)
        return tuple(judged)

    def _rung0_candidate(self, point: str, answered: Sequence[_Trace]) -> Optional[Rung0Candidate]:
        """A table of the inputs that repeated with one answer, or None if no input did."""
        by_input: dict[str, list[_Trace]] = defaultdict(list)
        for trace in answered:
            if trace.input is not None and trace.output is not None:
                by_input[trace.input].append(trace)
        stable = {asked: traces for asked, traces in by_input.items() if len(traces) >= self.settings.min_repeats
                  and len({_answer_features(trace.output) for trace in traces}) == 1}
        if not stable:
            return None
        constant = len({_answer_features(trace.output) for trace in answered}) == 1
        return Rung0Candidate(
            point=point, answers={asked: traces[-1].output for asked, traces in stable.items()},
            coverage=sum(map(len, stable.values())) / len(answered),
            constant_answer=answered[-1].output if constant else None)
