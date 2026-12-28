"""Read-only, installation-scoped evidence used by Prime and the owner view."""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

import runtime_config

QUESTION = "owner_activity_question"
OWNER_MSGTYPE = "ai.zaum.owner.activity.question"
ANSWER = "prime_activity_answer"
REPORTS = {"being_report", "inside_proposal"}
STATES = ("current", "error", "overdue", "waiting", "clock mismatch", "missing", "unreadable")


def limits():
    return runtime_config.being("prime")["owner_activity"]


def instant(value):
    if not isinstance(value, str):
        raise ValueError("Timestamp missing")
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        raise ValueError("Timestamp without timezone")
    return timestamp.astimezone(timezone.utc)


def pulse(directory: Path, being: str, side: str, now: datetime) -> dict:
    """Never use a permission switch, a default or the previous tick as evidence."""
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", being) or side not in ("inside", "outside"):
        raise ValueError("Invalid registered component")
    path = directory / (being + ("_outside" if side == "outside" else "") + ".json")
    identity = {"being": being, "side": side, "source": path.name}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["being"] != being or data["side"] != side or data["schema"] != "zaum.pulse/v1":
            raise ValueError("Mismatched pulse")
        loop, world, error = data["loop"], data["world"], data["error"]
        if not all(isinstance(row, dict) for row in (loop, world, error)):
            raise ValueError("Invalid pulse fields")
        tick = instant(loop["last_tick_at"])
        due = instant(loop["next_tick_at"])
        cadence = float(loop["cadence_s"])
        if not math.isfinite(cadence) or cadence <= 0 or due <= tick:
            raise ValueError("Invalid cadence")
        status = loop["status"]
        if not isinstance(status, str):
            raise ValueError("Invalid state")
        # A failed legacy inside tick updated only the top-level state.
        failed = status == "error" or data.get("status") == "error"
        if failed and data.get("last_tick_at"):
            tick = max(tick, instant(data["last_tick_at"]))
        state = ("error" if failed else "clock mismatch" if tick > now else
                 "overdue" if now > due else "current" if status == "awake" else "waiting")
        result = {**identity, "state": state, "last_tick_at": tick.isoformat(),
                  "next_tick_at": due.isoformat(), "cadence_s": cadence,
                  "reported_error": bool(error.get("last_error") or data.get("last_error"))}
        for key in ("last_sync_at", "last_event_at"):
            if world.get(key):
                result[key] = instant(world[key]).isoformat()
        for key in ("events_seen", "proposals_received", "proposals_sent"):
            if type(data.get(key)) is int:
                result[key] = data[key]
        return result
    except FileNotFoundError:
        return {**identity, "state": "missing"}
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        return {**identity, "state": "unreadable", "reason": type(exc).__name__}


def components(directory: Path, names, now: datetime) -> list[dict]:
    return [pulse(directory, name, side, now) for name in sorted(names) for side in ("inside", "outside")]


def decode(event, room, inside, outside):
    """Use only unedited typed messages from the registered pair in this room."""
    if (event.get("room_id") != room or event.get("type") != "m.room.message"
            or not isinstance(event.get("event_id"), str) or not event["event_id"]
            or (event.get("unsigned") or {}).get("redacted_because") is not None):
        return None
    content = event.get("content")
    if not isinstance(content, dict) or content.get("m.relates_to"):
        return None
    try:
        body = json.loads(content["body"])
        if not isinstance(body, dict) or not isinstance(body.get("kind"), str):
            return None
        sender = outside if body["kind"] == QUESTION else inside
        if event.get("sender") != sender or body["kind"] not in REPORTS | {QUESTION, ANSWER}:
            return None
        # The owner and Prime's outside share one virtual user. Ordinary dialogue
        # can send arbitrary text, but only the owner endpoint can set this type.
        if content.get("msgtype") != (OWNER_MSGTYPE if body["kind"] == QUESTION else "m.text"):
            return None
        at = datetime.fromtimestamp(event["origin_server_ts"] / 1000, timezone.utc)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return None
    return {"id": event["event_id"], "at": at.isoformat(), "kind": body["kind"], "body": body}


def report(item, names, size):
    """An excerpt is data. Never expose arbitrary tool payloads or raw message bodies."""
    body = item["body"]
    source = body.get("from_being")
    if not isinstance(source, str) or source not in names or item["kind"] not in REPORTS:
        return None
    record = {"id": item["id"], "at": item["at"], "being": source}
    if item["kind"] == "inside_proposal":
        findings = body.get("findings")
        if not isinstance(findings, list):
            return None
        labels = {"slow_turn": "Slow response", "empty_output": "Empty response", "tool_error": "Tool error"}
        kinds = [f.get("kind") for f in findings if isinstance(f, dict) and isinstance(f.get("kind"), str)]
        return {**record, "topic": "Finding", "excerpt": ", ".join(dict.fromkeys(
            labels[k] for k in kinds if k in labels))[:size] or "Details withheld"}
    batch = body.get("events")
    if not isinstance(batch, list) or not batch:
        return None
    topics = {"mail": "Mail", "calendar": "Calendar", "calendar_event": "Calendar",
              "gemel_issue_triage": "Issue triage"}
    for entry in batch:
        envelope = entry.get("body") if isinstance(entry, dict) else None
        entries = envelope.get("events") if isinstance(envelope, dict) else None
        if not isinstance(entries, list):
            continue
        for event in entries:
            if not isinstance(event, dict) or not isinstance(event.get("kind"), str):
                continue
            topic = topics.get(event["kind"])
            if not topic:
                continue
            text = event.get("subject") or event.get("summary")
            if isinstance(text, str) and text.strip():
                clean = " ".join(text.split())
                return {**record, "topic": topic, "excerpt": clean[:size], "truncated": len(clean) > size}
            return {**record, "topic": topic, "excerpt": "No excerpt supplied"}
    return {**record, "topic": "Report", "excerpt": "Details withheld"}
