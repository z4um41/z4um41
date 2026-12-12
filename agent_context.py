"""Four logical context fields for insides and owned reference outsides.

Callers supply state and retrieval results; this module performs no inference,
retrieval or world access. It never turns old prompt prose into self-authorship.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path


FIELDS = ("self", "situation", "tools", "results")


def assemble(*, self_text: str, situation: dict, tools: list, results: list) -> dict:
    """Snapshot the four fields without rewriting messages or inventing defaults."""
    if not isinstance(self_text, str):
        raise ValueError("self must be one text value")
    if not isinstance(situation, dict) or not isinstance(tools, list) or not isinstance(results, list):
        raise ValueError("situation must be an object; tools and results must be lists")
    names = []
    for tool in tools:
        if not isinstance(tool, dict) or tool.get("type") != "function":
            raise ValueError("each tool must be a function definition")
        fn = tool.get("function")
        if (not isinstance(fn, dict) or not isinstance(fn.get("name"), str) or not fn["name"]
                or not isinstance(fn.get("description"), str)
                or not isinstance(fn.get("parameters"), dict)):
            raise ValueError("a tool needs its name, description and parameter schema")
        names.append(fn["name"])
    if len(names) != len(set(names)):
        raise ValueError("tool names must be unique")
    ids = set()
    for result in results:
        if (not isinstance(result, dict) or not isinstance(result.get("invocation_id"), str)
                or not result["invocation_id"] or not isinstance(result.get("tool"), str)
                or not result["tool"] or result.get("status") not in ("ok", "error", "unknown")
                or "output" not in result):
            raise ValueError("each result needs invocation_id, tool, status and output")
        if result["invocation_id"] in ids:
            raise ValueError("a tool invocation has more than one result")
        ids.add(result["invocation_id"])
    value = {"self": self_text, "situation": situation, "tools": tools, "results": results}
    # Fail on non-JSON state instead of replacing it with ambiguous string output.
    json.dumps(value, allow_nan=False)
    return copy.deepcopy(value)


def messages(context: dict) -> list[dict]:
    """One inspectable JSON payload; native tools are the same tools field.

    The runtime passes context['tools'] to ModelClient.chat. No legacy prompt is
    implicitly added here. Provider-specific adaptations must retain this shape.
    """
    if set(context) != set(FIELDS):
        raise ValueError("context must contain exactly self, situation, tools and results")
    checked = assemble(self_text=context["self"], situation=context["situation"],
                       tools=context["tools"], results=context["results"])
    return [{"role": "user", "content": json.dumps(checked, ensure_ascii=False, allow_nan=False)}]


def inspect_messages(sent: list[dict]) -> dict:
    """Read the production serialization in deterministic harness predicates."""
    if len(sent) != 1 or sent[0].get("role") != "user":
        raise ValueError("expected one four-field context message")
    context = json.loads(sent[0]["content"])
    messages(context)  # Enforce the same shape on reads as on writes.
    return context


class SelfDescription:
    """A single worker's explicitly initialized, identity-bound self value.

    Each side receives a distinct path. Missing state is an initialization error,
    not an invitation to invent a biography from a prompt. This is ordinary
    internal memory, not a secret store or an authorization source.
    """

    def __init__(self, path: Path, being: str, side: str):
        if not isinstance(being, str) or not being or side not in ("inside", "outside"):
            raise ValueError("self identity requires a being and inside/outside side")
        self.path, self.being, self.side = Path(path), being, side

    def read(self) -> str:
        record = json.loads(self.path.read_text(encoding="utf-8"))
        if (set(record) != {"being", "side", "text"} or record["being"] != self.being
                or record["side"] != self.side or not isinstance(record["text"], str)):
            raise ValueError("self description does not match this being and side")
        return record["text"]

    def initialize(self, text: str) -> None:
        """Explicit birth/migration input; never overwrite an existing self."""
        self._write(text, initial=True)

    def update(self, text: str) -> None:
        self.read()  # Refuse missing, corrupt or substituted identity before editing.
        self._write(text, initial=False)

    def _write(self, text: str, *, initial: bool) -> None:
        if not isinstance(text, str):
            raise ValueError("self must be one text value")
        record = json.dumps({"being": self.being, "side": self.side, "text": text}, ensure_ascii=False)
        # Publish a complete file atomically. A failed write preserves prior state.
        fd, name = tempfile.mkstemp(prefix=self.path.name + ".", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(record)
                stream.flush()
                os.fsync(stream.fileno())
            if initial:
                os.link(name, self.path)  # Atomic no-clobber initialization.
            else:
                os.replace(name, self.path)
            directory = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(name):
                os.unlink(name)
