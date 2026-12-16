"""Wake rules, the outside sensory loop, and the local trace judge cycle.

The judge tests read real JSONL spans: a `DecisionAdapter` writes them through `apis.model.otel`, over a mock transport.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from functools import partial
import json
import re

import httpx
import pytest

from apis.model import judge
from apis.model.decision import DecisionAdapter, ModelDoctorCatalog, ModelEntry, PointPolicy
from apis.model.judge import JudgeSettings, LocalTraceEmitter, TraceFileError, TraceJudgeCycle
from apis.model.otel import SpanEmitter
from outsides.common import wake
from outsides.common.wake import Matcher, OutsideSensoryLoop, Report, WakeRule, WakeRuleSet, WakeSettings
from outsides.common.watchers import IsolatedWatcherSupervisor

# --- Wake rules ------------------------------------------------------------------------------------------------

LEAK = {"rule_id": "leak", "matchers": [{"field": "text", "op": "contains_any", "value": ["leak", "flood"]}]}
HOT = {"rule_id": "hot", "matchers": [{"field": "reading.celsius", "op": "at_least", "value": 80}]}


class Clock:
    def __init__(self):
        self.now = datetime(2030, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def report(report_id, text="", **fields) -> Report:
    return Report(report_id, text, fields=fields)


def sensory(rules=(LEAK,), *, clock=None, memory_size=200, max_open_wakes=1000, **settings) -> OutsideSensoryLoop:
    clock = clock or Clock()
    return OutsideSensoryLoop("pump-room", WakeRuleSet(rules, settings=WakeSettings(**settings), clock=clock),
                              memory_size=memory_size, max_open_wakes=max_open_wakes, clock=clock)


def see(loop, *reports):
    for item in reports:
        loop.observe(item)
    return loop.evaluate()


@pytest.mark.parametrize("matcher,matching,other", [
    (("text", "contains_any", ["leak"]), report("a", "A LEAK, at last"), report("b", "a leaky excuse")),
    (("source", "equals_any", ["door"]), Report("a", source="door"), Report("b", source="doorbell")),
    (("reading.celsius", "at_least", 80), report("a", reading={"celsius": 80}), report("b", reading={"celsius": 79})),
    (("level", "at_most", 2), report("a", level=1.5), report("b", level=3)),
    (("level", "at_most", 2), report("a", level=2), report("b", "no level at all")),
])
def test_matchers_read_text_fields_and_numbers(matcher, matching, other):
    assert Matcher(*matcher).matches(matching)
    assert not Matcher(*matcher).matches(other)


@pytest.mark.parametrize("build", [
    lambda: Matcher("text", "sounds_like", ["leak"]),
    lambda: Matcher("text", "contains_any", "leak"),
    lambda: Matcher("level", "at_least", "80"),
    lambda: WakeRule("empty", []),
    lambda: WakeRule("rule", LEAK["matchers"], surprise_threshold=1.5),
    lambda: WakeSettings(cadence_s=-1),
    lambda: WakeRuleSet([LEAK, LEAK]),
    lambda: Report("a", fields={"text": "hidden"}),
])
def test_invalid_rules_are_refused(build):
    with pytest.raises(ValueError):
        build()


def test_a_rule_set_survives_json_with_its_pending_changes_and_decisions():
    rules = WakeRuleSet([LEAK], settings=WakeSettings(cadence_s=60, surprise_threshold=0.9))
    rules.propose_change("add", rule=HOT, proposed_by="outside", reason="the boiler overheated")
    rules.propose_change("update", rule_id="leak", changes={"surprise_threshold": 0.2}, proposed_by="outside")

    loaded = WakeRuleSet.from_dict(json.loads(json.dumps(rules.to_dict())))

    assert loaded.to_dict() == rules.to_dict()
    assert loaded.rules == rules.rules
    loaded.confirm_change(loaded.pending[0].change_id, decided_by="person")
    assert [rule.rule_id for rule in loaded.rules] == ["leak", "hot"]


# --- Editing and approval --------------------------------------------------------------------------------------

@pytest.mark.parametrize("arguments", [
    dict(action="add", rule=HOT),
    dict(action="update", rule_id="leak", changes={"matchers": [
        {"field": "text", "op": "contains_any", "value": ["leak", "flood", "drip"]}]}),
    dict(action="update", rule_id="leak", changes={"matchers": HOT["matchers"]}),
    dict(action="update", rule_id="leak", changes={"surprise_threshold": 0.1}),
    dict(action="update", rule_id="leak", changes={"strength": 0.9}),
    dict(action="update", rule_id="off", changes={"enabled": True}),
    dict(action="update", changes={"cadence_s": 30}),
    dict(action="update", changes={"surprise_threshold": 0.5}),
    dict(action="update", changes={"feedback_rate": 0.0}),
    # A change that tightens one thing and widens another still widens.
    dict(action="update", changes={"cadence_s": 600, "surprise_threshold": 0.5}),
])
def test_a_widening_change_waits_for_someone_else_to_confirm_it(arguments):
    rules = WakeRuleSet([{**LEAK, "surprise_threshold": 0.4}, {**HOT, "rule_id": "off", "enabled": False}],
                        settings=WakeSettings(cadence_s=60))
    before = (rules.rules, rules.settings, rules.version)

    change = rules.propose_change(proposed_by="outside", **arguments)

    assert change.status == "pending" and change.widens and change.decided_by is None
    assert (rules.rules, rules.settings, rules.version) == before
    with pytest.raises(PermissionError):
        rules.confirm_change(change.change_id, decided_by="outside")
    assert (rules.rules, rules.settings, rules.version) == before

    confirmed = rules.confirm_change(change.change_id, decided_by="person")
    assert (confirmed.status, confirmed.proposed_by, confirmed.decided_by) == ("confirmed", "outside", "person")
    assert confirmed.decided_at is not None
    assert (rules.rules, rules.settings) != before[:2] and rules.version == before[2] + 1
    assert rules.pending == () and rules.changes == (confirmed,)


@pytest.mark.parametrize("arguments", [
    dict(action="remove", rule_id="leak"),
    dict(action="add", rule={**HOT, "enabled": False}),
    dict(action="update", rule_id="leak", changes={"enabled": False}),
    dict(action="update", rule_id="leak", changes={"surprise_threshold": 0.6}),
    dict(action="update", rule_id="leak", changes={"description": "Water where it should not be"}),
    dict(action="update", rule_id="leak", changes={"matchers": [
        {"field": "text", "op": "contains_any", "value": ["Leak"]}, {"field": "level", "op": "at_least", "value": 1}]}),
    dict(action="update", changes={"cadence_s": 600}),
    dict(action="update", changes={"surprise_threshold": None}),
    dict(action="update", changes={"enabled": False}),
])
def test_a_quietening_change_applies_at_once(arguments):
    rules = WakeRuleSet([LEAK], settings=WakeSettings(cadence_s=60, surprise_threshold=0.9))
    before = (rules.rules, rules.settings)
    change = rules.propose_change(proposed_by="outside", **arguments)
    assert (change.status, change.widens, change.decided_by) == ("applied", (), "outside")
    assert (rules.rules, rules.settings) != before and rules.version == 2


def test_a_cancelled_change_records_who_decided_and_stays_closed():
    rules = WakeRuleSet([LEAK])
    change = rules.propose_change("add", rule=HOT, proposed_by="outside")
    assert rules.cancel_change(change.change_id, decided_by="person").status == "cancelled"
    assert rules.changes[0].decided_by == "person"
    with pytest.raises(ValueError, match="already cancelled"):
        rules.confirm_change(change.change_id, decided_by="person")
    with pytest.raises(KeyError):
        rules.cancel_change("change-unknown", decided_by="person")
    assert [rule.rule_id for rule in rules.rules] == ["leak"]


def test_a_confirmation_does_not_undo_a_later_edit():
    rules = WakeRuleSet([{**LEAK, "surprise_threshold": 0.4}])
    change = rules.propose_change("update", rule_id="leak", changes={"surprise_threshold": 0.1}, proposed_by="outside")
    rules.propose_change("update", rule_id="leak", changes={"enabled": False}, proposed_by="outside")
    with pytest.raises(ValueError, match="edited after the proposal"):
        rules.confirm_change(change.change_id, decided_by="person")
    assert not rules.rule("leak").enabled


def test_feedback_between_proposal_and_confirmation_is_kept():
    rules = WakeRuleSet([{**LEAK, "surprise_threshold": 0.4}])
    change = rules.propose_change("update", rule_id="leak", changes={"surprise_threshold": 0.1}, proposed_by="outside")
    rules.reinforce("leak", -1.0)
    rules.confirm_change(change.change_id, decided_by="person")
    assert (rules.rule("leak").surprise_threshold, rules.rule("leak").strength) == (0.1, 0.4)


@pytest.mark.parametrize("arguments,error", [
    (dict(action="add", rule=LEAK), ValueError),
    (dict(action="replace", rule=HOT), ValueError),
    (dict(action="remove", rule_id="unknown"), KeyError),
    (dict(action="update", rule_id="leak"), ValueError),
    (dict(action="update", rule_id="leak", changes={"version": 9}), ValueError),
    (dict(action="update", rule_id="leak", changes={"enabled": True}), ValueError),
])
def test_a_malformed_change_is_refused(arguments, error):
    rules = WakeRuleSet([LEAK])
    with pytest.raises(error):
        rules.propose_change(proposed_by="outside", **arguments)
    assert rules.changes == ()


# --- The sensory loop ------------------------------------------------------------------------------------------

def test_a_wake_carries_only_what_arrived_since_the_last_one():
    clock = Clock()
    loop = sensory(clock=clock)
    assert see(loop, report("1", "all quiet"), report("2", "all quiet still")) is None
    assert [o.report.report_id for o in loop.delta] == ["1", "2"]

    first = see(loop, report("3", "a leak under the pump"))
    assert [o.report.report_id for o in first.observations] == ["1", "2", "3"]
    assert [(t.report_id, t.rule_id) for t in first.triggers] == [("3", "leak")]
    assert first.previous_wake_at is None
    assert loop.delta == () and loop.evaluate() is None

    clock.advance(60)
    second = see(loop, report("4", "mopping up"), report("5", "a flood in the hall"))
    assert [o.report.report_id for o in second.observations] == ["4", "5"]
    assert second.previous_wake_at == first.woke_at == "2030-01-01T00:00:00+00:00"
    assert loop.last_wake.wake_id == second.wake_id


def test_cadence_holds_a_wake_without_losing_it():
    clock = Clock()
    loop = sensory(clock=clock, cadence_s=300, memory_size=2)
    assert see(loop, report("1", "a leak"))
    clock.advance(299)
    assert see(loop, report("2", "another leak"), report("3", "quiet"), report("4", "calm")) is None
    clock.advance(1)
    event = loop.evaluate()
    # Report 2 has left the memory of two, but it is the reason for the wake.
    assert [o.report.report_id for o in event.observations] == ["2", "3", "4"]
    assert [t.report_id for t in event.triggers] == ["2"]


def test_a_rule_removed_while_its_wake_is_held_does_not_fire():
    clock = Clock()
    loop = sensory(clock=clock, cadence_s=300)
    see(loop, report("1", "a leak"))
    assert see(loop, report("2", "another leak")) is None
    loop.rules.propose_change("remove", rule_id="leak", proposed_by="outside")
    clock.advance(300)
    assert loop.evaluate() is None


def test_memory_is_bounded_and_counts_what_it_drops():
    loop = sensory(memory_size=3)
    event = see(loop, *(report(str(i), f"quiet {i}") for i in range(5)), report("5", "a leak"))
    assert [o.report.report_id for o in loop.memory] == ["3", "4", "5"]
    assert [o.report.report_id for o in event.observations] == ["3", "4", "5"]
    assert event.dropped_reports == 3


def test_reading_the_same_report_twice_changes_nothing():
    loop = sensory()
    assert see(loop, report("1", "a leak"))
    assert loop.observe(report("1", "a leak")) is None
    assert loop.evaluate() is None


def test_surprise_compares_a_report_with_local_memory():
    loop = sensory(rules=())
    assert loop.score(report("0", "pump pressure normal")) == (1.0, None)  # Nothing to compare with yet.
    loop.observe(report("1", "pump pressure normal"))
    loop.observe(report("2", "courier at the gate"))

    assert loop.score(report("3", "Pump pressure: normal")) == (0.0, "1")
    partly, nearest = loop.score(report("4", "pump pressure falling"))
    assert partly == pytest.approx(1 / 3, abs=1e-6) and nearest == "1"
    assert loop.score(report("5", "smoke upstairs")) == (1.0, None)


def test_a_new_reading_of_a_known_number_is_not_surprising():
    loop = sensory(rules=())
    loop.observe(report("1", reading={"celsius": 20.5}))
    assert loop.score(report("2", reading={"celsius": 21.0}))[0] == 0.0
    assert loop.score(report("3", reading={"humidity": 21.0}))[0] > 0.0


def test_surprise_alone_wakes_only_past_its_threshold():
    quiet, curious = sensory(rules=()), sensory(rules=(), surprise_threshold=0.8)
    for loop in (quiet, curious):
        loop.observe(report("1", "pump pressure normal"))
        loop.evaluate()
    assert see(curious, report("2", "pump pressure falling")) is None
    assert see(quiet, report("3", "smoke upstairs")) is None
    trigger, = see(curious, report("3", "smoke upstairs")).triggers
    assert (trigger.rule_id, trigger.surprise, trigger.required_surprise) == (None, 1.0, 0.8)


def test_a_rule_can_ask_for_surprise_as_well_as_a_match():
    loop = sensory([{**LEAK, "surprise_threshold": 0.5}])
    assert see(loop, report("1", "a leak under the pump"))
    assert see(loop, report("2", "a leak under the pump")) is None
    assert see(loop, report("3", "ceiling leak drenching server racks"))


def test_a_disabled_set_never_wakes():
    assert see(sensory(enabled=False, surprise_threshold=0.0), report("1", "a leak")) is None


def test_a_rule_that_cannot_read_a_report_is_reported_and_does_not_stop_the_others(caplog):
    loop = sensory([HOT, LEAK])
    event = see(loop, report("1", "a leak", reading={"celsius": "very"}))
    assert [t.rule_id for t in event.triggers] == ["leak"]
    problem, = loop.problems
    assert "'hot' cannot read report '1'" in problem and problem in caplog.text


def test_a_wake_is_ready_for_the_pair_room_and_the_queue():
    event = see(sensory(), report("1", "all quiet"), report("2", "a leak"))
    body = json.loads(event.body())["wake"]
    assert [r["report"]["text"] for r in body["reports"]] == ["a leak"]
    assert body["other_report_ids"] == ["1"]
    assert re.fullmatch(r"[A-Za-z0-9._:-]{1,200}", event.transaction_id)  # The dialogue API's pattern.

    item = event.queue_item()
    assert (item["source_key"], item["kind"]) == (event.wake_id, "wake")
    assert not {"kind", "source_key"} & set(item["payload"])  # The queue refuses a payload that claims others.
    json.dumps(item)


def test_a_tick_delivers_an_unsent_wake_again_before_reading_more():
    loop, sent, batches = sensory(), [], [[{"report_id": "1", "text": "a leak"}], [report("2", "quiet")]]
    room = {"up": False}

    async def read():
        return batches.pop(0)

    async def emit(event):
        sent.append((event.transaction_id, event.body()))
        if not room["up"]:
            raise ConnectionError("the room is unreachable")

    async def run():
        watchers = IsolatedWatcherSupervisor()
        watchers.register("pump-room", partial(loop.tick, read, emit))
        failed = await watchers.tick_all()
        assert failed["pump-room"] == {"ok": False, "error": "ConnectionError: the room is unreachable",
                                       "status": "degraded"}
        assert len(batches) == 1 and loop.snapshot()["unsent_wake_id"]
        room["up"] = True
        assert (await watchers.tick_all())["pump-room"]["ok"]
        assert sent[0] == sent[1]  # The same id needs the same body, or the room refuses it.
        await watchers.tick_all()

    asyncio.run(run())
    assert len(sent) == 2 and loop.unsent is None and batches == []


def test_the_snapshot_is_json_and_states_the_limits():
    loop = sensory(memory_size=5)
    event = see(loop, report("1", "a leak"))
    state = json.loads(json.dumps(loop.snapshot()))
    assert state["limits"]["memory_size"]["value"] == 5
    assert state["wakes_awaiting_outcome"] == [event.wake_id]
    assert state["last_wake"]["wake_id"] == event.wake_id


# --- Outcomes of wakes -----------------------------------------------------------------------------------------

def test_false_alarms_dampen_a_rule_until_only_news_gets_through():
    loop = sensory(feedback_rate=0.25)
    wakes = [see(loop, report(str(n), "leak sensor test")) for n in range(2)]
    assert all(wakes)  # The rule fires on a match, however familiar the report.

    recorded = loop.record_outcome(wakes[0].wake_id, "false_alarm")
    assert (recorded.reward, recorded.strengths[0].before, recorded.strengths[0].after) == (-1.0, 0.5, 0.25)
    assert loop.rules.rule("leak").required_surprise == 0.5
    assert see(loop, report("same", "leak sensor test")) is None

    loop.record_outcome(wakes[1].wake_id, "false_alarm")
    assert loop.rules.rule("leak").required_surprise == 1.0
    assert see(loop, report("partly new", "leak upstairs")) is None
    assert see(loop, report("news", "flood reached basement archive"))


@pytest.mark.parametrize("outcome", ["protective", "resource"])
def test_useful_wakes_strengthen_a_rule_without_loosening_what_was_approved(outcome):
    loop = sensory([{**LEAK, "surprise_threshold": 0.4}], feedback_rate=0.25)
    event = see(loop, report("1", "a leak"))
    loop.record_outcome(event.wake_id, outcome)
    rule = loop.rules.rule("leak")
    assert (rule.strength, rule.required_surprise, rule.version) == (0.75, 0.4, 1)
    loop.rules.reinforce("leak", -1.0)
    assert loop.rules.rule("leak").required_surprise == 0.4  # The credit absorbed one false alarm.


def test_score_scales_an_outcome_and_neutral_moves_nothing():
    loop = sensory()
    first = see(loop, report("1", "a leak"))
    assert loop.record_outcome(first.wake_id, "false_alarm", 0.5).strengths[0].after == 0.45
    loop = sensory()
    second = see(loop, report("2", "a leak"))
    assert loop.record_outcome(second.wake_id, "neutral").strengths[0].after == 0.5


def test_an_outcome_for_surprise_alone_adjusts_only_that():
    loop = sensory(surprise_threshold=0.6, feedback_rate=0.25)
    event = see(loop, report("1", "smoke upstairs"))
    loop.record_outcome(event.wake_id, "false_alarm")
    assert loop.rules.settings.surprise_strength == 0.25
    assert loop.rules.rule("leak").strength == 0.5


def test_an_outcome_is_recorded_once_for_a_known_wake():
    loop = sensory(max_open_wakes=1)
    old, new = see(loop, report("1", "a leak")), see(loop, report("2", "a second leak"))
    with pytest.raises(KeyError):
        loop.record_outcome(old.wake_id, "protective")  # Only one wake stays open.
    with pytest.raises(ValueError):
        loop.record_outcome(new.wake_id, "lucky")
    loop.rules.propose_change("remove", rule_id="leak", proposed_by="outside")
    assert loop.record_outcome(new.wake_id, "protective").missing_rules == ("leak",)
    with pytest.raises(KeyError):
        loop.record_outcome(new.wake_id, "protective")


# --- The judge cycle -------------------------------------------------------------------------------------------

ENV = {"OPENAI_API_KEY": "key"}
PRICES = {"micro": ("micro_model", 1.0), "mid": ("mid_model", 30.0), "frontier": ("frontier_model", 100.0)}
LADDER = [ModelEntry("openai", model, kind, price, price * 4, "test fixture") for model, (kind, price) in
          PRICES.items()]
ROUTINE = [f"routine report {n} from the pump room" for n in range(8)]
ALARM = "smoke is filling the server room"


def answer(request: httpx.Request) -> httpx.Response:
    """Models that answer "hold" to everything except smoke."""
    asked = json.loads(request.content)["messages"][-1]["content"]
    return httpx.Response(200, json={
        "choices": [{"message": {"content": "wake the owner now" if "smoke" in asked else "hold"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 10}})


def decider(path, *, floor=4, handler=answer, entries=LADDER, emitter=None, **options) -> DecisionAdapter:
    """An adapter that traces to `path` the way a deployment does, through the environment."""
    emitter = emitter or SpanEmitter.from_env({"OTEL_EXPORTER_OTLP_ENDPOINT": path.as_uri()})
    return DecisionAdapter(ModelDoctorCatalog(entries), transport=httpx.MockTransport(handler), env=ENV,
                           emitter=emitter, policies={"triage": PointPolicy(floor=floor)},
                           **{"judgments_per_step": 3, **options})


async def ask(adapter, inputs, **options) -> list:
    return [await adapter.decide("triage", text, **options) for text in inputs]


def kinds(point) -> list[str]:
    return [action.kind for action in point.actions]


def test_costly_decisions_that_never_surprise_ratchet_down_one_rung_per_run(tmp_path):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path) as adapter:
            cycle, served, reports = TraceJudgeCycle(path, adapter=adapter), [], []
            for _ in range(3):
                served.append({decision.model for decision in await ask(adapter, ROUTINE)})
                reports.append((await cycle.run()).point("triage"))
            return adapter.policy("triage"), served, reports

    policy, served, reports = asyncio.run(run())
    assert served == [{"frontier"}, {"mid"}, {"micro"}]
    assert [report.verdict for report in reports] == ["snap_down", "snap_down", "observe"]
    assert [kinds(report) for report in reports] == [["snap_down"], ["snap_down"], []]
    assert policy.floor == 2 and policy.insufficient == set()

    first, second, third = (report.metrics for report in reports)
    assert (first.decisions, first.mean_surprise, first.decisions_by_rung) == (8, 0.0, {4: 8})
    assert first.mean_cost_usd == pytest.approx(0.014) and first.total_cost_usd == pytest.approx(0.112)
    assert first.mean_input_novelty > 0
    # Each verdict reads only the decisions made under the policy it would move.
    assert (second.policy_version, second.decisions_by_rung) == ("v2", {3: 8})
    assert third.mean_cost_usd == pytest.approx(0.00014)


def test_a_run_right_after_a_move_waits_for_new_evidence(tmp_path):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path) as adapter:
            await ask(adapter, ROUTINE)
            cycle = TraceJudgeCycle(path, adapter=adapter)
            await cycle.run()
            return (await cycle.run()).point("triage"), adapter.policy("triage").floor

    again, floor = asyncio.run(run())
    assert (again.verdict, again.metrics.decisions, floor) == ("insufficient_evidence", 0, 3)


def test_a_repeated_input_becomes_a_rung_zero_table_that_the_adapter_can_run(tmp_path):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path, floor=0, entries=LADDER[-1:]) as adapter:
            await ask(adapter, ["is the pump on?"] * 5 + ["is the gate shut?"])
            point = (await TraceJudgeCycle(path, adapter=adapter).run()).point("triage")
            table = point.rung0_candidate.as_function()
            known, unknown = await ask(adapter, ["is the pump on?", "is the roof dry?"], deterministic_fn=table)
            return point, known, unknown

    point, known, unknown = asyncio.run(run())
    # The floor is already 0, so only code can make this cheaper.
    assert kinds(point) == ["recommend_snap_down", "propose_rung0"]
    assert point.rung0_candidate.answers == {"is the pump on?": "hold"}
    assert point.rung0_candidate.coverage == pytest.approx(5 / 6)
    assert point.rung0_candidate.constant_answer == "hold"
    assert (known.value, known.rung, known.cost_usd) == ("hold", 0, 0.0)
    assert (unknown.value, unknown.rung) == ("hold", 4)


def test_an_input_with_different_answers_never_enters_the_table(tmp_path):
    path, replies = tmp_path / "traces.jsonl", iter(["open", "shut", "open", "shut", "open", "shut"])

    def flip(_):
        return httpx.Response(200, json={"choices": [{"message": {"content": next(replies)}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 10}})

    async def run():
        async with decider(path, handler=flip) as adapter:
            await ask(adapter, ["is the gate shut?"] * 6)
            return (await TraceJudgeCycle(path, adapter=adapter).run()).point("triage"), adapter.policy("triage").floor

    point, floor = asyncio.run(run())
    assert (point.verdict, point.metrics.mean_surprise, point.rung0_candidate, floor) == ("observe", 1.0, None, 4)


@pytest.mark.parametrize("outcome", [None, "protective", "resource"])
def test_a_surprise_that_turned_out_well_protects_the_point(tmp_path, outcome):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path) as adapter:
            await ask(adapter, ROUTINE)
            alarm, = await ask(adapter, [ALARM])
            cycle = TraceJudgeCycle(path, adapter=adapter)
            if outcome:
                cycle.record_outcome(alarm.span_id, outcome)
            return alarm, (await cycle.run()).point("triage"), adapter.policy("triage")

    alarm, point, policy = asyncio.run(run())
    assert point.metrics.mean_surprise == pytest.approx(1 / 8)
    if outcome is None:  # The same traces without the outcome do snap down.
        assert (point.verdict, policy.floor) == ("snap_down", 3)
        return
    assert (point.verdict, kinds(point), policy.floor, policy.scores) == ("protect", ["protect"], 4, {})
    signal, = point.reward.signals
    assert (signal.span_id, signal.outcome, signal.reward, signal.surprise) == (alarm.span_id, outcome, 1.0, 1.0)
    assert (signal.input, signal.output) == (ALARM, "wake the owner now")
    assert (point.reward.outcomes, point.reward.mean_reward) == ({outcome: 1}, 1.0)


def test_a_surprising_false_alarm_dampens_the_rung_that_raised_it(tmp_path):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path, floor=3) as adapter:
            await ask(adapter, ROUTINE)
            alarm, = await ask(adapter, [ALARM])
            cycle = TraceJudgeCycle(path, adapter=adapter)
            cycle.record_outcome(alarm.span_id, "false_alarm")
            first, second = [(await cycle.run()).point("triage") for _ in range(2)]
            return alarm, first, second, adapter.policy("triage")

    alarm, first, second, policy = asyncio.run(run())
    assert (first.verdict, kinds(first)) == ("review", ["dampen"])
    assert first.actions[0].span_ids == (alarm.span_id,)
    assert first.reward.signals[0].reward == -1.0
    assert policy.scores == {3: [0.0]} and policy.floor == 3
    # The next run finds the judgment in the trace file and does not count the same decision twice.
    assert (second.verdict, kinds(second)) == ("review", ["escalate_for_review"])


@pytest.mark.parametrize("connected", [True, False])
def test_a_false_alarm_at_the_top_rung_is_escalated_and_keeps_the_point_answerable(tmp_path, connected):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path, judgments_per_step=1) as adapter:
            *_, alarm = await ask(adapter, [*ROUTINE, ALARM])
            cycle = TraceJudgeCycle(path, adapter=adapter if connected else None)
            cycle.record_outcome(alarm.span_id, "false_alarm")
            point = (await cycle.run()).point("triage")
            assert (await ask(adapter, ROUTINE[:1]))[0].model == "frontier"
            return point

    point = asyncio.run(run())
    assert (point.verdict, kinds(point)) == ("review", ["escalate_for_review"])


def test_a_poor_outcome_stops_a_predictable_point_from_snapping_down(tmp_path):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path) as adapter:
            *_, last = await ask(adapter, ROUTINE)
            cycle = TraceJudgeCycle(path, adapter=adapter)
            cycle.record_outcome(last.span_id, "false_alarm")
            return (await cycle.run()).point("triage"), adapter.policy("triage").floor

    point, floor = asyncio.run(run())
    assert (point.verdict, point.metrics.mean_surprise, floor) == ("review", 0.0, 4)


def test_traces_from_an_earlier_process_yield_recommendations_only(tmp_path):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path) as earlier:
            await ask(earlier, ROUTINE)
        async with decider(path) as later:
            restarted = (await TraceJudgeCycle(path, adapter=later).run()).point("triage")
            alone = (await TraceJudgeCycle(path).run()).point("triage")
            return restarted, alone, later.policy("triage")

    restarted, alone, policy = asyncio.run(run())
    assert kinds(restarted) == kinds(alone) == ["recommend_snap_down"]
    assert "holds none of these decisions open" in restarted.actions[0].reason
    assert (policy.floor, policy.version, policy.scores) == (4, 1, {})


def test_a_decision_without_usage_has_an_unknown_cost_not_a_free_one(tmp_path):
    path = tmp_path / "traces.jsonl"

    def unmetered(_):
        return httpx.Response(200, json={"choices": [{"message": {"content": "hold"}, "finish_reason": "stop"}]})

    async def run():
        async with decider(path, handler=unmetered) as adapter:
            await ask(adapter, ROUTINE)
            return (await TraceJudgeCycle(path, adapter=adapter).run()).point("triage")

    point = asyncio.run(run())
    assert (point.metrics.unpriced, point.metrics.mean_cost_usd, point.verdict) == (8, None, "observe")


def test_json_verdicts_are_compared_by_value_and_not_by_confidence():
    yes, surer, no = (judge._answer_features(text) for text in (
        '{"value": "yes", "confidence": 0.9}', '{"value": "yes", "confidence": 0.95}',
        '{"value": "no", "confidence": 0.9}'))
    assert judge._distance(yes, surer) == 0.0
    assert judge._distance(yes, no) == 1.0


def test_an_outcome_is_recorded_once_for_an_accepted_decision(tmp_path):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path) as adapter:
            return (await ask(adapter, ROUTINE[:1]))[0]

    decision, cycle = asyncio.run(run()), TraceJudgeCycle(path)
    with pytest.raises(KeyError):
        cycle.record_outcome("0" * 16, "protective")
    with pytest.raises(ValueError):
        cycle.record_outcome(decision.span_id, "lucky")
    span = cycle.record_outcome(decision.span_id, "resource", 0.5, reason="it found a spare pump")
    assert (span.trace_id, span.parent_span_id, span.score) == (decision.trace_id, decision.span_id, 0.75)
    with pytest.raises(ValueError, match="already has the outcome"):
        cycle.record_outcome(decision.span_id, "false_alarm")


def test_a_line_still_being_written_waits_and_a_broken_line_is_an_error(tmp_path):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path) as adapter:
            await ask(adapter, ROUTINE[:2])

    asyncio.run(run())
    whole = path.read_text(encoding="utf-8")
    path.write_text(whole + '{"resourceSpans": [', encoding="utf-8")
    report = asyncio.run(TraceJudgeCycle(path).run())
    assert report.incomplete_tail and report.point("triage").metrics.decisions == 2

    path.write_text(whole + '{"resourceSpans": [\n' + whole, encoding="utf-8")
    with pytest.raises(TraceFileError, match="line 5"):
        asyncio.run(TraceJudgeCycle(path).run())
    with pytest.raises(FileNotFoundError):
        asyncio.run(TraceJudgeCycle(tmp_path / "missing.jsonl").run())


def test_the_local_file_and_a_collector_both_receive_every_span(tmp_path):
    path, posted = tmp_path / "traces.jsonl", []

    def collector(request):
        posted.append(json.loads(request.content))
        return httpx.Response(200)

    async def run():
        emitter = LocalTraceEmitter(path, "http://collector.internal:6006/v1/traces",
                                    transport=httpx.MockTransport(collector))
        async with decider(path, emitter=emitter) as adapter:
            decision, = await ask(adapter, ROUTINE[:1])
            cycle = TraceJudgeCycle(path, adapter=adapter)
            cycle.record_outcome(decision.span_id, "protective")
            report = await cycle.run()
        return report

    report = asyncio.run(run())
    written = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(posted) == 3 and all(request in written for request in posted)
    assert report.point("triage").reward.outcomes == {"protective": 1}  # Written twice, counted once.


def test_the_report_is_json(tmp_path):
    path = tmp_path / "traces.jsonl"

    async def run():
        async with decider(path) as adapter:
            await ask(adapter, ["is the pump on?"] * 5)
            return await TraceJudgeCycle(path, adapter=adapter, settings=JudgeSettings(high_cost_usd=0.01)).run()

    report = json.loads(json.dumps(asyncio.run(run()).to_dict()))
    assert report["settings"]["high_cost_usd"] == 0.01
    assert report["points"][0]["rung0_candidate"]["answers"] == {"is the pump on?": "hold"}


def test_wakes_and_decisions_share_one_outcome_vocabulary():
    assert wake.OUTCOME_REWARD == judge.OUTCOME_REWARD
