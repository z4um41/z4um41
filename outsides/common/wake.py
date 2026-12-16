"""Wake functions that an outside can read and edit, and the sensory loop that applies them.

An outside sees many reports and wakes its inside for few. `WakeRuleSet` is the function that decides: rules match a
report by keyword or field (Rung 0, no inference), and surprise measures how unlike recent reports it is.
`OutsideSensoryLoop` keeps the recent reports and returns a `WakeEvent` only when a report meets the rules.

The outside edits its own rules with `propose_change`. A change that can only make it quieter applies at once. Any
other change waits until someone other than its proposer confirms it.

Outcomes adjust how easily a rule fires, within what was approved: false alarms raise the surprise a rule needs, and
useful wakes lower it again, but never below the rule's approved `surprise_threshold`.

This module uses only the standard library, so an outside stays severable from the API.
"""
from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import asdict, dataclass, field, fields, is_dataclass, replace
from datetime import datetime, timezone
import json
import logging
import math
import re
from typing import Any, Awaitable, Callable, Iterable, Literal, Mapping, Optional, Sequence, Union
import uuid

log = logging.getLogger(__name__)

MatchOp = Literal["contains_any", "equals_any", "at_least", "at_most"]
MATCH_OPS: tuple[MatchOp, ...] = ("contains_any", "equals_any", "at_least", "at_most")
ChangeAction = Literal["add", "update", "remove"]
ChangeStatus = Literal["pending", "applied", "confirmed", "cancelled"]
WakeOutcomeKind = Literal["protective", "resource", "neutral", "false_alarm"]
OUTCOME_REWARD: dict[str, float] = {"protective": 1.0, "resource": 1.0, "neutral": 0.0, "false_alarm": -1.0}

BASE_STRENGTH = 0.5  # Where rules start. Above it is credit that absorbs later false alarms; below it is dampening.
REPORT_FIELDS = ("report_id", "text", "source", "kind")
WORD = re.compile(r"[^\W_]+")

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("The clock must return a datetime with a time zone")
    return moment.astimezone(timezone.utc).isoformat()


def _plain(value: Any) -> Any:
    """`value` as JSON types: dataclasses become dicts, and tuples become lists."""
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _require_fraction(name: str, value: Any) -> None:
    if not _is_number(value) or not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be a number from 0 to 1, got {value!r}")


# --- Reports and surprise --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Report:
    """One thing an outside saw. `report_id` is the source's stable id, so reading a report twice changes nothing."""

    report_id: str
    text: str = ""
    source: str = ""
    kind: str = ""
    fields: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.report_id, str) or not self.report_id:
            raise ValueError("Report.report_id must be a non-empty string")
        clash = set(self.fields) & set(REPORT_FIELDS)
        if clash:
            raise ValueError(f"Report.fields cannot reuse the names {sorted(clash)}")

    def value(self, name: str) -> Any:
        """The value a matcher sees: a report field, or a dotted path into `fields`. None if it is absent."""
        if name in REPORT_FIELDS:
            return getattr(self, name)
        found: Any = self.fields
        for part in name.split("."):
            if not isinstance(found, Mapping) or part not in found:
                return None
            found = found[part]
        return found


def _words(report: Report) -> frozenset[str]:
    """The words that surprise compares.

    A numeric field contributes its name and not its reading, or every new reading would look surprising. Use an
    `at_least` or `at_most` matcher for quantities.
    """
    parts = [report.text]

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            for name, item in value.items():
                parts.append(str(name))
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)
        elif not _is_number(value):
            parts.append(str(value))

    walk(report.fields)
    words = frozenset(WORD.findall(" ".join(parts).casefold()))
    return words or frozenset(WORD.findall(f"{report.source} {report.kind}".casefold()))


def _similarity(a: frozenset[str], b: frozenset[str]) -> float:
    """Cosine similarity of two word sets, from 0 to 1."""
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / math.sqrt(len(a) * len(b))


@dataclass(frozen=True)
class Observation:
    """A report in local memory. `nearest` names the remembered report it most resembled when it arrived."""

    sequence: int
    observed_at: str
    surprise: float
    nearest: Optional[str]
    report: Report


