"""Owner-facing projections of the installation's pulses and Prime's Matrix room."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .dialogue import Send
from .problems import Failure, event


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    being: str | None = None
    question: str = Field(min_length=1)


async def ask(state, body: Question):
    from outsides.common import activity

    if len(body.question) > activity.limits()["question_chars"]:
        raise Failure(422, "prime-question", "Question exceeds the configured character limit")
    if not body.question.strip():
        raise Failure(422, "prime-question", "Enter a question")
    if body.being is not None and body.being not in await state.beings.pairs():
        raise Failure(422, "prime-component", "Choose a registered component")
    message = {"kind": activity.QUESTION, "being": body.being, "question": body.question.strip()}
    receipt = await state.dialogue.send("prime", Send(
        transaction_id="owner-activity-" + body.request_id.hex,
        body=json.dumps(message, ensure_ascii=False, sort_keys=True)), msgtype=activity.OWNER_MSGTYPE)
    return {"question_id": receipt["event_id"]}


def project(events, pair, names, settings):
    """Newest first. Ignore unrelated pair dialogue and never return Matrix wire objects."""
    from outsides.common import activity

    reports, questions, answers = [], [], {}
    hidden = 0
    for raw in events:
        if not isinstance(raw, dict):
            raise ValueError("Malformed event")
        if raw.get("room_id") != pair.room:
            raise Failure(502, "activity-room", "Unexpected room in Prime's history")
        if (raw.get("unsigned") or {}).get("redacted_because") is not None:
            hidden += 1
            continue
        item = activity.decode(raw, pair.room, pair.inside, pair.outside)
        if not item:
            continue
        body = item["body"]
        if item["kind"] in activity.REPORTS:
            row = activity.report(item, names, settings["excerpt_chars"])
            if row:
                reports.append(row)
            else:
                hidden += 1
        elif item["kind"] == activity.QUESTION:
            text = body.get("question")
            scope = body.get("being")
            if (isinstance(text, str) and 0 < len(text) <= settings["question_chars"]
                    and (scope is None or isinstance(scope, str) and scope in names)):
                questions.append({"id": item["id"], "at": item["at"], "question": text, "being": scope})
        elif item["kind"] == activity.ANSWER:
            ref = body.get("reply_to")
            sources = body.get("sources")
            if (not isinstance(ref, str) or not isinstance(body.get("text"), str)
                    or not isinstance(sources, list) or not all(isinstance(s, str) for s in sources)
                    or not isinstance(body.get("checks"), list)):
                hidden += 1
                continue
            checks = []
            for row in body["checks"]:
                if (isinstance(row, dict) and isinstance(row.get("being"), str) and row["being"] in names
                        and row.get("side") in ("inside", "outside") and row.get("state") in activity.STATES
                        and (row.get("at") is None or isinstance(row["at"], str))):
                    checks.append({key: row.get(key) for key in ("being", "side", "state", "at")})
            answers.setdefault(ref, {"at": item["at"], "id": item["id"], "text": body["text"],
                                     "checks": checks, "sources": sources[:settings["references"]]})
    visible = {r["id"] for r in reports}
    for q in questions:
        reply = answers.get(q["id"])
        if reply:
            reply["missing_sources"] = sum(s not in visible for s in reply["sources"])
            reply["sources"] = [s for s in reply["sources"] if s in visible]
        q["answer"] = reply
    return {"reports": reports, "questions": questions, "withheld": hidden, "scanned": len(events)}


async def read(state):
    from outsides.common import activity

    pairs = await state.beings.pairs()
    settings = activity.limits()
    now = datetime.now(timezone.utc)
    directory = Path(os.environ.get("ZAUM_INSIDE_STATE_DIR", "/data/inside_state"))
    sides = await asyncio.to_thread(activity.components, directory, pairs, now)
    dialogue = state.dialogue
    result = {"observed_at": now.isoformat(), "components": sides, "limits": settings,
              "wait_seconds": dialogue.settings.max_wait_s, "inbox": None, "error": None}
    if "prime" not in pairs:
        result["error"] = "Prime is not registered."
        return result
    pair = pairs["prime"]
    try:
        await dialogue.check(pair)
        page = await dialogue.matrix(pair, "GET", "/rooms/" + quote(pair.room, safe="") + "/messages",
                                     params={"dir": "b", "limit": settings["room_events"],
                                             "filter": json.dumps({"types": ["m.room.message"]})})
        if not isinstance(page["chunk"], list):
            raise ValueError("Invalid page")
        result["inbox"] = project(page["chunk"][:settings["room_events"]], pair, set(pairs), settings)
    except (Failure, KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        code = exc.code if isinstance(exc, Failure) else "invalid-response"
        event("owner-activity:" + code, status=503)
        result["error"] = f"Prime’s room is unavailable ({code})."
    return result
