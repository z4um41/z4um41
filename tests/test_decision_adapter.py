"""Decision-Point Adapter tests: provider wire formats, Rung 0, catalog selection, ratcheting, and exported spans.

Every transport is mocked, so nothing here touches the network.
"""
from __future__ import annotations

import asyncio
import json
import struct

import httpx
import pytest

from apis.model.decision import (
    Constraints,
    DecisionAdapter,
    DecisionExhaustedError,
    HeaderAuth,
    ModelDoctorCatalog,
    ModelEntry,
    PointPolicy,
    Prompt,
    Verdict,
    parse_json_verdict,
)
from apis.model.dial import DialExhaustedError, EscalationNeeded
from apis.model.otel import DecisionSpan, SpanEmitter, export_request, to_protobuf

ENV = {"ANTHROPIC_API_KEY": "key-a", "OPENAI_API_KEY": "key-o", "AWS_BEARER_TOKEN_BEDROCK": "key-b",
       "LOCAL_KEY": "key-l"}
LOCAL_URL = "http://models.internal:8000/v1"


def entry(provider="openai", model="model-a", kind="micro_model", price=1.0, **fields) -> ModelEntry:
    places = {"vertex": {"project": "example-project", "region": "europe-west4"},
              "bedrock": {"region": "eu-west-1"}, "openai_compat": {"base_url": LOCAL_URL}}
    return ModelEntry(**{"provider": provider, "model": model, "kind": kind, "input_usd_per_mtok": price,
                         "output_usd_per_mtok": price * 4, "source": "test fixture", **places.get(provider, {}),
                         **fields})


def chat(text, status=200, finish="stop") -> httpx.Response:
    if status != 200:
        return httpx.Response(status, text=text)
    return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": finish}],
                                     "usage": {"prompt_tokens": 100, "completion_tokens": 10}})


class Models:
    """A chat server that answers by model name and records each request."""

    def __init__(self, **answers):
        self.answers = {name.replace("_", "-"): answer for name, answer in answers.items()}
        self.called: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        self.called.append(model)
        answer = self.answers[model]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, httpx.Response) else chat(answer)


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def adapter(entries, handler, spans=None, *, clock=None, **options) -> DecisionAdapter:
    catalog = (entries if isinstance(entries, ModelDoctorCatalog)
               else ModelDoctorCatalog(entries, clock=clock or Clock()))
    sink = (lambda _: None) if spans is None else spans.append
    return DecisionAdapter(catalog, transport=httpx.MockTransport(handler), env=ENV,
                           emitter=SpanEmitter(sink=sink), **options)


def no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"unexpected request to {request.url}")


def flat(request: dict) -> dict:
    """The one span in an export request, with its attributes as a plain dict."""
    (resource,), = request.values()
    span = dict(resource["scopeSpans"][0]["spans"][0])
    span["attributes"] = {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}
    return span


# --- Providers -------------------------------------------------------------------------------------------------

PROMPT = Prompt(system="Be brief.", params={"max_tokens": 50, "temperature": 0.0, "stop": ["END"]},
                messages=[{"role": "user", "content": "first"}, {"role": "assistant", "content": "second"},
                          {"role": "user", "content": "third"}])
TURNS = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "second"},
         {"role": "user", "content": "third"}]