# --- Rules -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Matcher:
    """A test of one report value.

    - `contains_any`: the text contains one of these words or phrases, in any case, as whole words.
    - `equals_any`: the value equals one of these.
    - `at_least` and `at_most`: the number is within this bound.

    An absent value never matches.
    """

    field: str
    op: MatchOp
    value: Any

    def __post_init__(self) -> None:
        if not isinstance(self.field, str) or not self.field:
            raise ValueError("Matcher.field must be a non-empty string")
        if self.op not in MATCH_OPS:
            raise ValueError(f"Matcher.op must be one of {MATCH_OPS}, got {self.op!r}")
        if self.op in ("at_least", "at_most"):
            if not _is_number(self.value):
                raise ValueError(f"Matcher {self.op} needs a finite number, got {self.value!r}")
            return
        if not isinstance(self.value, (list, tuple)) or not self.value:
            raise ValueError(f"Matcher {self.op} needs a non-empty list, got {self.value!r}")
        allowed = str if self.op == "contains_any" else (str, int, float, bool)
        if not all(isinstance(item, allowed) and item != "" for item in self.value):
            raise ValueError(f"Matcher {self.op} cannot compare with {self.value!r}")
        object.__setattr__(self, "value", tuple(self.value))

    def matches(self, report: Report) -> bool:
        """Raises TypeError if the report holds a value that this test cannot read."""
        found = report.value(self.field)
        if found is None:
            return False
        if self.op == "equals_any":
            return not isinstance(found, (Mapping, list, tuple)) and found in self.value
        if self.op == "contains_any":
            if not isinstance(found, str):
                raise TypeError(f"{self.field} holds {type(found).__name__}, and contains_any reads text")
            return any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", found, re.IGNORECASE) for word in self.value)
        if not _is_number(found):
            raise TypeError(f"{self.field} holds {found!r}, and {self.op} reads numbers")
        return found >= self.value if self.op == "at_least" else found <= self.value

    def implies(self, other: "Matcher") -> bool:
        """Whether every report that matches this test is certain to match `other`."""
        if (self.field, self.op) != (other.field, other.op):
            return False
        if self.op == "at_least":
            return self.value >= other.value
        if self.op == "at_most":
            return self.value <= other.value
        if self.op == "contains_any":
            return {word.casefold() for word in self.value} <= {word.casefold() for word in other.value}
        return set(self.value) <= set(other.value)


def required_surprise(threshold: float, strength: float) -> float:
    """The surprise a match needs: `threshold` at `BASE_STRENGTH` or above, rising to 1 as strength falls to 0."""
    quieting = max(0.0, 1.0 - strength / BASE_STRENGTH)
    return threshold + (1.0 - threshold) * quieting


@dataclass(frozen=True)
class WakeRule:
    """Wake for a report that passes every matcher and is surprising enough.

    With `surprise_threshold` at 0, a match is enough. `strength` is what outcomes have taught: see
    `required_surprise`. `version` counts edits, and outcomes do not change it.
    """

    rule_id: str
    matchers: Sequence[Union[Matcher, Mapping[str, Any]]]
    description: str = ""
    surprise_threshold: float = 0.0
    strength: float = BASE_STRENGTH
    enabled: bool = True
    version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.rule_id, str) or not self.rule_id:
            raise ValueError("WakeRule.rule_id must be a non-empty string")
        matchers = tuple(m if isinstance(m, Matcher) else Matcher(**m) for m in self.matchers)
        if not matchers:
            raise ValueError(f"Wake rule {self.rule_id!r} needs a matcher; to wake for anything unusual, set the "
                             "rule set's surprise_threshold")
        object.__setattr__(self, "matchers", matchers)
        _require_fraction("WakeRule.surprise_threshold", self.surprise_threshold)
        _require_fraction("WakeRule.strength", self.strength)
        if not isinstance(self.enabled, bool):
            raise ValueError(f"WakeRule.enabled must be true or false, got {self.enabled!r}")

    @property
    def required_surprise(self) -> float:
        return required_surprise(self.surprise_threshold, self.strength)

    def matches(self, report: Report) -> bool:
        return all(matcher.matches(report) for matcher in self.matchers)


