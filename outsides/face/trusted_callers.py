"""Runtime store for trusted owner phone numbers (separate from env vars and unlock_state.json)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .blocked import normalize_phone


def _store_path(memory_dir: str | Path | None = None) -> Path:
    base = Path(str(memory_dir)) if memory_dir is not None else Path(os.environ.get("ZAUM_FACE_MEMORY_DIR", "/data/face_memory"))
    return base / "trusted_callers.json"


def load_owner_numbers(memory_dir: str | Path | None = None) -> tuple[str, ...]:
    """Return deduplicated normalized owner numbers from trusted_callers.json + env fallback."""
    seen: list[str] = []
    seen_set: set[str] = set()

    def _add(raw: object) -> None:
        norm = normalize_phone(str(raw or ""))
        if norm and norm not in seen_set:
            seen_set.add(norm)
            seen.append(norm)

    path = _store_path(memory_dir)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for item in data.get("owner_numbers") or []:
                    _add(item)
        except (OSError, ValueError):
            pass

    env_raw = os.environ.get("ZAUM_OWNER_PHONE_NUMBERS", "")
    for item in env_raw.split(","):
        _add(item)

    return tuple(seen)


def save_owner_numbers(numbers: list[str] | tuple[str, ...], memory_dir: str | Path | None = None) -> tuple[str, ...]:
    """Persist normalized owner phone numbers into runtime trusted_callers.json (never unlock_state.json)."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in numbers:
        norm = normalize_phone(str(raw or ""))
        if norm and norm not in seen:
            seen.add(norm)
            cleaned.append(norm)
    path = _store_path(memory_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"owner_numbers": cleaned}, indent=2) + "\n", encoding="utf-8")
    return tuple(cleaned)