PROVIDER_CASES = {
    "anthropic": dict(
        entry=entry("anthropic"), url="https://api.anthropic.com/v1/messages",
        headers={"x-api-key": "key-a", "anthropic-version": "2023-06-01"},
        body={"model": "model-a", "system": "Be brief.", "messages": TURNS, "max_tokens": 50, "temperature": 0.0,
              "stop_sequences": ["END"]},
        answer={"content": [{"type": "text", "text": "yes"}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 100, "output_tokens": 10}}),
    "openai": dict(
        entry=entry("openai"), url="https://api.openai.com/v1/chat/completions",
        headers={"authorization": "Bearer key-o"},
        body={"model": "model-a", "messages": [{"role": "system", "content": "Be brief."}, *TURNS],
              "max_completion_tokens": 50, "temperature": 0.0, "stop": ["END"]},
        answer={"choices": [{"message": {"content": "yes"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10}}),
    "openai_compat": dict(
        entry=entry("openai_compat", kind="local_model", api_key_env="LOCAL_KEY", base_url=LOCAL_URL + "/"),
        url=f"{LOCAL_URL}/chat/completions", headers={"authorization": "Bearer key-l"},
        body={"model": "model-a", "messages": [{"role": "system", "content": "Be brief."}, *TURNS],
              "max_tokens": 50, "temperature": 0.0, "stop": ["END"]},
        answer={"choices": [{"message": {"content": "yes"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10}}),
    "vertex": dict(
        entry=entry("vertex"),
        url="https://europe-west4-aiplatform.googleapis.com/v1/projects/example-project/locations/europe-west4"
            "/publishers/google/models/model-a:generateContent",
        headers={"authorization": "Bearer key-v"},
        body={"systemInstruction": {"parts": [{"text": "Be brief."}]},
              "contents": [{"role": "user", "parts": [{"text": "first"}]},
                           {"role": "model", "parts": [{"text": "second"}]},
                           {"role": "user", "parts": [{"text": "third"}]}],
              "generationConfig": {"maxOutputTokens": 50, "temperature": 0.0, "stopSequences": ["END"]}},
        # Thinking tokens are billed as output, and thoughts are not part of the answer.
        answer={"candidates": [{"content": {"parts": [{"text": "hmm", "thought": True}, {"text": "yes"}]},
                                "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 4, "thoughtsTokenCount": 6}}),
    "bedrock": dict(
        entry=entry("bedrock", model="vendor.model-a:0"),
        url="https://bedrock-runtime.eu-west-1.amazonaws.com/model/vendor.model-a%3A0/converse",
        headers={"authorization": "Bearer key-b"},
        body={"system": [{"text": "Be brief."}],
              "messages": [{"role": "user", "content": [{"text": "first"}]},
                           {"role": "assistant", "content": [{"text": "second"}]},
                           {"role": "user", "content": [{"text": "third"}]}],
              "inferenceConfig": {"maxTokens": 50, "temperature": 0.0, "stopSequences": ["END"]}},
        answer={"output": {"message": {"role": "assistant", "content": [{"text": "yes"}]}}, "stopReason": "end_turn",
                "usage": {"inputTokens": 100, "outputTokens": 10}}),
}


@pytest.mark.parametrize("name", PROVIDER_CASES)
def test_each_provider_sends_its_wire_format_and_reads_the_answer(name):
    case, seen, spans = PROVIDER_CASES[name], [], []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=case["answer"])

    decider = adapter([case["entry"]], handler, spans, auth={"vertex": HeaderAuth("Authorization", "Bearer key-v")})
    decision = asyncio.run(decider.decide("route", PROMPT))

    request, = seen
    assert str(request.url) == case["url"]
    assert json.loads(request.content) == case["body"]
    for header, value in case["headers"].items():
        assert request.headers[header] == value

    assert (decision.value, decision.provider, decision.model) == ("yes", name, case["entry"].model)
    assert decision.cost_usd == pytest.approx((100 * 1.0 + 10 * 4.0) / 1_000_000)

    attributes = flat(spans[0])["attributes"]
    assert json.loads(attributes["input.value"]) == case["body"]
    assert (attributes["llm.token_count.prompt"], attributes["llm.token_count.completion"]) == ("100", "10")


def test_a_local_server_without_a_key_gets_no_authorization_header():
    seen = []

    def handler(request):
        seen.append(request)
        return chat("ok")

    asyncio.run(adapter([entry("openai_compat", kind="local_model")], handler).decide("route", "hello"))
    assert "authorization" not in seen[0].headers


def test_a_missing_key_is_a_stated_failure():
    decider = adapter([entry(api_key_env="ABSENT_KEY")], no_network)
    with pytest.raises(DecisionExhaustedError, match="the environment holds no ABSENT_KEY"):
        asyncio.run(decider.decide("route", "hello"))


@pytest.mark.parametrize("fields, message", [
    ({"provider": "vertex", "project": None}, "needs project"),
    ({"provider": "bedrock", "region": None}, "needs region"),
    ({"provider": "openai_compat", "base_url": None}, "needs base_url"),
    ({"provider": "elsewhere"}, "provider must be one of"),
    ({"source": ""}, "source of its prices"),
    ({"price": -1.0}, "prices must be finite"),
    ({"kind": "deterministic"}, "go together"),
])
def test_an_incomplete_model_entry_is_refused(fields, message):
    with pytest.raises(ValueError, match=message):
        entry(**fields)


# --- Rung 0 and escalation -------------------------------------------------------------------------------------


def test_rung_zero_answers_without_inference_or_prompt():
    def build(_):
        raise AssertionError("the prompt is composed only for a model")

    decision = asyncio.run(adapter([entry()], no_network).decide(
        "route", {"text": "ping"}, deterministic_fn=lambda data: data["text"] == "ping", prompt_builder=build))
    assert decision.value is True
    assert (decision.rung, decision.provider, decision.cost_usd, decision.confidence) == (0, "deterministic", 0.0, 1.0)


def test_rung_zero_accepts_falsy_values_and_async_functions():
    async def code(_):
        return False

    decision = asyncio.run(adapter([], no_network).decide("route", "x", deterministic_fn=code))
    assert decision.value is False


def declines(_):
    raise EscalationNeeded("no rule matches")


def breaks(_):
    raise KeyError("absent")


@pytest.mark.parametrize("code, outcome, reason", [
    (declines, "declined", "no rule matches"),
    (breaks, "failed", "KeyError: 'absent'"),
    (lambda _: Verdict("maybe", 0.4), "declined", "confidence 0.4 is below 0.7"),
])
def test_rung_zero_escalates_when_it_declines_fails_or_is_unsure(code, outcome, reason):
    def build(data):
        return Prompt(messages=[{"role": "user", "content": data["text"]}], parse=parse_json_verdict)

    models = Models(model_a='{"value": "yes", "confidence": 0.9}')
    decision = asyncio.run(adapter([entry()], models).decide(
        "route", {"text": "hi"}, deterministic_fn=code, prompt_builder=build,
        constraints=Constraints(min_confidence=0.7)))
    assert (decision.value, decision.confidence, decision.rung) == ("yes", 0.9, 2)
    first, second = decision.attempts
    assert (first.rung, first.outcome, first.reason) == (0, outcome, reason)
    assert second.outcome == "accepted"


def test_policy_can_forbid_rung_zero():
    decider = adapter([entry()], Models(model_a="from the model"),
                      policies={"route": PointPolicy(allow_deterministic=False)})
    decision = asyncio.run(decider.decide("route", "x", deterministic_fn=lambda _: "from code"))
    assert decision.value == "from the model"


@pytest.mark.parametrize("cheap_answer, reason", [
    (chat("overloaded", status=503), "HTTP 503: overloaded"),
    (httpx.ConnectError("refused"), "ConnectError: refused"),
    (httpx.ReadTimeout("slow"), "no answer within the 30.0 s deadline"),
    (httpx.Response(200, json={"choices": []}), "unreadable answer"),
    (httpx.Response(200, text="<html>"), "the answer is not JSON"),
    (chat('{"value": 1, "conf', finish="length"), "the answer is incomplete: stopped by length"),
    (chat("not json"), "the answer does not parse"),
    (chat('{"value": 1, "confidence": 0.2}'), "confidence 0.2 is below 0.5"),
])
def test_models_escalate_in_cost_order(cheap_answer, reason):
    models = Models(cheap=cheap_answer, dear='{"value": 2, "confidence": 0.8}')
    decider = adapter([entry(model="dear", kind="mid_model", price=5.0), entry(model="cheap")], models)
    decision = asyncio.run(decider.decide(
        "route", "x", prompt_builder=lambda text: {"messages": [{"role": "user", "content": text}],
                                                   "parse": parse_json_verdict},
        constraints=Constraints(min_confidence=0.5)))
    assert models.called == ["cheap", "dear"]
    assert decision.value == 2
    assert reason in decision.attempts[0].reason


def test_a_model_that_reports_no_confidence_fails_a_confidence_constraint():
    with pytest.raises(DecisionExhaustedError, match="reported no confidence"):
        asyncio.run(adapter([entry()], Models(model_a="sure")).decide(
            "route", "x", constraints=Constraints(min_confidence=0.5)))


def test_exhaustion_names_every_attempt_and_every_ineligible_model():
    decider = adapter([entry(model="broken"), entry(model="foreign", residency=["us"])],
                      Models(broken=chat("down", status=500)))
    with pytest.raises(DialExhaustedError) as caught:
        asyncio.run(decider.decide("route", "x", deterministic_fn=declines,
                                   constraints=Constraints(residency={"eu"})))
    message = str(caught.value)
    assert "no rule matches" in message
    assert "openai/broken: states no residency" in message
    assert "openai/foreign: processes data in ['us']" in message


def test_prompt_mistakes_reach_the_caller():
    decider = adapter([entry()], no_network)
    with pytest.raises(TypeError, match="pass prompt_builder"):
        asyncio.run(decider.decide("route", {"text": "x"}))
    with pytest.raises(ValueError, match="Unsupported prompt params"):
        asyncio.run(decider.decide("route", "x", prompt_builder=lambda _: {
            "messages": [{"role": "user", "content": "x"}], "params": {"max_token": 5}}))


# --- The catalog -----------------------------------------------------------------------------------------------


def loaded(entries, **options) -> ModelDoctorCatalog:
    catalog = ModelDoctorCatalog(entries, **{"clock": Clock(), **options})
    asyncio.run(catalog.refresh())
    return catalog


def names(entries) -> list[str]:
    return [e.model for e in entries]


def test_candidates_rank_by_the_cost_of_the_call_then_latency():
    reader = entry(model="reader", input_usd_per_mtok=1.0, output_usd_per_mtok=20.0)
    writer = entry(model="writer", input_usd_per_mtok=5.0, output_usd_per_mtok=5.0)
    catalog = loaded([writer, reader])
    assert names(catalog.candidates(input_tokens=10_000, output_tokens=10)) == ["reader", "writer"]
    assert names(catalog.candidates(input_tokens=10, output_tokens=10_000)) == ["writer", "reader"]

    tied = loaded([entry(model="unknown"), entry(model="slow", expected_latency_ms=900),
                   entry(model="fast", expected_latency_ms=90)])
    assert names(tied.candidates()) == ["fast", "slow", "unknown"]


def test_select_applies_every_constraint():
    catalog = loaded([
        entry(model="plain", price=1.0, residency=["eu"], expected_latency_ms=100),
        entry(model="abroad", price=2.0, residency=["eu", "us"], capabilities=["json"], expected_latency_ms=100),
        entry(model="silent", price=3.0, capabilities=["json"]),
        entry(model="slow", price=4.0, residency=["eu"], capabilities=["json"], expected_latency_ms=5000),
        entry(model="fits", price=5.0, residency=["eu"], capabilities=["json", "vision"], expected_latency_ms=100),
    ])
    assert catalog.select().model == "plain"
    assert catalog.select(Constraints(capabilities={"json"})).model == "abroad"
    assert catalog.select(Constraints(capabilities={"json"}, residency={"eu"})).model == "slow"
    assert catalog.select(Constraints(capabilities={"json"}, residency={"eu"}, max_latency_ms=1000)).model == "fits"
    assert catalog.select(Constraints(capabilities={"audio"})) is None


def test_one_string_is_not_a_collection_of_strings():
    with pytest.raises(TypeError):
        Constraints(residency="eu")
    with pytest.raises(TypeError):
        entry(capabilities="json")


def test_an_unhealthy_model_is_skipped_until_its_cooldown_ends():
    clock = Clock()
    models = Models(cheap=chat("down", status=503), dear="answer")
    decider = adapter([entry(model="cheap"), entry(model="dear", price=5.0)], models, clock=clock)

    async def run():
        for _ in range(3):
            await decider.decide("route", "x")
        assert models.called == ["cheap", "dear", "cheap", "dear", "dear"]

        clock.now, models.answers["cheap"] = 31.0, "recovered"
        assert (await decider.decide("route", "x")).value == "recovered"
        assert decider.catalog.health(entry(model="cheap")).consecutive_failures == 0

    asyncio.run(run())


def test_a_bad_request_does_not_mark_a_model_unhealthy():
    models = Models(model_a=chat("too long", status=400))
    decider = adapter([entry()], models)
    for _ in range(3):
        with pytest.raises(DecisionExhaustedError):
            asyncio.run(decider.decide("route", "x"))
    assert len(models.called) == 3


def test_observed_latency_replaces_the_stated_one_until_a_refresh():
    catalog = loaded([entry(expected_latency_ms=100)])
    catalog.report_success(entry(), 2000)
    assert catalog.select(Constraints(max_latency_ms=500)) is None
    asyncio.run(catalog.refresh())
    assert catalog.select(Constraints(max_latency_ms=500)).model == "model-a"


def test_the_catalog_reads_its_source_again_when_stale_and_keeps_health():
    clock, versions = Clock(), [[entry(model="old"), entry(model="kept", price=2.0)],
                                [entry(model="kept", price=2.0), entry(model="new", price=0.5)]]

    async def source():
        return versions.pop(0)

    catalog = ModelDoctorCatalog(source, refresh_s=60, clock=clock)

    async def run():
        await catalog.ensure_fresh()
        catalog.report_failure(entry(model="kept"), "down")
        clock.now = 59
        await catalog.ensure_fresh()
        assert catalog.select().model == "old"
        clock.now = 60
        await catalog.ensure_fresh()
        assert names(catalog.candidates()) == ["new", "kept"]
        assert catalog.health(entry(model="kept")).consecutive_failures == 1

    asyncio.run(run())


def test_the_catalog_loads_json_and_lists_rung_zero(tmp_path):
    path = tmp_path / "models.json"
    path.write_text(json.dumps([{"provider": "openai", "model": "model-a", "kind": "micro_model", "source": "fixture",
                                 "input_usd_per_mtok": 1, "output_usd_per_mtok": 2, "capabilities": ["json"]}]))
    catalog = loaded(path)
    assert [e.provider for e in catalog.entries] == ["deterministic", "openai"]
    path.unlink()
    with pytest.raises(FileNotFoundError):
        asyncio.run(catalog.refresh())


def test_the_catalog_refuses_duplicates():
    with pytest.raises(ValueError, match="twice"):
        loaded([entry(), entry()])


def test_examine_probes_models_and_records_their_health():
    def handler(request):
        assert request.method == "GET"
        found = {"https://api.openai.com/v1/models/model-a", f"{LOCAL_URL}/models"}
        return httpx.Response(200, json={}) if str(request.url) in found else httpx.Response(404, text="no such model")

    decider = adapter([entry(), entry("anthropic", "retired"), entry("openai_compat", kind="local_model"),
                       entry("bedrock")], handler)
    report = asyncio.run(decider.examine())
    assert report == {"openai/model-a": "healthy", "anthropic/retired": "unhealthy: HTTP 404: no such model",
                      f"openai_compat/model-a@{LOCAL_URL}": "healthy", "bedrock/model-a@eu-west-1": "not probed"}
    assert "retired" not in names(decider.catalog.candidates())


# --- Judgments -------------------------------------------------------------------------------------------------

LADDER = [entry("openai_compat", "local", "local_model", 0.1), entry(model="micro", price=1.0),
          entry(model="mid", kind="mid_model", price=3.0), entry(model="frontier", kind="frontier_model", price=9.0)]


async def decide_and_judge(decider, score, times=1, **options) -> list[str]:
    served = []
    for _ in range(times):
        decision = await decider.decide("route", "x", **options)
        served.append(decision.model)
        await decider.record_judgment(decision.span_id, score)
    return served


def test_judgments_settle_on_the_cheapest_sufficient_rung():
    models = Models(local="a", micro="a", mid="a", frontier="a")
    decider = adapter(LADDER, models, judgments_per_step=2, policies={"route": PointPolicy(floor=4)})

    async def run():
        assert await decide_and_judge(decider, 1.0, 2) == ["frontier", "frontier"]
        assert await decide_and_judge(decider, 1.0, 2) == ["mid", "mid"]
        assert await decide_and_judge(decider, 1.0, 2) == ["micro", "micro"]
        assert await decide_and_judge(decider, 0.0, 2) == ["local", "local"]
        # Local is insufficient, so micro is the floor. Good judgments there lead on to untried Rung 0 only.
        assert await decide_and_judge(decider, 1.0, 4) == ["micro"] * 4

    asyncio.run(run())
    assert decider.policy("route").insufficient == {1}


def test_poor_judgments_retire_deterministic_code_for_that_point_only():
    decider = adapter(LADDER, Models(local="model"), judgments_per_step=3)

    def code(_):
        return "code"

    async def run():
        await decide_and_judge(decider, 0.0, 3, deterministic_fn=code)
        assert (await decider.decide("route", "x", deterministic_fn=code)).value == "model"
        assert (await decider.decide("other", "x", deterministic_fn=code)).value == "code"

    asyncio.run(run())
    assert decider.policy("route").label == "v2"


def test_an_escalated_success_does_not_lower_the_floor():
    models = Models(mid=chat("no", status=400), frontier="a")
    decider = adapter(LADDER, models, judgments_per_step=1, policies={"route": PointPolicy(floor=3)})
    assert asyncio.run(decide_and_judge(decider, 1.0, 2)) == ["frontier", "frontier"]
    assert decider.policy("route").floor == 3


def test_judgments_from_an_earlier_policy_do_not_move_the_current_one():
    decider = adapter(LADDER, Models(frontier="a"), judgments_per_step=1, policies={"route": PointPolicy(floor=4)})

    async def run():
        first, second = [await decider.decide("route", "x") for _ in range(2)]
        assert (await decider.record_judgment(first.span_id, 1.0)).floor == 3
        assert (await decider.record_judgment(second.span_id, 1.0)).floor == 3

    asyncio.run(run())


def test_a_judgment_needs_a_known_span_and_a_valid_score():
    decider = adapter([], no_network, max_judgeable=1)

    async def run():
        old = await decider.decide("route", "x", deterministic_fn=lambda _: 1)
        new = await decider.decide("route", "x", deterministic_fn=lambda _: 1)
        with pytest.raises(KeyError):
            await decider.record_judgment(old.span_id, 1.0)  # Dropped: only one decision stays open.
        with pytest.raises(ValueError):
            await decider.record_judgment(new.span_id, 1.5)
        await decider.record_judgment(new.span_id, 1.0)
        with pytest.raises(KeyError):
            await decider.record_judgment(new.span_id, 1.0)

    asyncio.run(run())


# --- Spans -----------------------------------------------------------------------------------------------------


def test_an_escalated_decision_exports_its_exact_dynamic_prompt():
    spans = []
    recipe = {"name": "recent-history", "version": 3}

    def build(data):
        return Prompt(system=f"Classify for {data['audience']}.", params={"max_tokens": 7, "temperature": 0.2},
                      messages=[{"role": "user", "content": f"Text: {data['text']} ✓"}])

    decider = adapter([entry()], Models(model_a="billing"), spans)

    async def run():
        decision = await decider.decide("triage", {"audience": "support", "text": "invoice"}, deterministic_fn=declines,
                                        prompt_builder=build, context_recipe=recipe)
        await decider.record_judgment(decision.span_id, 0.5)
        return decision

    decision = asyncio.run(run())
    code, model, root, judgment = map(flat, spans)

    assert {s["traceId"] for s in (code, model, root, judgment)} == {decision.trace_id}
    assert "parentSpanId" not in root
    assert code["parentSpanId"] == model["parentSpanId"] == root["spanId"]
    assert model["spanId"] == judgment["parentSpanId"] == decision.span_id
    assert int(model["endTimeUnixNano"]) >= int(model["startTimeUnixNano"]) > 0

    attributes = model["attributes"]
    expected = {
        "openinference.span.kind": "LLM", "decision.point": "triage", "decision.rung": "2",
        "decision.rung_kind": "micro_model", "decision.policy_version": "v1", "decision.outcome": "accepted",
        "llm.provider": "openai", "llm.model_name": "model-a",
        "llm.input_messages.0.message.role": "system",
        "llm.input_messages.0.message.content": "Classify for support.",
        "llm.input_messages.1.message.role": "user", "llm.input_messages.1.message.content": "Text: invoice ✓",
        "llm.output_messages.0.message.role": "assistant", "llm.output_messages.0.message.content": "billing",
        "output.value": "billing", "llm.token_count.total": "110",
        "cost_usd": pytest.approx(0.00014), "llm.cost.total": pytest.approx(0.00014),
    }
    assert {key: attributes[key] for key in expected} == expected
    assert json.loads(attributes["llm.invocation_parameters"]) == {"max_tokens": 7, "temperature": 0.2}
    assert json.loads(attributes["context.recipe"]) == recipe
    assert attributes["latency_ms"] >= 0

    assert code["attributes"]["decision.outcome"] == "declined"
    assert root["attributes"]["openinference.span.kind"] == "CHAIN"
    assert root["attributes"]["output.value"] == "billing"
    assert "llm.token_count.total" not in root["attributes"]  # The attempt carries these; do not count them twice.
    assert judgment["attributes"]["openinference.span.kind"] == "EVALUATOR"
    assert judgment["attributes"]["decision.judgment.score"] == 0.5


def test_rung_zero_exports_a_complete_span():
    spans = []

    def spam_rule(data):
        return {"spam": data["links"] > 3}

    asyncio.run(adapter([], no_network, spans).decide("spam", {"links": 5}, deterministic_fn=spam_rule))
    code, root = map(flat, spans)
    attributes = code["attributes"]
    assert (attributes["decision.rung"], attributes["llm.provider"], attributes["llm.model_name"]) == (
        "0", "deterministic", "spam_rule")
    assert (attributes["cost_usd"], attributes["llm.token_count.total"]) == (0.0, "0")
    assert json.loads(attributes["input.value"]) == {"links": 5}
    assert json.loads(attributes["output.value"]) == {"spam": True}
    assert code["status"] == root["status"] == {"code": 1}


def test_a_failed_decision_exports_error_spans():
    spans = []
    with pytest.raises(DecisionExhaustedError):
        asyncio.run(adapter([entry()], Models(model_a=chat("down", status=500)), spans).decide("route", "x"))
    attempt, root = map(flat, spans)
    assert attempt["status"] == {"code": 2, "message": "HTTP 500: down"}
    assert "cost_usd" not in attempt["attributes"]  # Unknown, so absent rather than zero.
    assert root["status"]["code"] == 2


def test_a_cancelled_decision_still_exports_its_spans():
    spans = []

    async def stuck(_):
        await asyncio.sleep(60)

    async def run():
        task = asyncio.create_task(adapter([], no_network, spans).decide("route", "x", deterministic_fn=stuck))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert [flat(s)["attributes"]["decision.outcome"] for s in spans] == ["cancelled", "cancelled"]


def emit_through(env, handler) -> SpanEmitter:
    """Make one Rung 0 decision with an emitter configured from `env`."""
    emitter = SpanEmitter.from_env(env, transport=httpx.MockTransport(handler))

    async def run():
        async with DecisionAdapter(ModelDoctorCatalog([]), emitter=emitter, env=ENV) as decider:
            assert (await decider.decide("route", "x", deterministic_fn=lambda _: "ok")).value == "ok"

    asyncio.run(run())
    return emitter


def test_the_emitter_posts_otlp_json_to_the_configured_endpoint():
    seen = []

    def collector(request):
        seen.append(request)
        return httpx.Response(200, json={})

    emitter = emit_through({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector:4318/base/",
                            "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Basic%20abc=,x-tenant=one",
                            "OTEL_SERVICE_NAME": "decider"}, collector)
    assert emitter.failures == 0
    assert [str(r.url) for r in seen] == ["http://collector:4318/base/v1/traces"] * 2
    assert seen[0].headers["authorization"] == "Basic abc="
    assert (seen[0].headers["x-tenant"], seen[0].headers["content-type"]) == ("one", "application/json")
    resource = json.loads(seen[0].content)["resourceSpans"][0]["resource"]
    assert resource["attributes"] == [{"key": "service.name", "value": {"stringValue": "decider"}}]


def test_the_emitter_writes_jsonl(tmp_path):
    path = tmp_path / "spans.jsonl"
    emit_through({"OTEL_EXPORTER_OTLP_ENDPOINT": path.as_uri()}, no_network)
    spans = [flat(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [s["attributes"]["openinference.span.kind"] for s in spans] == ["TOOL", "CHAIN"]


def test_the_emitter_is_silent_without_an_endpoint():
    assert emit_through({}, no_network).failures == 0


@pytest.mark.parametrize("answer, logged", [
    (httpx.Response(500, text="full"), "HTTP 500: full"),
    (httpx.Response(415), "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf"),
    (httpx.ConnectError("refused"), "refused"),
])
def test_a_collector_failure_is_logged_and_never_reaches_the_caller(answer, logged, caplog):
    def collector(_):
        if isinstance(answer, Exception):
            raise answer
        return answer

    emitter = emit_through({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector:4318"}, collector)
    assert emitter.failures == 2
    assert logged in caplog.text


def test_input_that_cannot_be_encoded_does_not_fail_the_decision():
    loop: list = []
    loop.append(loop)
    decider = adapter([], no_network, [])
    assert asyncio.run(decider.decide("route", loop, deterministic_fn=lambda _: "ok")).value == "ok"
    assert decider.emitter.failures == 2


def read_protobuf(data: bytes) -> dict[int, list]:
    """Decode one protobuf message into {field number: [raw values]}, independently of the encoder."""
    fields: dict[int, list] = {}
    at = 0

    def varint() -> int:
        nonlocal at
        value = shift = 0
        while True:
            byte = data[at]
            at += 1
            value |= (byte & 0x7F) << shift
            shift += 7
            if byte < 0x80:
                return value

    while at < len(data):
        tag = varint()
        if tag & 7 == 0:
            value = varint()
        else:
            size = 8 if tag & 7 == 1 else varint()
            value = data[at:at + size]
            at += size
        fields.setdefault(tag >> 3, []).append(value)
    return fields


def test_protobuf_carries_the_same_span():
    span = DecisionSpan(name="route", kind="LLM", point="route", policy_version="v1", trace_id="ab" * 16,
                        span_id="cd" * 8, parent_span_id="ef" * 8, start_ns=1_700_000_000_000_000_000,
                        latency_ms=1.5, prompt_tokens=300, output="é" * 200, error="late")
    request = export_request(span, "decider")
    resource_spans = read_protobuf(read_protobuf(to_protobuf(request))[1][0])
    scope_spans = read_protobuf(resource_spans[2][0])
    encoded = read_protobuf(scope_spans[2][0])

    assert (encoded[1][0].hex(), encoded[2][0].hex(), encoded[4][0].hex()) == ("ab" * 16, "cd" * 8, "ef" * 8)
    assert (encoded[5], encoded[6]) == ([b"route"], [3])
    assert struct.unpack("<QQ", encoded[7][0] + encoded[8][0]) == (
        1_700_000_000_000_000_000, 1_700_000_000_001_500_000)
    assert read_protobuf(encoded[15][0]) == {2: [b"late"], 3: [2]}

    attributes = {}
    for pair in map(read_protobuf, encoded[9]):
        (number, (value,)), = read_protobuf(pair[2][0]).items()
        attributes[pair[1][0].decode()] = {1: lambda v: v.decode(), 3: int,
                                           4: lambda v: struct.unpack("<d", v)[0]}[number](value)
    assert attributes["llm.token_count.prompt"] == 300
    assert attributes["latency_ms"] == 1.5
    assert attributes["output.value"] == "é" * 200
    assert len(attributes) == len(span.attributes())


def test_the_emitter_posts_protobuf_when_configured():
    seen = []

    def collector(request):
        seen.append(request)
        return httpx.Response(200)

    emitter = emit_through({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector:4318",
                            "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf"}, collector)
    assert emitter.failures == 0
    assert seen[0].headers["content-type"] == "application/x-protobuf"
    assert read_protobuf(seen[0].content)[1]