@dataclass(frozen=True)
class WakeSettings:
    """Settings for a whole rule set. The defaults are starting points, and none is measured.

    - `enabled`: whether this outside wakes its inside at all.
    - `cadence_s`: the least time between wakes. What arrives sooner is held for the next wake, not dropped.
    - `surprise_threshold`: wake for a report this surprising even if no rule fires. None turns this off.
    - `surprise_strength`: what outcomes have taught about wakes for surprise alone. It works like a rule's strength.
    - `feedback_rate`: how far one outcome with a score of 1 moves a strength.
    """

    enabled: bool = True
    cadence_s: float = 0.0
    surprise_threshold: Optional[float] = None
    surprise_strength: float = BASE_STRENGTH
    feedback_rate: float = 0.1

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError(f"WakeSettings.enabled must be true or false, got {self.enabled!r}")
        if not _is_number(self.cadence_s) or self.cadence_s < 0:
            raise ValueError(f"WakeSettings.cadence_s must be a number of seconds >= 0, got {self.cadence_s!r}")
        if self.surprise_threshold is not None:
            _require_fraction("WakeSettings.surprise_threshold", self.surprise_threshold)
        _require_fraction("WakeSettings.surprise_strength", self.surprise_strength)
        _require_fraction("WakeSettings.feedback_rate", self.feedback_rate)


@dataclass(frozen=True)
class Trigger:
    """Why one report wakes the inside. `rule_id` is None when surprise alone was enough."""

    report_id: str
    rule_id: Optional[str]
    rule_version: Optional[int]
    surprise: float
    required_surprise: float


@dataclass(frozen=True)
class RuleChange:
    """One edit to a rule set, and who decided it. `rule_id` is None for a change to the set's own settings.

    `widens` lists how the change could cause more wakes. It is empty for a change that applied at once.
    """

    change_id: str
    action: ChangeAction
    rule_id: Optional[str]
    changes: Mapping[str, Any]
    before: Optional[Mapping[str, Any]]
    after: Optional[Mapping[str, Any]]
    widens: Sequence[str]
    status: ChangeStatus
    reason: str
    proposed_by: str
    proposed_at: str
    decided_by: Optional[str] = None
    decided_at: Optional[str] = None


def _rule_widens(before: Optional[WakeRule], after: Optional[WakeRule]) -> list[str]:
    if after is None or not after.enabled:
        return []
    if before is None:
        return ["it adds a rule"]
    if not before.enabled:
        return ["it enables the rule"]
    reasons = []
    if not all(any(new.implies(old) for new in after.matchers) for old in before.matchers):
        reasons.append("its matchers can match reports that they did not match before")
    if after.surprise_threshold < before.surprise_threshold:
        reasons.append("it lowers surprise_threshold")
    if after.strength > before.strength:
        reasons.append("it raises strength")
    return reasons


def _settings_widen(before: WakeSettings, after: WakeSettings) -> list[str]:
    if not after.enabled:
        return []
    if not before.enabled:
        return ["it turns waking on"]
    reasons = []
    if after.cadence_s < before.cadence_s:
        reasons.append("it shortens cadence_s")
    old, new = (math.inf if s.surprise_threshold is None else s.surprise_threshold for s in (before, after))
    if new < old:
        reasons.append("it lowers surprise_threshold")
    if after.surprise_strength > before.surprise_strength:
        reasons.append("it raises surprise_strength")
    if after.feedback_rate != before.feedback_rate:
        reasons.append("it changes how fast outcomes quieten or restore rules")
    return reasons


