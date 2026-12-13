"""Provider-agnostic Cost-Floor Dial: deterministic code first ($0), model rungs only on explicit escalation.

Every request enters at the cheapest rung (Rung 0 deterministic functions, zero inference, $0.00) and
escalates to the next cheapest rung ONLY when a rung explicitly raises `EscalationNeeded`. Cheaper
rungs are never silently skipped, and non-escalation errors propagate rather than falling through.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal
import inspect
import math
from typing import Any, Callable, Literal, Optional, Sequence, Union

RungKind = Literal["deterministic", "local_model", "micro_model", "mid_model", "frontier_model"]

RUNG_KIND_ORDER: tuple[RungKind, ...] = (
    "deterministic",
    "local_model",
    "micro_model",
    "mid_model",
    "frontier_model",
)
RUNG_KIND_RANK: dict[str, int] = {kind: idx for idx, kind in enumerate(RUNG_KIND_ORDER)}

_RUNG_SEPARATOR = " -> "


class EscalationNeeded(Exception):
    """Explicit signal from a dial rung that it cannot resolve the payload confidently and the dial
    should escalate to the next cheapest rung."""

    def __init__(self, reason: str, *, detail: Optional[dict[str, Any]] = None) -> None:
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("EscalationNeeded requires a non-empty reason")
        super().__init__(reason)
        self.reason = reason.strip()
        self.detail = detail


class DialExhaustedError(Exception):
    """Raised when every rung on a CostFloorDial explicitly declined via EscalationNeeded."""

    def __init__(self, reasons: Sequence[tuple[str, str]], message: Optional[str] = None) -> None:
        self.reasons: tuple[tuple[str, str], ...] = tuple(reasons)
        if message is None:
            if self.reasons:
                trail = "; ".join(f"{name}: {reason}" for name, reason in self.reasons)
                message = f"All dial rungs declined ({trail})"
            else:
                message = "CostFloorDial has no rungs to evaluate"
        super().__init__(message)


def _format_cost(cost: float) -> str:
    if cost == 0.0:
        return "0"
    rendered = format(Decimal(str(cost)).normalize(), "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


@dataclass(frozen=True)
class DialRung:
    """One explicit tier on a CostFloorDial."""

    name: str
    kind: RungKind
    provider: Optional[str] = None
    model: Optional[str] = None
    estimated_cost_usd_per_call: float = 0.0
    handler: Optional[Callable[[Any], Any]] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("DialRung.name must be a non-empty string")
        if any(sep in self.name for sep in ("->", "=", "@", ":")):
            raise ValueError(f"DialRung.name {self.name!r} cannot contain '->', '=', '@', or ':'")
        if self.kind not in RUNG_KIND_RANK:
            raise ValueError(f"DialRung.kind must be one of {RUNG_KIND_ORDER}, got {self.kind!r}")
        if not isinstance(self.estimated_cost_usd_per_call, (int, float)) or isinstance(
            self.estimated_cost_usd_per_call, bool
        ):
            raise ValueError("DialRung.estimated_cost_usd_per_call must be a finite non-negative number")
        cost = float(self.estimated_cost_usd_per_call)
        if not math.isfinite(cost) or cost < 0.0:
            raise ValueError(f"DialRung.estimated_cost_usd_per_call must be finite and >= 0.0, got {cost!r}")
        if self.kind == "deterministic" and cost != 0.0:
            raise ValueError("Deterministic rungs must have estimated_cost_usd_per_call == 0.0")
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "estimated_cost_usd_per_call", cost)
        if self.provider is not None:
            provider = self.provider.strip()
            object.__setattr__(self, "provider", provider or None)
        if self.model is not None:
            model = self.model.strip()
            object.__setattr__(self, "model", model or None)
        if self.handler is not None and not callable(self.handler):
            raise TypeError(f"DialRung.handler for {self.name!r} must be callable")

    def to_profile_token(self) -> str:
        """Compact lossless label fragment for Matrix profiles and dossiers."""
        head = f"{self.kind}:{self.name}"
        if self.kind == "deterministic":
            return head
        route = ""
        if self.provider is not None or self.model is not None:
            route = f"={self.provider or ''}/{self.model or ''}"
        return f"{head}{route}@{_format_cost(self.estimated_cost_usd_per_call)}"

    def to_spec(self) -> dict[str, Any]:
        """Structured JSON-serializable representation of this rung."""
        return {
            "name": self.name,
            "kind": self.kind,
            "provider": self.provider,
            "model": self.model,
            "estimated_cost_usd_per_call": self.estimated_cost_usd_per_call,
        }

    @classmethod
    def from_profile_token(
        cls,
        token: str,
        *,
        handler: Optional[Callable[[Any], Any]] = None,
    ) -> "DialRung":
        raw = token.strip()
        if ":" not in raw:
            raise ValueError(f"Invalid dial rung token {token!r}: missing '<kind>:<name>'")
        kind_part, rest = raw.split(":", 1)
        kind = kind_part.strip()
        if kind not in RUNG_KIND_RANK:
            raise ValueError(f"Unknown dial rung kind {kind!r} in token {token!r}")

        cost = 0.0
        if "@" in rest:
            rest, cost_str = rest.rsplit("@", 1)
            try:
                cost = float(cost_str.strip())
            except ValueError as exc:
                raise ValueError(f"Invalid cost {cost_str!r} in token {token!r}") from exc

        provider: Optional[str] = None
        model: Optional[str] = None
        if "=" in rest:
            name_part, route_part = rest.split("=", 1)
            if "/" in route_part:
                prov_part, model_part = route_part.split("/", 1)
                provider = prov_part.strip() or None
                model = model_part.strip() or None
            else:
                model = route_part.strip() or None
        else:
            name_part = rest

        return cls(
            name=name_part.strip(),
            kind=kind,  # type: ignore[arg-type]
            provider=provider,
            model=model,
            estimated_cost_usd_per_call=0.0 if kind == "deterministic" else cost,
            handler=handler,
        )

    @classmethod
    def from_spec(
        cls,
        spec: dict[str, Any],
        *,
        handler: Optional[Callable[[Any], Any]] = None,
    ) -> "DialRung":
        if not isinstance(spec, dict):
            raise ValueError(f"DialRung spec must be a dict, got {type(spec).__name__}")
        return cls(
            name=spec["name"],
            kind=spec["kind"],
            provider=spec.get("provider"),
            model=spec.get("model"),
            estimated_cost_usd_per_call=spec.get("estimated_cost_usd_per_call", 0.0),
            handler=handler if handler is not None else spec.get("handler"),
        )


@dataclass(frozen=True)
class DialOutcome:
    """Structured result of resolving a payload through a CostFloorDial."""

    value: Any
    rung_name: str
    rung_kind: RungKind
    provider: Optional[str]
    model: Optional[str]
    escalated_from: list[str]
    inference_skipped: bool
    escalation_reasons: dict[str, str] = field(default_factory=dict)


class CostFloorDial:
    """Ordered escalation ladder that runs $0 deterministic rungs before any model inference."""

    def __init__(self, rungs: Sequence[DialRung]) -> None:
        if not rungs:
            raise ValueError("CostFloorDial requires at least one DialRung")
        seen: set[str] = set()
        indexed: list[tuple[int, DialRung]] = []
        for idx, rung in enumerate(rungs):
            if not isinstance(rung, DialRung):
                raise TypeError(f"Expected DialRung, got {type(rung).__name__}")
            if rung.name in seen:
                raise ValueError(f"Duplicate DialRung name {rung.name!r}")
            seen.add(rung.name)
            indexed.append((idx, rung))

        indexed.sort(
            key=lambda pair: (
                0 if pair[1].kind == "deterministic" else 1,
                pair[1].estimated_cost_usd_per_call,
                RUNG_KIND_RANK[pair[1].kind],
                pair[0],
            )
        )
        self._rungs: tuple[DialRung, ...] = tuple(rung for _, rung in indexed)

    @property
    def rungs(self) -> tuple[DialRung, ...]:
        """Rungs in strict ascending evaluation order (deterministic first, then cheapest cost)."""
        return self._rungs

    async def resolve(self, payload: Any) -> DialOutcome:
        """Evaluate rungs strictly in ascending cost order, escalating only on EscalationNeeded."""
        escalated_from: list[str] = []
        escalation_reasons: dict[str, str] = {}
        declined: list[tuple[str, str]] = []

        for rung in self._rungs:
            if rung.handler is None:
                raise RuntimeError(
                    f"Dial rung {rung.name!r} ({rung.kind}) has no executable handler; "
                    "cheaper rungs cannot be silently skipped"
                )
            try:
                result = rung.handler(payload)
                if inspect.isawaitable(result):
                    result = await result
            except EscalationNeeded as esc:
                escalated_from.append(rung.name)
                escalation_reasons[rung.name] = esc.reason
                declined.append((rung.name, esc.reason))
                continue

            return DialOutcome(
                value=result,
                rung_name=rung.name,
                rung_kind=rung.kind,
                provider=rung.provider,
                model=rung.model,
                escalated_from=escalated_from,
                inference_skipped=(rung.kind == "deterministic"),
                escalation_reasons=escalation_reasons,
            )

        raise DialExhaustedError(declined)

    def resolve_sync(self, payload: Any) -> DialOutcome:
        """Synchronous helper for callers using CostFloorDial outside an async event loop."""
        return asyncio.run(self.resolve(payload))

    def to_profile_label(self) -> str:
        """Compact single-line serialization suitable for Matrix user profiles and dossiers."""
        return _RUNG_SEPARATOR.join(rung.to_profile_token() for rung in self._rungs)

    def to_profile_spec(self) -> dict[str, Any]:
        """Structured dictionary representation for Matrix user dossiers."""
        return {
            "label": self.to_profile_label(),
            "rungs": [rung.to_spec() for rung in self._rungs],
            "has_deterministic_floor": any(r.kind == "deterministic" for r in self._rungs),
            "min_cost_usd_per_call": self._rungs[0].estimated_cost_usd_per_call,
            "max_cost_usd_per_call": self._rungs[-1].estimated_cost_usd_per_call,
        }

    @classmethod
    def from_profile_spec(
        cls,
        spec: Union["CostFloorDial", str, dict[str, Any], Sequence[dict[str, Any]]],
        *,
        handlers: Optional[dict[str, Callable[[Any], Any]]] = None,
    ) -> "CostFloorDial":
        """Reconstruct a CostFloorDial from a compact profile label, structured spec dict, or rung list."""
        handler_map = handlers or {}
        if isinstance(spec, cls):
            if not handler_map:
                return spec
            return cls(
                [
                    DialRung(
                        name=r.name,
                        kind=r.kind,
                        provider=r.provider,
                        model=r.model,
                        estimated_cost_usd_per_call=r.estimated_cost_usd_per_call,
                        handler=handler_map.get(r.name, r.handler),
                    )
                    for r in spec.rungs
                ]
            )

        if isinstance(spec, str):
            raw = spec.strip()
            if not raw:
                raise ValueError("Profile label cannot be empty")
            tokens = [part.strip() for part in raw.split(_RUNG_SEPARATOR) if part.strip()]
            rungs = []
            for token in tokens:
                parsed = DialRung.from_profile_token(token)
                if parsed.name in handler_map:
                    parsed = DialRung(
                        name=parsed.name,
                        kind=parsed.kind,
                        provider=parsed.provider,
                        model=parsed.model,
                        estimated_cost_usd_per_call=parsed.estimated_cost_usd_per_call,
                        handler=handler_map[parsed.name],
                    )
                rungs.append(parsed)
            return cls(rungs)

        if isinstance(spec, dict):
            if "rungs" in spec and isinstance(spec["rungs"], Sequence) and not isinstance(spec["rungs"], str):
                return cls.from_profile_spec(spec["rungs"], handlers=handler_map)
            if "label" in spec and isinstance(spec["label"], str):
                return cls.from_profile_spec(spec["label"], handlers=handler_map)
            raise ValueError("Profile spec dict must contain 'rungs' or 'label'")

        if isinstance(spec, Sequence):
            rungs = []
            for item in spec:
                if isinstance(item, DialRung):
                    rungs.append(item)
                elif isinstance(item, dict):
                    rungs.append(DialRung.from_spec(item, handler=handler_map.get(item.get("name", ""))))
                elif isinstance(item, str):
                    parsed = DialRung.from_profile_token(item)
                    if parsed.name in handler_map:
                        parsed = DialRung(
                            name=parsed.name,
                            kind=parsed.kind,
                            provider=parsed.provider,
                            model=parsed.model,
                            estimated_cost_usd_per_call=parsed.estimated_cost_usd_per_call,
                            handler=handler_map[parsed.name],
                        )
                    rungs.append(parsed)
                else:
                    raise ValueError(f"Unsupported rung entry type: {type(item).__name__}")
            return cls(rungs)

        raise TypeError(f"Unsupported profile spec type: {type(spec).__name__}")
