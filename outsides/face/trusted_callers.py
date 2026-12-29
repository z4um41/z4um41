"""Runtime owner phone numbers backed by FaceDB (dedicated Postgres DB or SQLite face.db)."""
from __future__ import annotations

import os
from pathlib import Path

from .blocked import normalize_phone
from .db import FaceDB


def load_owner_numbers(memory_dir: str | Path | None = None) -> tuple[str, ...]:
    """Return deduplicated normalized owner numbers from FaceDB + env fallback."""
    seen: list[str] = []
    seen_set: set[str] = set()

    def _add(raw: object) -> None:
        norm = normalize_phone(str(raw or ""))
        if norm and norm not in seen_set:
            seen_set.add(norm)
            seen.append(norm)

    for num in FaceDB(memory_dir=memory_dir, lazy=True).list_owner_numbers():
        _add(num)

    env_raw = os.environ.get("ZAUM_OWNER_PHONE_NUMBERS", "")
    for item in env_raw.split(","):
        _add(item)

    return tuple(seen)


def save_owner_numbers(numbers: list[str] | tuple[str, ...], memory_dir: str | Path | None = None) -> tuple[str, ...]:
    """Persist normalized owner phone numbers into FaceDB (never unlock_state.json)."""
    return FaceDB(memory_dir=memory_dir).save_owner_numbers(numbers)