def _definition(state: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
    """A rule or settings dict without what outcomes adjust, so that feedback does not make a proposal stale."""
    if state is None:
        return None
    return {name: value for name, value in state.items() if name not in ("strength", "surprise_strength")}


class WakeRuleSet:
    """An outside's wake function. `to_dict` gives JSON types, and `from_dict` reads them back.

    The rules you construct a set with are the ones you approve. Make every later edit through `propose_change`.
    """

    def __init__(self, rules: Iterable[Union[WakeRule, Mapping[str, Any]]] = (), *,
                 settings: Union[WakeSettings, Mapping[str, Any]] = WakeSettings(), version: int = 1,
                 changes: Iterable[Union[RuleChange, Mapping[str, Any]]] = (), clock: Clock = utc_now) -> None:
        self.settings = settings if isinstance(settings, WakeSettings) else WakeSettings(**settings)
        self.version = version
        self._rules: dict[str, WakeRule] = {}
        for item in rules:
            rule = item if isinstance(item, WakeRule) else WakeRule(**item)
            if rule.rule_id in self._rules:
                raise ValueError(f"The rule set lists {rule.rule_id!r} twice")
            self._rules[rule.rule_id] = rule
        loaded = (c if isinstance(c, RuleChange) else RuleChange(**c) for c in changes)
        self._changes: dict[str, RuleChange] = {change.change_id: change for change in loaded}
        self._clock = clock

    @property
    def rules(self) -> tuple[WakeRule, ...]:
        return tuple(self._rules.values())

    @property
    def changes(self) -> tuple[RuleChange, ...]:
        """Every change proposed to this set, oldest first, with who decided each one."""
        return tuple(self._changes.values())

    @property
    def pending(self) -> tuple[RuleChange, ...]:
        return tuple(change for change in self._changes.values() if change.status == "pending")

    def rule(self, rule_id: str) -> WakeRule:
        if rule_id not in self._rules:
            raise KeyError(f"The rule set has no rule {rule_id!r}")
        return self._rules[rule_id]

    def to_dict(self) -> dict[str, Any]:
        return _plain({"rules": self.rules, "settings": self.settings, "version": self.version,
                       "changes": self.changes})

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, clock: Clock = utc_now) -> "WakeRuleSet":
        return cls(**data, clock=clock)

    def triggers(self, report: Report, surprise: float) -> tuple[list[Trigger], list[str]]:
        """Why `report` should wake the inside, and any rule that could not read it.

        A rule that cannot read a report does not stop the others.
        """
        if not self.settings.enabled:
            return [], []
        fired, problems = [], []
        for rule in self._rules.values():
            if not rule.enabled:
                continue
            try:
                matched = rule.matches(report)
            except TypeError as exc:
                problems.append(f"Wake rule {rule.rule_id!r} cannot read report {report.report_id!r}: {exc}")
                continue
            if matched and surprise >= rule.required_surprise:
                fired.append(Trigger(report.report_id, rule.rule_id, rule.version, surprise, rule.required_surprise))
        if not fired and self.settings.surprise_threshold is not None:
            needed = required_surprise(self.settings.surprise_threshold, self.settings.surprise_strength)
            if surprise >= needed:
                fired.append(Trigger(report.report_id, None, None, surprise, needed))
        return fired, problems

    # Editing

    def propose_change(self, action: ChangeAction, *, proposed_by: str,
                       rule: Optional[Union[WakeRule, Mapping[str, Any]]] = None, rule_id: Optional[str] = None,
                       changes: Optional[Mapping[str, Any]] = None, reason: str = "") -> RuleChange:
        """Edit the set. The returned change is `applied` if it can only quieten the set, and `pending` otherwise.

        - `add` takes `rule`.
        - `remove` takes `rule_id`.
        - `update` takes `changes`, a mapping of new field values. With `rule_id` it edits that rule; without one it
          edits the set's settings.
        """
        if not proposed_by:
            raise ValueError("A change needs proposed_by")
        given = {name for name, value in (("rule", rule), ("rule_id", rule_id), ("changes", changes))
                 if value is not None}
        accepted = {"add": [{"rule"}], "remove": [{"rule_id"}], "update": [{"changes"}, {"changes", "rule_id"}]}
        if action not in accepted:
            raise ValueError(f"A change's action must be one of {sorted(accepted)}, got {action!r}")
        if given not in accepted[action]:
            raise ValueError(f"The action {action!r} does not take the arguments {sorted(given)}")
        if rule is not None:
            added = rule if isinstance(rule, WakeRule) else WakeRule(**rule)
            rule_id, changes = added.rule_id, _plain(added)

        before, after = self._preview(action, rule_id, changes or {})
        if action == "update" and before == replace(after, **self._kept_version(before)):
            raise ValueError("The change alters nothing")
        widens = (_settings_widen(before, after) if isinstance(before, WakeSettings) else _rule_widens(before, after))
        change = RuleChange(
            change_id=f"change-{uuid.uuid4().hex}", action=action, rule_id=rule_id, changes=_plain(changes or {}),
            before=_plain(before), after=_plain(after), widens=tuple(widens), status="pending", reason=reason,
            proposed_by=proposed_by, proposed_at=_iso(self._clock()))
        self._changes[change.change_id] = change
        return change if widens else self._apply(change, after, "applied", proposed_by)

    def confirm_change(self, change_id: str, *, decided_by: str) -> RuleChange:
        """Apply a pending change. Its proposer cannot confirm it."""
        change = self._decidable(change_id, decided_by)
        if decided_by == change.proposed_by:
            raise PermissionError(f"{decided_by} proposed this change, so someone else must confirm it")
        # A rule that appeared, went away or was edited since the proposal is not the one the approver was shown.
        current = self.settings if change.rule_id is None else self._rules.get(change.rule_id)
        if _definition(_plain(current)) != _definition(change.before):
            raise ValueError(f"What {change_id} changes was edited after the proposal; cancel it and propose again")
        _, after = self._preview(change.action, change.rule_id, change.changes)
        return self._apply(change, after, "confirmed", decided_by)

    def cancel_change(self, change_id: str, *, decided_by: str) -> RuleChange:
        """Drop a pending change. Its proposer can withdraw it."""
        return self._decide(self._decidable(change_id, decided_by), "cancelled", decided_by)

    def reinforce(self, rule_id: Optional[str], reward: float) -> Optional["StrengthChange"]:
        """Move a rule's strength by `reward`, or the strength of surprise alone if `rule_id` is None.

        Returns None if the rule is gone. Strength above `BASE_STRENGTH` never loosens a rule.
        """
        if rule_id is not None and rule_id not in self._rules:
            return None
        before = self.settings.surprise_strength if rule_id is None else self._rules[rule_id].strength
        after = round(min(1.0, max(0.0, before + self.settings.feedback_rate * reward)), 6)
        if rule_id is None:
            self.settings = replace(self.settings, surprise_strength=after)
        else:
            self._rules[rule_id] = replace(self._rules[rule_id], strength=after)
        return StrengthChange(rule_id, before, after)

    @staticmethod
    def _kept_version(state: Any) -> dict[str, int]:
        return {"version": state.version} if isinstance(state, WakeRule) else {}

    def _preview(self, action: ChangeAction, rule_id: Optional[str], changes: Mapping[str, Any]) -> tuple[Any, Any]:
        """What the change replaces, and what it puts there. None stands for no rule."""
        if action == "add":
            if rule_id in self._rules:
                raise ValueError(f"The rule set already has a rule {rule_id!r}")
            return None, WakeRule(**changes)
        if rule_id is None:
            before: Any = self.settings
            editable = {f.name for f in fields(WakeSettings)}
        else:
            before = self.rule(rule_id)
            editable = {f.name for f in fields(WakeRule)} - {"rule_id", "version"}
        if action == "remove":
            return before, None
        unknown = set(changes) - editable
        if unknown:
            raise ValueError(f"You cannot change {sorted(unknown)}; you can change {sorted(editable)}")
        version = {} if rule_id is None else {"version": before.version + 1}
        return before, replace(before, **changes, **version)

    def _decidable(self, change_id: str, decided_by: str) -> RuleChange:
        if not decided_by:
            raise ValueError("A decision needs decided_by")
        if change_id not in self._changes:
            raise KeyError(f"The rule set has no change {change_id!r}")
        change = self._changes[change_id]
        if change.status != "pending":
            raise ValueError(f"{change_id} is already {change.status}")
        return change

    def _decide(self, change: RuleChange, status: ChangeStatus, decided_by: str) -> RuleChange:
        decided = replace(change, status=status, decided_by=decided_by, decided_at=_iso(self._clock()))
        self._changes[change.change_id] = decided
        return decided

    def _apply(self, change: RuleChange, after: Any, status: ChangeStatus, decided_by: str) -> RuleChange:
        if change.rule_id is None:
            self.settings = after
        elif after is None:
            del self._rules[change.rule_id]
        else:
            self._rules[change.rule_id] = after
        self.version += 1
        return self._decide(change, status, decided_by)


