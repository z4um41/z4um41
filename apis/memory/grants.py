"""Operator-owned, per-side semantic memory grants; reread for every request."""
import json
from pathlib import Path


class GrantDenied(Exception):
    """The authenticated side has no configured memory authority."""


def read_grant(beings: Path, being: str, side: str) -> dict:
    # These values come from verified signing identity, never from the query body.
    if side not in ("inside", "outside") or not being or Path(being).name != being or being in (".", ".."):
        raise GrantDenied("unknown memory principal")
    try:
        document = json.loads((beings / being / "memory-access.json").read_text())
    except FileNotFoundError:
        raise GrantDenied("no memory access grant for this being") from None
    if not isinstance(document, dict) or set(document) - {"inside", "outside"}:
        raise ValueError("memory-access.json accepts inside and outside grants only")
    # Validate the whole document so a malformed edit is visible, not partly applied.
    for grant in document.values():
        if not isinstance(grant, dict) or set(grant) != {"matrix_id", "rooms"}:
            raise ValueError("each memory grant requires matrix_id and rooms")
        if not isinstance(grant["matrix_id"], str) or not grant["matrix_id"].startswith("@"):
            raise ValueError("memory matrix_id must be an account ID")
        rooms = grant["rooms"]
        if not isinstance(rooms, list) or any(not isinstance(r, str) or not r.startswith(("!", "#")) for r in rooms):
            raise ValueError("memory rooms must be a list of room IDs")
        if len(set(rooms)) != len(rooms):
            raise ValueError("memory rooms must be unique")
    if side not in document:
        raise GrantDenied("no memory access grant for this side")
    return document[side]
