"""OpenInference spans over OTLP/HTTP, with no OpenTelemetry SDK.

`SpanEmitter` sends each span to one destination: an OTLP collector, a callable, or a JSONL file. Emission is
best-effort: a telemetry failure is logged and counted in `SpanEmitter.failures`, and never reaches the caller.

Spans carry complete prompts and outputs. Point the emitter only at a destination allowed to hold them.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import secrets
import struct
from typing import Any, Callable, Literal, Mapping, Optional, Sequence
from urllib.parse import unquote, urlsplit

import httpx

log = logging.getLogger(__name__)

SCOPE = "decision-point-adapter"
SpanKind = Literal["CHAIN", "LLM", "TOOL", "EVALUATOR"]
Protocol = Literal["http/json", "http/protobuf"]
CONTENT_TYPES = {"http/json": "application/json", "http/protobuf": "application/x-protobuf"}
OTLP_INTERNAL, OTLP_CLIENT = 1, 3
OTLP_OK, OTLP_ERROR = 1, 2


def new_trace_id() -> str:
    return secrets.token_hex(16)


def new_span_id() -> str:
    return secrets.token_hex(8)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def _mime(value: Any) -> str:
    return "text/plain" if isinstance(value, str) else "application/json"


@dataclass
class DecisionSpan:
    """One decision, rung attempt, or judgment. A field left as None is absent from the exported span."""

    name: str
    kind: SpanKind
    point: str
    policy_version: str
    trace_id: str
    span_id: str
    parent_span_id: Optional[str] = None
    start_ns: int = 0
    latency_ms: float = 0.0
    rung: Optional[int] = None
    rung_kind: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    context_recipe: Any = None
    system: Optional[str] = None
    messages: Sequence[Mapping[str, str]] = ()
    params: Optional[Mapping[str, Any]] = None
    input: Any = None
    output: Any = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    cost_usd: Optional[float] = None
    confidence: Optional[float] = None
    outcome: Optional[str] = None
    reason: Optional[str] = None
    score: Optional[float] = None
    error: Optional[str] = None

    def attributes(self) -> dict[str, Any]:
        """OpenInference attributes, plus the decision attributes that OpenInference does not define."""
        out: dict[str, Any] = {
            "openinference.span.kind": self.kind,
            "decision.point": self.point,
            "decision.policy_version": self.policy_version,
            "decision.rung": self.rung,
            "decision.rung_kind": self.rung_kind,
            "decision.outcome": self.outcome,
            "decision.reason": self.reason,
            "decision.confidence": self.confidence,
            "decision.judgment.score": self.score,
            "context.recipe": None if self.context_recipe is None else _text(self.context_recipe),
            "llm.provider": self.provider,
            "llm.model_name": self.model,
            "llm.invocation_parameters": None if self.params is None else _text(dict(self.params)),
            "llm.token_count.prompt": self.prompt_tokens,
            "llm.token_count.completion": self.completion_tokens,
            "llm.cost.total": self.cost_usd,
            "cost_usd": self.cost_usd,
            "latency_ms": self.latency_ms,
        }
        if self.prompt_tokens is not None and self.completion_tokens is not None:
            out["llm.token_count.total"] = self.prompt_tokens + self.completion_tokens
        if self.input is not None:
            out["input.value"], out["input.mime_type"] = _text(self.input), _mime(self.input)
        if self.output is not None:
            out["output.value"], out["output.mime_type"] = _text(self.output), _mime(self.output)
        system = [{"role": "system", "content": self.system}] if self.system else []
        for i, message in enumerate([*system, *self.messages]):
            out[f"llm.input_messages.{i}.message.role"] = message["role"]
            out[f"llm.input_messages.{i}.message.content"] = message["content"]
        if self.kind == "LLM" and self.output is not None:
            out["llm.output_messages.0.message.role"] = "assistant"
            out["llm.output_messages.0.message.content"] = _text(self.output)
        return {key: value for key, value in out.items() if value is not None}

    def to_otlp(self) -> dict[str, Any]:
        span: dict[str, Any] = {
            "traceId": self.trace_id,
            "spanId": self.span_id,
            "name": self.name,
            "kind": OTLP_CLIENT if self.kind == "LLM" else OTLP_INTERNAL,
            "startTimeUnixNano": str(self.start_ns),
            "endTimeUnixNano": str(self.start_ns + int(self.latency_ms * 1_000_000)),
            "attributes": _key_values(self.attributes()),
            "status": {"code": OTLP_ERROR, "message": self.error} if self.error else {"code": OTLP_OK},
        }
        if self.parent_span_id:
            span["parentSpanId"] = self.parent_span_id
        return span


def _any_value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}  # OTLP JSON writes 64-bit integers as strings.
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": _text(value)}


def _key_values(attributes: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{"key": key, "value": _any_value(value)} for key, value in attributes.items()]


def export_request(span: DecisionSpan, service_name: str) -> dict[str, Any]:
    """The OTLP ExportTraceServiceRequest for one span, in its JSON form."""
    return {"resourceSpans": [{
        "resource": {"attributes": _key_values({"service.name": service_name})},
        "scopeSpans": [{"scope": {"name": SCOPE}, "spans": [span.to_otlp()]}],
    }]}


# The protobuf form of the same request, for collectors that refuse OTLP JSON. Field numbers come from the OTLP
# trace/v1, common/v1 and resource/v1 definitions.

def _varint(n: int) -> bytes:
    n &= (1 << 64) - 1
    out = bytearray()
    while n > 0x7F:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _int_field(number: int, value: int) -> bytes:
    return _varint(number << 3) + _varint(value)


def _bytes_field(number: int, value: bytes | str) -> bytes:
    data = value.encode() if isinstance(value, str) else value
    return _varint(number << 3 | 2) + _varint(len(data)) + data


def _pb_attributes(number: int, attributes: Sequence[Mapping[str, Any]]) -> bytes:
    out = b""
    for attribute in attributes:
        (kind, value), = attribute["value"].items()
        if kind == "stringValue":
            encoded = _bytes_field(1, value)
        elif kind == "boolValue":
            encoded = _int_field(2, int(value))
        elif kind == "intValue":
            encoded = _int_field(3, int(value))
        else:
            encoded = _varint(4 << 3 | 1) + struct.pack("<d", value)
        out += _bytes_field(number, _bytes_field(1, attribute["key"]) + _bytes_field(2, encoded))
    return out


def _pb_span(span: Mapping[str, Any]) -> bytes:
    status = span["status"]
    parent = span.get("parentSpanId")
    return b"".join([
        _bytes_field(1, bytes.fromhex(span["traceId"])),
        _bytes_field(2, bytes.fromhex(span["spanId"])),
        _bytes_field(4, bytes.fromhex(parent)) if parent else b"",
        _bytes_field(5, span["name"]),
        _int_field(6, span["kind"]),
        _varint(7 << 3 | 1) + struct.pack("<Q", int(span["startTimeUnixNano"])),
        _varint(8 << 3 | 1) + struct.pack("<Q", int(span["endTimeUnixNano"])),
        _pb_attributes(9, span["attributes"]),
        _bytes_field(15, _bytes_field(2, status.get("message", "")) + _int_field(3, status["code"])),
    ])


def to_protobuf(request: Mapping[str, Any]) -> bytes:
    """Encode an `export_request` as a binary ExportTraceServiceRequest."""
    out = b""
    for resource_spans in request["resourceSpans"]:
        body = _bytes_field(1, _pb_attributes(1, resource_spans["resource"]["attributes"]))
        for scope_spans in resource_spans["scopeSpans"]:
            scope = _bytes_field(1, _bytes_field(1, scope_spans["scope"]["name"]))
            body += _bytes_field(2, scope + b"".join(_bytes_field(2, _pb_span(s)) for s in scope_spans["spans"]))
        out += _bytes_field(1, body)
    return out


def jsonl_sink(path: str | Path) -> Callable[[dict[str, Any]], None]:
    """A sink that appends each export request to `path` as one JSON line."""
    def write(request: dict[str, Any]) -> None:
        with open(path, "a", encoding="utf-8") as file:
            file.write(json.dumps(request, ensure_ascii=False) + "\n")
    return write


class SpanEmitter:
    """Send spans to `endpoint` (a full OTLP traces URL) or to `sink`. With neither, `emit` does nothing.

    A sink runs inline. An endpoint is called from a background task, so a slow collector does not delay a
    decision; call `aclose` before the event loop ends or the spans still in flight are lost.
    """

    def __init__(self, endpoint: Optional[str] = None, *, sink: Optional[Callable[[dict[str, Any]], Any]] = None,
                 headers: Optional[Mapping[str, str]] = None, protocol: Protocol = "http/json",
                 service_name: str = SCOPE, timeout_s: float = 10.0, max_pending: int = 1000,
                 transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        if endpoint and sink:
            raise ValueError("Give SpanEmitter an endpoint or a sink, not both")
        if protocol not in CONTENT_TYPES:
            raise ValueError(f"OTLP protocol must be one of {sorted(CONTENT_TYPES)}, got {protocol!r}")
        self.endpoint, self.protocol, self.service_name = endpoint, protocol, service_name
        self.failures = 0
        self._sink, self._max_pending = sink, max_pending
        self._headers = {**(headers or {}), "content-type": CONTENT_TYPES[protocol]}
        self._client = httpx.AsyncClient(transport=transport, timeout=timeout_s) if endpoint else None
        self._pending: set[asyncio.Task[None]] = set()

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ, *,
                 transport: Optional[httpx.AsyncBaseTransport] = None) -> "SpanEmitter":
        """Configure from the standard OTEL_* variables.

        `OTEL_EXPORTER_OTLP_ENDPOINT` is a base URL, to which `/v1/traces` is added, or a `file://` URL of a JSONL
        file. `OTEL_EXPORTER_OTLP_HEADERS` holds credentials as `name=value,name=value`.
        `OTEL_EXPORTER_OTLP_PROTOCOL` is `http/json` or `http/protobuf`. `OTEL_SERVICE_NAME` names the service.
        """
        base = env.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
        service_name = env.get("OTEL_SERVICE_NAME") or SCOPE
        if not base:
            return cls(service_name=service_name)
        if base.startswith("file://"):
            return cls(sink=jsonl_sink(unquote(urlsplit(base).path)), service_name=service_name)
        headers = {}
        for pair in filter(None, env.get("OTEL_EXPORTER_OTLP_HEADERS", "").split(",")):
            name, separator, value = pair.partition("=")
            if not separator:
                raise ValueError("OTEL_EXPORTER_OTLP_HEADERS must be name=value pairs separated by commas")
            headers[name.strip()] = unquote(value.strip())
        return cls(base.rstrip("/") + "/v1/traces", headers=headers, service_name=service_name, transport=transport,
                   protocol=env.get("OTEL_EXPORTER_OTLP_PROTOCOL") or "http/json")  # type: ignore[arg-type]

    def emit(self, span: DecisionSpan) -> None:
        """Export `span`. Never raises."""
        try:
            if self._sink is not None:
                self._sink(export_request(span, self.service_name))
            elif self._client is not None:
                if len(self._pending) >= self._max_pending:
                    raise RuntimeError(f"{self._max_pending} exports are already waiting; span dropped")
                request = export_request(span, self.service_name)
                task = asyncio.get_running_loop().create_task(self._post(request))
                self._pending.add(task)
                task.add_done_callback(self._pending.discard)
        except Exception as exc:
            self._failed(exc)

    async def _post(self, request: dict[str, Any]) -> None:
        try:
            content = (json.dumps(request, ensure_ascii=False).encode() if self.protocol == "http/json"
                       else to_protobuf(request))
            answer = await self._client.post(self.endpoint, content=content, headers=self._headers)
            if answer.status_code == 415 and self.protocol == "http/json":
                raise RuntimeError("the collector refuses OTLP JSON; set OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf")
            if not answer.is_success:
                raise RuntimeError(f"the collector answered HTTP {answer.status_code}: {answer.text[:500]}")
        except Exception as exc:
            self._failed(exc)

    def _failed(self, exc: Exception) -> None:
        self.failures += 1
        log.warning("Span export failed (%d so far): %s: %s", self.failures, type(exc).__name__, exc)

    async def flush(self) -> None:
        """Wait for every export in flight."""
        while self._pending:
            await asyncio.gather(*self._pending)

    async def aclose(self) -> None:
        await self.flush()
        if self._client is not None:
            await self._client.aclose()
