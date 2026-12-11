"""Installation and per-being runtime configuration loader."""
from __future__ import annotations

import json
import os
from pathlib import Path

REPO = Path(__file__).resolve().parent


def installation_path() -> Path:
    explicit = os.environ.get("ZAUM_INSTALLATION_CONFIG")
    if explicit:
        return Path(explicit)
    local = REPO / "installation.json"
    if local.is_file():
        return local
    return REPO / "installation.example.json"


def being(name: str) -> dict:
    return json.loads((REPO / "beings" / name / "runtime.json").read_text(encoding="utf-8"))


def installation() -> dict:
    return json.loads(installation_path().read_text(encoding="utf-8"))


def describe(settings: dict) -> str:
    """The settings as one line for a prompt: every key and value, with the file named by the caller."""
    return "; ".join(f"{k} {v}" for k, v in settings.items() if k != "comment")
