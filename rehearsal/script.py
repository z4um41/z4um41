"""Rehearsal scripts (scripted-mock-tools, ratified 2026-11-15).

A script fixes, before a rehearsal starts, every answer the "model" will give the rehearsing being: per side, in
order, each step either labelled text or tool calls with exact arguments. A step may also state what the request
must show (`expect`), so a rehearsal proves the being asked what the script assumed. A script that names a tool
without a fixture is refused before the rehearsal starts.

    {"being": "skywatch",
     "about": "what this rehearsal shows",
     "sides": {"inside": [{"expect": {"contains": ["..."], "offers": ["read_store"], "last_role": "user"},
                           "calls": [{"name": "read_store", "arguments": {"sql": "SELECT 1"}}]},
                          {"say": "..."}],
               "outside": [...]}}
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

# Tools that have a fixture in rehearsal mode, by side. A scripted call to anything else is refused at open.
FIXTURE_TOOLS = {
    "inside": {"read_store", "schedule", "cancel_schedule",
               "ask_outside", "send_matrix", "update_self", "recall", "search_memory"},
    "outside": {"message_inside", "read_dialogue", "update_self", "numbers", "sky_now", "query", "describe_data",
                "receiver_status", "set_watch", "list_watches", "remove_watch", "find_in_archive",
                "read_archive_item", "read_lifecycle", "propose_plan"},
}
EXPECT_KEYS = {"contains", "lacks", "offers", "withholds", "last_role", "kind"}
LABEL = "[rehearsal script {script} {side} step {step}]"


class ScriptError(ValueError):
    """The script is malformed or names a tool without a fixture; the rehearsal does not start."""


def canonical(script: dict) -> bytes:
    return json.dumps(script, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256(script: dict) -> str:
    return hashlib.sha256(canonical(script)).hexdigest()


def validate(script: Any) -> dict:
    """Returns the script if it is well formed and every scripted tool has a fixture; raises ScriptError."""
    if not isinstance(script, dict) or set(script) - {"being", "about", "sides"} or "being" not in script \
            or "sides" not in script:
        raise ScriptError("a script has being, sides and optionally about, nothing else")
    if not isinstance(script["being"], str) or not script["being"]:
        raise ScriptError("being must be a being's name")
    sides = script["sides"]
    if not isinstance(sides, dict) or not sides or set(sides) - set(FIXTURE_TOOLS):
        raise ScriptError(f"sides must be a non-empty object with keys from {sorted(FIXTURE_TOOLS)}")
    for side, steps in sides.items():
        if not isinstance(steps, list) or not steps:
            raise ScriptError(f"{side}: steps must be a non-empty list")
        for i, step in enumerate(steps):
            where = f"{side} step {i}"
            if not isinstance(step, dict) or set(step) - {"expect", "say", "calls", "note"}:
                raise ScriptError(f"{where}: a step has expect, say or calls, and an optional note")
            if ("say" in step) == ("calls" in step):
                raise ScriptError(f"{where}: give exactly one of say or calls")
            if "say" in step and (not isinstance(step["say"], str) or not step["say"]):
                raise ScriptError(f"{where}: say must be non-empty text")
            if "calls" in step:
                calls = step["calls"]
                if not isinstance(calls, list) or not calls:
                    raise ScriptError(f"{where}: calls must be a non-empty list")
                for call in calls:
                    if not isinstance(call, dict) or set(call) != {"name", "arguments"} \
                            or not isinstance(call["arguments"], dict):
                        raise ScriptError(f"{where}: each call has exactly name and arguments (an object)")
                    if call["name"] not in FIXTURE_TOOLS[side]:
                        raise ScriptError(f"{where}: {call['name']!r} has no {side} fixture; a rehearsal runs "
                                          f"only fixture tools")
            expect = step.get("expect", {})
            if not isinstance(expect, dict) or set(expect) - EXPECT_KEYS:
                raise ScriptError(f"{where}: expect takes {sorted(EXPECT_KEYS)}")
            for key in ("contains", "lacks", "offers", "withholds"):
                if key in expect and (not isinstance(expect[key], list)
                                      or not all(isinstance(x, str) and x for x in expect[key])):
                    raise ScriptError(f"{where}: expect.{key} must be a list of non-empty strings")
    return script


def _text(messages: list) -> str:
    out = []
    for m in messages:
        c = m.get("content")
        out.append(c if isinstance(c, str) else json.dumps(c, ensure_ascii=False))
    return "\n".join(out)


def check(step: dict, kind: str, messages: list, offered: list[str]) -> Optional[str]:
    """None when the request meets the step's expectations; otherwise what is wrong."""
    expect = step.get("expect", {})
    text = _text(messages)
    for fragment in expect.get("contains", []):
        if fragment not in text:
            return f"the request lacks {fragment!r}"
    for fragment in expect.get("lacks", []):
        if fragment in text:
            return f"the request contains {fragment!r}"
    for name in expect.get("offers", []):
        if name not in offered:
            return f"the request does not offer {name!r} (offered: {offered})"
    for name in expect.get("withholds", []):
        if name in offered:
            return f"the request offers {name!r}"
    if "last_role" in expect and (messages[-1].get("role") if messages else None) != expect["last_role"]:
        return f"the last message is from {messages[-1].get('role') if messages else None!r}, " \
               f"not {expect['last_role']!r}"
    if "kind" in expect and kind != expect["kind"]:
        return f"the call is kind {kind!r}, not {expect['kind']!r}"
    return None


def answer_body(script_sha256: str, side: str, index: int, step: dict, model: str, messages: list) -> dict:
    """An OpenAI-shaped chat completion carrying the step's answer, labelled as a rehearsal. It depends only on the
    script, the step and the request, never on which run asked, so a repeated run gets identical answers; the run's
    own identity is in the rehearsal record."""
    script = script_sha256[:12]
    label = LABEL.format(script=script, side=side, step=index)
    if "say" in step:
        message = {"role": "assistant", "content": f"{label} {step['say']}"}
        finish = "stop"
    else:
        message = {"role": "assistant", "content": label, "tool_calls": [
            {"id": f"rehearsal-{script}-{side}-{index}-{n}", "type": "function",
             "function": {"name": c["name"], "arguments": json.dumps(c["arguments"], ensure_ascii=False)}}
            for n, c in enumerate(step["calls"])]}
        finish = "tool_calls"
    prompt = len(_text(messages)) // 4
    completion = len(json.dumps(message, ensure_ascii=False)) // 4
    return {"id": f"rehearsal-{script}-{side}-{index}", "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion,
                      "total_tokens": prompt + completion, "estimated": True}}
