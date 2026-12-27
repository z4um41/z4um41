"""Persistent caller block list for zero-cost pre-pickup rejection.

Pure stdlib so Face Outside stays lightweight and severable from `api`/`inside`.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_phone(number: str | None) -> str:
    if not number:
        return ""
    digits = "".join(ch for ch in str(number) if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else digits


class BlockedNumbersStore:
    """Stores blocked phone numbers in `blocked_numbers.json` under `memory_dir`."""

    def __init__(self, memory_dir: str | Path | None = None) -> None:
        base = Path(memory_dir or os.environ.get("ZAUM_FACE_MEMORY_DIR", "/data/face_memory"))
        self.path = base / "blocked_numbers.json"

    def list_blocked(self) -> dict[str, dict[str, Any]]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return dict(data.get("blocked") or {})
        except (OSError, json.JSONDecodeError):
            return {}

    def is_blocked(self, number: str | None) -> bool:
        key = normalize_phone(number)
        if not key:
            return False
        return key in self.list_blocked()

    def block(self, number: str, *, reason: str = "spam_or_unwanted") -> dict[str, Any]:
        key = normalize_phone(number)
        if not key:
            raise ValueError("phone number must contain digits")
        blocked = self.list_blocked()
        entry = {"phone": str(number).strip(), "reason": reason.strip() or "blocked", "blocked_at": _utc_now()}
        blocked[key] = entry
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"schema": "zaum.blocked/v1", "blocked": blocked, "updated_at": _utc_now()}, indent=2) + "\n",
            encoding="utf-8",
        )
        return entry

    def unblock(self, number: str) -> bool:
        key = normalize_phone(number)
        if not key:
            return False
        blocked = self.list_blocked()
        if key not in blocked:
            return False
        del blocked[key]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"schema": "zaum.blocked/v1", "blocked": blocked, "updated_at": _utc_now()}, indent=2) + "\n",
            encoding="utf-8",
        )
        return True
