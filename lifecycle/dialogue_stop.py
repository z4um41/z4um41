"""Owner inspection and recovery of a reference side's dialogue stop record (issue #97).

The Matrix dialogue adapter (dialogue.py) writes `<self_file with its suffix replaced>.dialogue-stop.json` on
the first authorization denial and never clears it; a stopped side does no inference or tool work. This module is
the other half: it reads the record without any model call, and clears it only for the installation's owner.

Authority: `sender` must be the Matrix sender of the owner's request as the authenticated homeserver reported it
(the event's `sender`), never a name taken from message text. It must equal the installation's center
(`installation.json` center.matrix_id). The clear names the whole record it means (room, account, time and
reason, as inspect returned it), so a clear made against an older record, or meant for another side, can't remove
this stop.

Nothing is deleted without a trace: the cleared record, who cleared it, why and when are written to an archive
file beside it before the stop file is removed. Each archive entry is a recovery attempt: a crash between
writing it and removing the stop leaves the side stopped, and a retry writes another entry. Whether the side is
stopped is always what inspect reads now, never the archive. Clearing doesn't repair membership: if the room is still wrong,
the side's next membership check records a new stop.
"""
from __future__ import annotations

import fcntl
import json
import os
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path

FIELDS = {"room_id", "matrix_id", "at", "reason"}


class Refused(PermissionError):
    """The clear was not made: wrong sender, no reason, nothing to clear, or the record has changed."""


def stop_path(self_file) -> Path:
    return Path(self_file).with_suffix(".dialogue-stop.json")


def owner_id(installation: dict) -> str:
    owner = (installation.get("center") or {}).get("matrix_id")
    if not isinstance(owner, str) or not owner.startswith("@"):
        raise ValueError("installation.json names no center.matrix_id; nobody can clear a stop")
    return owner


def inspect(self_file) -> dict | None:
    """The side's stop record, or None when it isn't stopped. A malformed record fails loudly."""
    path = stop_path(self_file)
    if not path.exists():
        return None
    record = json.loads(path.read_text())
    if not isinstance(record, dict) or set(record) != FIELDS or not all(isinstance(record[k], str) for k in FIELDS):
        raise ValueError(f"{path} is not a dialogue stop record")
    return record


def _publish(path: Path, data: dict) -> None:
    """Writes a new file atomically; never replaces an existing one."""
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, path)
    finally:
        os.unlink(temporary)


def _sync_dir(path: Path) -> None:
    directory = os.open(path, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def clear(self_file, *, sender: str, installation: dict, expect: dict, why: str, via: str) -> dict:
    """Clears the stop for the owner, if it is still the record `expect` names. Returns the archive entry."""
    if sender != owner_id(installation):
        raise Refused(f"{sender!r} is not this installation's owner; only the owner clears a stop")
    if not isinstance(why, str) or not why.strip():
        raise Refused("a clear says why the relationship is repaired")
    if not isinstance(via, str) or not via.strip():
        raise Refused("a clear records the surface it came through (a Matrix event or the host user)")
    if not isinstance(expect, dict) or set(expect) != FIELDS:
        raise Refused("a clear names the whole record it means (room_id, matrix_id, at, reason), from inspect")
    path = stop_path(self_file)
    with open(path.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # one clear at a time per side
        record = inspect(self_file)
        if record is None:
            raise Refused("the side is not stopped; there is nothing to clear")
        if record != expect:
            raise Refused(f"the stop record is not the one named (now {record['matrix_id']} in {record['room_id']} at "
                          f"{record['at']}: {record['reason']}); inspect it again")
        cleared_at = datetime.now(timezone.utc).isoformat()
        entry = {"cleared": record, "by": sender, "via": via, "why": why, "cleared_at": cleared_at}
        archive = path.with_name(f"{path.stem}.cleared-{cleared_at.replace(':', '')}-{secrets.token_hex(4)}.json")
        _publish(archive, entry)
        _sync_dir(path.parent)
        os.unlink(path)  # its content is in the archive
        _sync_dir(path.parent)
    return {**entry, "archive": str(archive)}


def history(self_file) -> list[dict]:
    """Every recovery attempt for this side, oldest first (see the module note on crashes)."""
    path = stop_path(self_file)
    entries = [json.loads(p.read_text()) for p in path.parent.glob(f"{path.stem}.cleared-*.json")]
    return sorted(entries, key=lambda e: e["cleared_at"])