# --- The sensory loop ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StrengthChange:
    rule_id: Optional[str]
    before: float
    after: float


@dataclass(frozen=True)
class WakeOutcome:
    """What a wake turned out to be worth. `missing_rules` names rules that were removed before the outcome came."""

    wake_id: str
    outcome: WakeOutcomeKind
    score: float
    reward: float
    recorded_at: str
    strengths: Sequence[StrengthChange]
    missing_rules: Sequence[str]


@dataclass(frozen=True)
class WakeCursor:
    """The last wake: when it was, and the last report it covered."""

    wake_id: str
    woke_at: datetime
    sequence: int


@dataclass(frozen=True)
class WakeEvent:
    """One wake. `observations` holds what arrived since the previous wake, and `triggers` says which of it mattered.

    `dropped_reports` counts reports that left the bounded memory before this wake. None of them met the rules.

    To post the wake into the pair room, pass `body()` and `transaction_id` to `ZaumOutsideClient.post_dialogue`. To
    queue it, pass `queue_item()` to the queue. Both carry the wake's id, so a retry does not wake the inside twice.
    """

    wake_id: str
    outside: str
    woke_at: str
    previous_wake_at: Optional[str]
    rules_version: int
    triggers: Sequence[Trigger]
    observations: Sequence[Observation]
    dropped_reports: int

    @property
    def transaction_id(self) -> str:
        return self.wake_id

    def to_dict(self) -> dict[str, Any]:
        return _plain(self)

    def body(self) -> str:
        """The wake as JSON text: each triggering report in full, and the ids of the other reports.

        The text has no size limit of its own. The room refuses an event that is over the homeserver's limit.
        """
        triggering = {trigger.report_id for trigger in self.triggers}
        wake = self.to_dict()
        seen = wake.pop("observations")
        wake["reports"] = [o for o in seen if o["report"]["report_id"] in triggering]
        wake["other_report_ids"] = [o["report"]["report_id"] for o in seen
                                    if o["report"]["report_id"] not in triggering]
        return json.dumps({"wake": wake}, ensure_ascii=False)

    def queue_item(self) -> dict[str, Any]:
        return {"source_key": self.wake_id, "kind": "wake", "payload": self.to_dict()}


