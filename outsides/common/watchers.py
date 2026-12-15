"""Fault-isolated connector watcher supervisor so one failing connector never blocks others."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable


@dataclass
class WatcherHealth:
    name: str
    status: str = "idle"  # idle | ok | degraded
    consecutive_failures: int = 0
    last_error: str | None = None
    last_success_at: str | None = None
    last_attempt_at: str | None = None


class IsolatedWatcherSupervisor:
    """Runs connector watcher ticks concurrently with strict per-connector error isolation."""

    def __init__(self) -> None:
        self._watchers: dict[str, Callable[[], Awaitable[Any]]] = {}
        self._health: dict[str, WatcherHealth] = {}

    def register(self, name: str, tick_fn: Callable[[], Awaitable[Any]]) -> None:
        self._watchers[name] = tick_fn
        self._health.setdefault(name, WatcherHealth(name=name))

    async def _run_one(self, name: str, tick_fn: Callable[[], Awaitable[Any]]) -> tuple[str, bool, str | None]:
        h = self._health[name]
        now = datetime.now(timezone.utc).isoformat()
        h.last_attempt_at = now
        try:
            await tick_fn()
            h.status = "ok"
            h.consecutive_failures = 0
            h.last_error = None
            h.last_success_at = now
            return name, True, None
        except Exception as exc:
            h.status = "degraded"
            h.consecutive_failures += 1
            h.last_error = f"{type(exc).__name__}: {exc}"
            return name, False, h.last_error

    async def tick_all(self) -> dict[str, dict[str, Any]]:
        """Execute every registered watcher concurrently; failures are isolated per connector."""
        results = await asyncio.gather(
            *(self._run_one(name, fn) for name, fn in self._watchers.items()),
            return_exceptions=False,
        )
        return {
            name: {"ok": ok, "error": err, "status": self._health[name].status}
            for name, ok, err in results
        }

    def health_snapshot(self) -> dict[str, dict[str, Any]]:
        return {
            name: {
                "status": h.status,
                "consecutive_failures": h.consecutive_failures,
                "last_error": h.last_error,
                "last_success_at": h.last_success_at,
                "last_attempt_at": h.last_attempt_at,
            }
            for name, h in self._health.items()
        }
