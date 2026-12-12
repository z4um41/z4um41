"""Scripted inference at the production model seam (#94, slice 1).

`ScriptedModel` stands in for `client.client.ModelClient`: `Inside(cfg, matrix, being, model, state)` and
`Outside(cfg, being, model, spool)` take it unchanged. Each scripted step names what the request must show
(predicates over messages, offered tools and kind) and what the "model" decides (a reply envelope or an error).

Production loops catch model exceptions (an outside records `model_unreachable`), so a mismatch raised from
`chat` could be swallowed. Every mismatch, unexpected call and exhausted script is therefore also recorded as a
sticky failure; `assert_complete()` fails the scenario on any recorded failure or unconsumed step.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

Request = dict  # {"messages": [...], "tools": [...] | None, "kind": str, "options": {...}}
Predicate = Callable[[Request], Optional[str]]  # None when it holds; otherwise a description of what is wrong


class ScriptMismatch(AssertionError):
    """The production code made a model request the scenario's script did not expect."""


# Predicates. Each returns None when the request satisfies it, else a readable reason.

def _text(request: Request) -> str:
    parts = []
    for m in request["messages"]:
        content = m.get("content")
        parts.append(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))
    return "\n".join(parts)


def text_contains(fragment: str) -> Predicate:
    """The request's messages contain `fragment` somewhere (any role)."""
    return lambda r: None if fragment in _text(r) else f"request text lacks {fragment!r}"


def text_lacks(fragment: str) -> Predicate:
    return lambda r: None if fragment not in _text(r) else f"request text unexpectedly contains {fragment!r}"


def offers_tool(name: str) -> Predicate:
    def check(r: Request) -> Optional[str]:
        names = [t["function"]["name"] for t in (r["tools"] or [])]
        return None if name in names else f"tool {name!r} not offered (offered: {names})"
    return check


def withholds_tool(name: str) -> Predicate:
    def check(r: Request) -> Optional[str]:
        names = [t["function"]["name"] for t in (r["tools"] or [])]
        return None if name not in names else f"tool {name!r} offered but should not be"
    return check


def kind_is(kind: str) -> Predicate:
    return lambda r: None if r["kind"] == kind else f"kind is {r['kind']!r}, expected {kind!r}"


def last_message(role: str, contains: Optional[str] = None) -> Predicate:
    def check(r: Request) -> Optional[str]:
        last = r["messages"][-1] if r["messages"] else {}
        if last.get("role") != role:
            return f"last message role is {last.get('role')!r}, expected {role!r}"
        if contains is not None and contains not in (last.get("content") or ""):
            return f"last {role} message lacks {contains!r}"
        return None
    return check


# Model decisions.

def answer(text: str) -> dict:
    """The model answers in text and calls no tool."""
    return {"message": {"content": text, "tool_calls": []}}


def calls(*tool_calls: tuple) -> dict:
    """The model calls tools: each item is (name, arguments dict)."""
    return {"message": {"content": "", "tool_calls": [
        {"id": f"call-{name}-{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        for i, (name, args) in enumerate(tool_calls)]}}


@dataclass
class Step:
    """One scripted model call: what the request must show, and what the model decides (or the error raised)."""
    name: str
    decision: Optional[dict] = None
    expect: list = field(default_factory=list)
    error: Optional[Exception] = None
    route: str = "scripted/fixture/model"
    cost_usd: float = 0.0
    usage: dict = field(default_factory=lambda: {"prompt_tokens": 0, "completion_tokens": 0})


class ScriptedModel:
    """A `ModelClient`-shaped scripted model for one scenario. Nothing it returns is a live model's judgment."""

    def __init__(self, scenario: str, steps: list, *, pointers: Optional[dict] = None, spend: Optional[dict] = None,
                 analysis_kinds: Optional[dict] = None) -> None:
        self.scenario, self.steps = scenario, list(steps)
        self.requests: list = []
        self.failures: list = []
        self._pointers = pointers or {"pointers": {}, "analyses": {}, "how_to_change": "(scripted fixture)"}
        self._spend = spend or {"text": "scripted fixture: no spend", "numbers": {}}
        self._kinds = analysis_kinds or {"kinds": {}, "not_set": []}
        self._next_call = 1

    def _fail(self, text: str) -> ScriptMismatch:
        self.failures.append(text)
        return ScriptMismatch(f"[{self.scenario}] {text}")

    def chat(self, messages: list, tools: Optional[list] = None, kind: str = "chat", **options: Any) -> dict:
        request = {"messages": json.loads(json.dumps(messages, default=str)), "tools": tools, "kind": kind,
                   "options": options}
        self.requests.append(request)
        index = len(self.requests)
        if not self.steps:
            raise self._fail(f"unexpected model request #{index} (kind {kind!r}): the script is exhausted")
        step = self.steps.pop(0)
        if (step.decision is None) == (step.error is None):
            raise self._fail(f"step {step.name!r} (request #{index}) is malformed: give exactly one of "
                             "decision or error")
        reasons = []
        for check in step.expect:
            try:
                why = check(request)
            except Exception as e:  # a predicate that cannot evaluate is a failure, never a pass
                why = f"predicate {getattr(check, '__name__', check)!r} raised {type(e).__name__}: {e}"
            if why is not None:
                reasons.append(why)
        if reasons:
            raise self._fail(f"step {step.name!r} (request #{index}) did not match: " + "; ".join(reasons))
        if step.error is not None:
            raise step.error  # an intentional, scripted error: not a harness failure
        try:
            message = json.loads(json.dumps(step.decision["message"]))
            for call in message.get("tool_calls") or []:
                # Invocation IDs are qualified by model request, so repeated tool calls across rounds never alias.
                call["id"] = f"r{index}-{call['id']}"
        except Exception as e:
            raise self._fail(f"step {step.name!r} (request #{index}) has an unusable decision: "
                             f"{type(e).__name__}: {e}")
        call_id = self._next_call
        self._next_call += 1
        return {**step.decision, "message": message, "call_id": call_id, "route": step.route,
                "fallback_used": False, "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
                "usage": dict(step.usage), "cost_usd": step.cost_usd}

    def pointers(self) -> dict:
        return self._pointers

    def spend(self) -> dict:
        return self._spend

    def analysis_kinds(self) -> dict:
        return self._kinds

    def __getattr__(self, name: str):
        # Any other model API use (probe, replay, set_pointer, record_query, ...) is unscripted: fail loudly.
        if name.startswith("_"):
            raise AttributeError(name)

        def unscripted(*args, **kwargs):
            raise self._fail(f"unscripted model API call {name!r}")
        return unscripted

    def assert_complete(self) -> None:
        """Fails unless every scripted step was consumed and no mismatch, unexpected call or unscripted use
        occurred, even if the production code caught the exception at the time."""
        problems = list(self.failures)
        if self.steps:
            problems.append(f"{len(self.steps)} scripted step(s) never requested: {[s.name for s in self.steps]}")
        if problems:
            raise AssertionError(f"[{self.scenario}] " + " | ".join(problems))
