"""Scripted answers for rehearsals (scripted-mock-tools, ratified 2026-11-15).

A pointer to a `script/<model_provider>/<model>` route sends the being's chat calls here instead of to a model.
The route mirrors a real model so the size check (fit profile) is that model's. The call is an owned-route call:
it passes the pointer, fit, allowance and installation-envelope checks like any other, at no cost. The answer is
the open rehearsal's next scripted step for the caller's side; every call is recorded as a step. A call with no
open rehearsal, beyond the script, or failing the step's expectations gets no answer, is recorded, and ends the
rehearsal as failed.
"""
from __future__ import annotations

import json
import time

from apis.model.providers import Answer, ProviderError
from rehearsal import script as scripts

PROVIDER = "script"


def is_script(route: str) -> bool:
    return route.split("/")[0] == PROVIDER


def _offered(payload: dict) -> list[str]:
    return [t["function"]["name"] for t in (payload.get("tools") or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict) and "name" in t["function"]]


async def answer(pool, being: str, side: str, kind: str, route: str, payload: dict) -> Answer:
    started = time.monotonic()
    messages = payload["messages"]
    offered = _offered(payload)
    async with pool.acquire() as conn, conn.transaction():
        rehearsal = await conn.fetchrow("SELECT * FROM models.rehearsals WHERE being = $1 AND state = 'open' "
                                        "FOR UPDATE", being)
        if rehearsal is None:
            raise ProviderError(f"{route}: {being} has no open rehearsal; a script route answers only during one")
        script = json.loads(rehearsal["script"]) if isinstance(rehearsal["script"], str) else rehearsal["script"]
        index = await conn.fetchval("SELECT count(*) FROM models.rehearsal_steps WHERE rehearsal_id = $1 "
                                    "AND side = $2", rehearsal["id"], side)
        steps = script["sides"].get(side, [])
        failure, ended = None, None
        if index >= len(steps):
            failure = f"the script has {len(steps)} {side} steps and this call would be step {index}"
        else:
            failure = scripts.check(steps[index], kind, messages, offered)
        last = messages[-1] if messages else {}
        if failure is not None:
            await conn.execute(
                "INSERT INTO models.rehearsal_steps (rehearsal_id, side, step, kind, request_last, offered_tools, "
                "failure) VALUES ($1,$2,$3,$4,$5::jsonb,$6,$7)",
                rehearsal["id"], side, index, kind, json.dumps(last, ensure_ascii=False), offered, failure)
            await conn.execute("UPDATE models.rehearsals SET state = 'failed', ended_at = clock_timestamp(), "
                               "end_reason = $2 WHERE id = $1", rehearsal["id"], f"{side} step {index}: {failure}")
            ended = f"rehearsal {rehearsal['id']} {side} step {index}: {failure}; the rehearsal ended"
        else:
            body = scripts.answer_body(rehearsal["script_sha256"], side, index, steps[index], route.split("/", 1)[1], messages)
            await conn.execute(
                "INSERT INTO models.rehearsal_steps (rehearsal_id, side, step, kind, request_last, offered_tools, answer) "
                "VALUES ($1,$2,$3,$4,$5::jsonb,$6,$7::jsonb)",
                rehearsal["id"], side, index, kind, json.dumps(last, ensure_ascii=False), offered,
                json.dumps(body["choices"][0]["message"], ensure_ascii=False))
            answered = dict(await conn.fetch("SELECT side, count(*) FROM models.rehearsal_steps WHERE rehearsal_id = $1 "
                                             "GROUP BY side", rehearsal["id"]))
            done = all(answered.get(s, 0) >= len(script["sides"][s]) for s in script["sides"])
            if done:
                await conn.execute("UPDATE models.rehearsals SET state = 'completed', ended_at = clock_timestamp(), "
                                   "end_reason = 'every scripted step was answered' WHERE id = $1", rehearsal["id"])
    if ended is not None:  # raised only after the failed step and the rehearsal's end are committed
        raise ProviderError(ended)
    return Answer(route, body, int((time.monotonic() - started) * 1000))