class OutsideSensoryLoop:
    """One outside's recent reports, its last wake, and the decision to wake again.

    Call `observe` for each report and `evaluate` to learn whether to wake. `tick` does both and delivers the wake.
    To run it beside other watchers, register `functools.partial(loop.tick, read, emit)` with
    `IsolatedWatcherSupervisor`.

    - `memory_size`: how many recent reports to remember. Surprise compares with these.
    - `max_open_wakes`: how many wakes stay open to an outcome.

    The state lives in this process. A restart starts with empty memory, so the first report is fully surprising.
    """

    def __init__(self, outside: str, rules: WakeRuleSet, *, memory_size: int = 200, max_open_wakes: int = 1000,
                 clock: Clock = utc_now) -> None:
        if not outside:
            raise ValueError("OutsideSensoryLoop needs the outside's name")
        if memory_size < 1 or max_open_wakes < 1:
            raise ValueError("memory_size and max_open_wakes must be at least 1")
        self.outside, self.rules = outside, rules
        self.memory_size, self.max_open_wakes = memory_size, max_open_wakes
        self.last_wake: Optional[WakeCursor] = None
        self.unsent: Optional[WakeEvent] = None
        self.outcomes: deque[WakeOutcome] = deque(maxlen=max_open_wakes)
        self.problems: deque[str] = deque(maxlen=memory_size)
        self._memory: deque[tuple[Observation, frozenset[str]]] = deque()
        self._held: list[Observation] = []  # Reports that met the rules on arrival and have not been in a wake.
        self._open_wakes: OrderedDict[str, WakeEvent] = OrderedDict()
        self._sequence = 0
        self._dropped = 0
        self._clock = clock

    @property
    def memory(self) -> tuple[Observation, ...]:
        return tuple(observation for observation, _ in self._memory)

    @property
    def delta(self) -> tuple[Observation, ...]:
        """The remembered reports that arrived after the last wake."""
        covered = self.last_wake.sequence if self.last_wake else 0
        return tuple(observation for observation in self.memory if observation.sequence > covered)

    def snapshot(self) -> dict[str, Any]:
        """The loop's state, limits and rules as JSON types, for the outside to read."""
        last = self.last_wake
        return {
            "outside": self.outside,
            "limits": {name: {"value": getattr(self, name), "source": "set where the loop is constructed"}
                       for name in ("memory_size", "max_open_wakes")},
            "last_wake": last and {"wake_id": last.wake_id, "woke_at": _iso(last.woke_at), "sequence": last.sequence},
            "unsent_wake_id": self.unsent and self.unsent.wake_id,
            "delta_report_ids": [observation.report.report_id for observation in self.delta],
            "held_report_ids": [observation.report.report_id for observation in self._held],
            "dropped_reports": self._dropped,
            "wakes_awaiting_outcome": list(self._open_wakes),
            "outcomes": _plain(list(self.outcomes)),
            "problems": list(self.problems),
            "rules": self.rules.to_dict(),
        }

    def score(self, report: Report) -> tuple[float, Optional[str]]:
        """How unlike recent memory `report` is, from 0 to 1, and the id of the report it most resembles."""
        return self._score(_words(report))

    def observe(self, report: Union[Report, Mapping[str, Any]]) -> Optional[Observation]:
        """Remember a report and judge it by the current rules. Returns None if memory already holds it."""
        report = report if isinstance(report, Report) else Report(**report)
        if any(seen.report.report_id == report.report_id for seen, _ in self._memory):
            return None
        words = _words(report)
        surprise, nearest = self._score(words)
        self._sequence += 1
        observation = Observation(self._sequence, _iso(self._clock()), surprise, nearest, report)
        if len(self._memory) == self.memory_size:
            oldest, _ = self._memory.popleft()
            if oldest.sequence > (self.last_wake.sequence if self.last_wake else 0) and oldest not in self._held:
                self._dropped += 1
        self._memory.append((observation, words))
        fired, problems = self.rules.triggers(report, surprise)
        for problem in problems:
            log.warning(problem)
            self.problems.append(problem)
        if fired:
            self._held.append(observation)
        return observation

    def evaluate(self) -> Optional[WakeEvent]:
        """The wake that is due now, or None. A returned wake moves `last_wake`.

        Held reports are judged again, so a change that quietens the rules also applies to them.
        """
        held, triggers = [], []
        for observation in self._held:
            fired, _ = self.rules.triggers(observation.report, observation.surprise)
            if fired:
                held.append(observation)
                triggers.extend(fired)
        self._held = held
        if not triggers:
            return None
        now, last = self._clock(), self.last_wake
        if last and (now - last.woke_at).total_seconds() < self.rules.settings.cadence_s:
            return None

        covered = {observation.sequence: observation for observation in (*held, *self.delta)}
        event = WakeEvent(
            wake_id=f"wake-{uuid.uuid4().hex}", outside=self.outside, woke_at=_iso(now),
            previous_wake_at=_iso(last.woke_at) if last else None, rules_version=self.rules.version,
            triggers=tuple(triggers), observations=tuple(covered[sequence] for sequence in sorted(covered)),
            dropped_reports=self._dropped)
        self.last_wake = WakeCursor(event.wake_id, now, self._sequence)
        self._held, self._dropped = [], 0
        self._open_wakes[event.wake_id] = event
        while len(self._open_wakes) > self.max_open_wakes:
            self._open_wakes.popitem(last=False)
        return event

    async def tick(self, read: Callable[[], Awaitable[Iterable[Union[Report, Mapping[str, Any]]]]],
                   emit: Callable[[WakeEvent], Awaitable[Any]]) -> Optional[WakeEvent]:
        """Read reports, and deliver a wake if one is due. Returns the delivered wake.

        If `emit` fails, the error propagates and the next tick delivers the same wake before it reads anything.
        """
        if self.unsent is None:
            for report in await read():
                self.observe(report)
            self.unsent = self.evaluate()
        event = self.unsent
        if event is not None:
            await emit(event)
            self.unsent = None
        return event

    def record_outcome(self, wake_id: str, outcome: WakeOutcomeKind, score: float = 1.0) -> WakeOutcome:
        """Say what a wake turned out to be worth, once. `score` is how strongly the outcome holds, from 0 to 1.

        Each rule that caused the wake moves by the same reward: up for `protective` and `resource`, and down for
        `false_alarm`.
        """
        if outcome not in OUTCOME_REWARD:
            raise ValueError(f"An outcome must be one of {sorted(OUTCOME_REWARD)}, got {outcome!r}")
        _require_fraction("An outcome's score", score)
        if wake_id not in self._open_wakes:
            raise KeyError(f"Wake {wake_id!r} is not awaiting an outcome")
        event = self._open_wakes.pop(wake_id)
        reward = OUTCOME_REWARD[outcome] * score
        strengths, missing = [], []
        for rule_id in dict.fromkeys(trigger.rule_id for trigger in event.triggers):
            change = self.rules.reinforce(rule_id, reward)
            if change is None:
                missing.append(str(rule_id))
            else:
                strengths.append(change)
        recorded = WakeOutcome(wake_id, outcome, score, reward, _iso(self._clock()), tuple(strengths), tuple(missing))
        self.outcomes.append(recorded)
        return recorded

    def _score(self, words: frozenset[str]) -> tuple[float, Optional[str]]:
        best, nearest = 0.0, None
        for observation, seen in self._memory:
            similarity = _similarity(words, seen)
            if similarity > 0.0 and similarity >= best:  # On a tie, the most recent report explains the score.
                best, nearest = similarity, observation.report.report_id
        return round(1.0 - best, 6), nearest
