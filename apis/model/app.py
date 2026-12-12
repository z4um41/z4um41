"""ЗАУМ's model API: every model call goes through here (docs/BEINGS.md, "Models").

    MODEL_API_BEINGS_DIR=beings MODEL_API_DSN=postgresql:///zaum_models \
        uvicorn apis.model.app:app --host 127.0.0.1 --port 8472

A caller is a being's side, known by the same signed identity its being's API knows (beings/<being>/keys.json). The
API resolves the caller's current pointer, calls the provider with keys only this process holds (systemd
credentials), tries the pointer's fallbacks in order when a provider fails, and records every call. Only an
inside may read its being's pointers; only the model doctor may change pointers.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import time
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Optional

import asyncpg
import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from client.signing import CERT, DEVICE, KEY, Refused, Verifier
import runtime_config
from apis import refusals
from apis.model.providers import PASS_THROUGH, ProviderError, call, transcribe, image, look, video
from apis.model import rehearsals
from apis.model import providers
from apis.model import allowances as al
from apis.model import envelope
from apis.model import fit
from apis.model import tools as tool_ledger

# Analysis kinds the model API can run; a kind runs for a side once its pointer is set.
ANALYSES = {"transcript": "speech in audio or video, as text with timestamps per segment and word, and its language",
            "look": "what a picture shows, in words, from a model that takes pictures: a full description, or the "
                    "answer to your question about it"}


class Callers:
    """One Verifier per being, from beings/<being>/keys.json; a request is matched to its being by key or device."""

    def __init__(self, beings_dir: Path) -> None:
        self.by_key: dict[str, tuple[str, Verifier]] = {}
        self.by_device: dict[str, tuple[str, Verifier]] = {}
        for path in sorted(p for p in beings_dir.glob("*/keys.json") if not p.parent.name.startswith(".")):
            keys = json.loads(path.read_text())
            being = keys["being"]
            sides = {s["public_key_b64"]: side for side, s in keys.get("sides", {}).items()}
            devices = {d["spki_b64"]: d["side"] for d in keys.get("devices", []) if not d.get("removed")}
            verifier = Verifier(sides=sides, being=being, devices=devices)
            for k in sides:
                self.by_key[k] = (being, verifier)
            for d in devices:
                self.by_device[d] = (being, verifier)

    def verify(self, headers, method: str, target: str, body: bytes) -> tuple[str, str]:
        found = self.by_key.get(headers.get(KEY, ""))
        if found is None and CERT in headers:
            found = self.by_device.get(headers.get(DEVICE, ""))
        if found is None:
            raise Refused("unknown key", cause="unknown_key")
        being, verifier = found
        return being, verifier.verify(headers, method, target, body)


PROVIDER_KEY_NAMES = ("huggingface", "openai", "elevenlabs", "anthropic", "google", "openrouter")


def read_provider_keys() -> dict[str, str]:
    """Provider keys handed to this process via CREDENTIALS_DIRECTORY or explicit ZAUM_KEY_<PROVIDER> env vars."""
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    keys = {}
    for name in PROVIDER_KEY_NAMES:
        if directory:
            path = Path(directory) / name
            if path.exists():
                val = path.read_text().strip()
                if val:
                    keys[name] = val
                    continue
        env_val = os.environ.get(f"ZAUM_KEY_{name.upper()}", "").strip()
        if env_val:
            keys[name] = env_val
    return keys


def _pointer(row) -> Optional[dict]:
    if row is None:
        return None
    return {"id": row["id"], "being": row["being"], "side": row["side"], "route": row["route"],
            "fallbacks": list(row["fallbacks"]), "set_by": row["set_by"], "reason": row["reason"],
            "set_at": row["set_at"].isoformat()}


async def _cost(conn, route: str, usage: dict) -> Optional[Decimal]:
    ip, mp, m = route.split("/")
    if ip in providers.chat_hosts():
        return Decimal(0)  # ЗАУМ's own machine: nothing is paid per call
    if rehearsals.is_script(route):
        return Decimal(0)  # a rehearsal: the answer came from its script
    price = await conn.fetchrow(
        "SELECT min(input_cost_per_1m) AS i, min(output_cost_per_1m) AS o FROM model_catalog.model_pricing_compat "
        "WHERE is_active AND inference_provider = $1 AND model_provider = $2 AND model = $3", ip, mp, m)
    if price is None or price["i"] is None or price["o"] is None:
        return None
    return (Decimal(usage.get("prompt_tokens") or 0) * price["i"]
            + Decimal(usage.get("completion_tokens") or 0) * price["o"]) / Decimal(1_000_000)


def _authenticated(handler=None):
    if handler is None:
        return _authenticated

    async def wrapped(request: Request):
        body = await request.body()
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        if request.headers.get("authorization", "").startswith("DPoP "):
            # An outside's token (internal-dialogue 3.3): every factor, every call; it acts as its being's outside.
            from identity import tokens
            if request.app.state.tokens is None:
                refusals.record("model", "unknown_token", request)
                return JSONResponse({"error": "refused: this model API accepts no outside tokens "
                                              "(MODEL_API_TOKENS is not set)"}, status_code=401)
            try:
                claims = await tokens.authorize(
                    request.app.state.tokens, service="model", method=request.method,
                    url=f"{request.url.scheme}://{request.url.netloc}{request.url.path}", path=request.url.path,
                    authorization=request.headers["authorization"], proof_jws=request.headers.get("dpop", ""),
                    now=int(time.time()))
            except tokens.Refused as e:
                refusals.record("model", e.cause, request)
                return JSONResponse({"error": f"refused: {e.reason}", "revoked": e.revoke}, status_code=401,
                                    headers={"WWW-Authenticate":
                                             f'DPoP error="invalid_token", error_description="{e.reason}"'})
            being, side = claims["being"], "outside"
        else:
            try:
                being, side = request.app.state.callers.verify(request.headers, request.method, target, body)
            except Refused as e:
                refusals.record("model", e.cause, request)
                return JSONResponse({"error": f"refused: {e}"}, status_code=401)
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError as e:
            return JSONResponse({"error": f"body is not JSON: {e}"}, status_code=400)
        original = json.loads(json.dumps(payload))
        response = await handler(request, being, side, payload)
        if handler.__name__ in {'analyze', 'make_image', 'make_video', 'make_speech', 'make_sound', 'design_voice'}:
            result = json.loads(response.body)
            if 'call_id' in result:
                async with request.app.state.pool.acquire() as conn, conn.transaction():
                    await _keep_words(conn, result['call_id'],
                                      {'messages': [{'role': 'user', 'content': original}]}, result)
        return refusals.denied("model", request, response)
    return wrapped


# Kinds that are chat completions on their own pointer, such as a being's summaries of its own history.
# An analysis that needs no model and so no pointer: measurement, by apis/model/hearing.py.
SOUND = ("a sound measured on a clock, with no model listening: how loud, where its energy sits, how tonal, its "
         "pitch where it has one, where things start, its beat and tempo if it keeps one, its silences, second by "
         "second; and a picture of it (a spectrogram) that look can read. It reads audio, and a video's sound")

CHAT_KINDS = {"chat", "summary"}


async def _funded_attempts(state, aid: int, routes: list, payload: dict, caller: tuple = None):
    """Tries each route in order (#96). A paid attempt is quoted and reserved before dispatch and settled to its
    measured usage at the quoted prices after. Owned routes reserve a call and bounded duration; uncertain
    outcomes retain that reservation. Owner stops apply to both paths. Returns (attempts, answer, reservation ids, usage cost of the answer or None)."""
    attempts, answer, reservations, cost = [], None, [], None
    for route in routes:
        rid, q, measured, owned, timeout_s = None, None, None, None, state.provider_timeout_s
        try:
            measured = fit.check(state.fit_profiles, route, payload)  # each route on its own, before anything
        except fit.Unfit as e:
            attempts.append({"route": route, "ok": False, **e.entry(), "quote": None})
            continue
        async with state.pool.acquire() as conn:
            try:
                if route.split("/")[0] in providers.chat_hosts() or rehearsals.is_script(route):
                    owned = await al.begin_owned(conn, aid, route, state.provider_timeout_s)
                    timeout_s = owned["seconds"]  # the wait is held to the reserved duration
                else:
                    q = await al.quote(conn, route, payload)
                    rid = await al.reserve(conn, aid, q)
            except al.Refused as e:
                attempts.append({"route": route, "ok": False, "refused": str(e), "quote": q, "fit": measured})
                continue  # a fallback gets its own fit and quote; a prior one never authorizes it
        if rid is not None:
            reservations.append(rid)
        try:
            if rehearsals.is_script(route):
                if caller is None:
                    raise ProviderError(f"{route}: a script route answers only a being's chat call")
                answer = await rehearsals.answer(state.pool, *caller, route, payload)
            else:
                answer = await call(state.http, state.provider_keys, route, payload, timeout_s)
        except ProviderError as e:
            if owned is not None and not e.uncertain:
                async with state.pool.acquire() as conn:  # the outcome is known: the call is over
                    await al.finish_owned(conn, owned["id"])
            # An uncertain owned call stays outstanding with its whole reservation until reconciled.
            attempts.append({"route": route, "ok": False, "error": str(e), "status": e.status, "quote": q,
                             "fit": measured})
            if rid is not None:
                async with state.pool.acquire() as conn:
                    # Refused before any work (bad request, no credit, no access): nothing was charged. Anything
                    # else may have been charged: the whole bound stays counted.
                    if e.status in (400, 401, 402, 403, 404, 413, 422):
                        await al.release(conn, rid)
                    else:
                        await al.unknown(conn, rid)
            continue
        if owned is not None:
            async with state.pool.acquire() as conn:
                await al.finish_owned(conn, owned["id"])
        attempts.append({"route": route, "ok": True, "quote": q, "fit": measured})
        if rid is not None:
            cost = al.usage_cost(answer.body.get("usage"), q)
            async with state.pool.acquire() as conn:
                if cost is None:
                    attempts[-1]["usage"] = "missing or invalid: the whole bound stays counted as unknown"
                    await al.unknown(conn, rid)
                else:
                    await al.settle(conn, rid, cost)
        break
    return attempts, answer, reservations, cost


@_authenticated
async def chat(request: Request, being: str, side: str, payload: dict):
    return await execute_chat(request, being, side, payload, allow_fallbacks=True)


async def execute_chat(request: Request, being: str, side: str, payload: dict, *, allow_fallbacks: bool, pointer_override=None, record_hook=None):
    kind = payload.pop("kind", "chat")
    work_ref, request_ref = payload.pop("work_ref", None), payload.pop("request_ref", None)
    if kind not in CHAT_KINDS and not (kind == "wake" and pointer_override is not None):
        return JSONResponse({"error": f"kind must be one of {sorted(CHAT_KINDS)}"}, status_code=400)
    try:
        named = al.attribution(side, work_ref, request_ref)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    unknown = set(payload) - PASS_THROUGH
    if unknown:
        return JSONResponse({"error": f"unknown fields {sorted(unknown)}; the route comes from your pointer"},
                            status_code=400)
    if not isinstance(payload.get("messages"), list) or not payload["messages"]:
        return JSONResponse({"error": "messages must be a non-empty list"}, status_code=400)
    state = request.app.state
    pointer = pointer_override
    if pointer is None:
        async with state.pool.acquire() as conn:
            pointer = await conn.fetchrow("SELECT * FROM models.current_pointers WHERE being = $1 AND side = $2 "
                                          "AND kind = $3", being, side, kind)
    if pointer is None:
        return JSONResponse({"error": f"{being}'s {side} has no {kind} pointer; its creator sets one at birth"},
                            status_code=409)
    # Price before funded work (#96): each paid attempt is quoted and reserved against the open envelope before
    # dispatch, then settled to measured usage at the quoted prices; one the envelope can't cover is never sent.
    # The side's standing allowance is the ledger it is recorded under, never a cap.
    async with state.pool.acquire() as conn:
        try:
            aid = await al.resolve(conn, being, side)
        except al.Refused as e:
            return JSONResponse({"error": str(e), "refused": "allowance"}, status_code=402)
    attempts, answer, reservations, funded_cost = await _funded_attempts(
        state, aid, [pointer["route"], *(pointer["fallbacks"] if allow_fallbacks else [])], payload, (being, side, kind))
    usage = (answer.body.get("usage") or {}) if answer else {}
    choice = answer.body["choices"][0] if answer else {}
    async with state.pool.acquire() as conn, conn.transaction():
        if answer is not None and attempts[-1]["quote"] is not None:
            cost = funded_cost  # None when usage was missing: the bound is counted as unknown, not zero
        else:
            cost = await _cost(conn, answer.route, usage) if answer else None
        call_id = await conn.fetchval(
            "INSERT INTO models.calls (being, side, pointer_id, route, attempts, ok, error, latency_ms, "
            "prompt_tokens, completion_tokens, cost_usd, finish_reason, provider_request_id, kind, work_ref, "
            "request_ref) VALUES ($1,$2,$3,$4,$5::jsonb,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16) RETURNING id",
            being, side, pointer["id"], answer.route if answer else None, json.dumps(attempts), answer is not None,
            None if answer else "every route in the pointer failed", answer.latency_ms if answer else None,
            usage.get("prompt_tokens"), usage.get("completion_tokens"), cost, choice.get("finish_reason"),
            answer.body.get("id") if answer else None, kind, named["work_ref"], named["request_ref"])
        await _keep_words(conn, call_id, payload, choice.get("message") if answer else None)
        if record_hook is not None:
            await record_hook(conn, call_id, choice, attempts, answer is not None)
        if reservations:
            await conn.execute("UPDATE models.reservations SET call_id = $2 WHERE id = ANY($1::bigint[])",
                               reservations, call_id)
    if answer is None:
        # Each attempt keeps its own cause. Only when funding refused every route is this a budget refusal;
        # when nothing was dispatched and some route couldn't take the request as it is, it is unfit (the caller
        # may compact or change it); otherwise a provider failed.
        if all("refused" in a for a in attempts):
            return JSONResponse({"error": "every attempt was refused before dispatch: " + attempts[0]["refused"],
                                 "call_id": call_id, "attempts": attempts, "refused": "allowance"}, status_code=402)
        if all("refused" in a or "unfit" in a for a in attempts):
            return JSONResponse({"error": "no route in your pointer can take this request as it is",
                                 "call_id": call_id, "attempts": attempts, "unfit": True}, status_code=422)
        return JSONResponse({"error": "every route in your pointer failed", "call_id": call_id,
                             "attempts": attempts}, status_code=502)
    return JSONResponse({"call_id": call_id, "route": answer.route, "fallback_used": answer.route != pointer["route"],
                         "attempts": attempts, "message": choice.get("message"),
                         "finish_reason": choice.get("finish_reason"), "usage": usage,
                         "cost_usd": float(cost) if cost is not None else None})


def _tool_error(e):
    if isinstance(e, al.Refused):
        return JSONResponse({"error": str(e), "refused": "allowance"}, status_code=402)
    return JSONResponse({"error": str(e)}, status_code=400)


@_authenticated
async def admit_tool(request: Request, being: str, side: str, payload: dict):
    """A specialty tool call admitted before it runs (#96): the side's hourly limits for the kind, and a priced
    kind's bound against the open envelope. It names its work item and causing inside request for attribution."""
    allowed = {"kind", "longest_s", "operation", "work_ref", "request_ref"}
    if set(payload) - allowed or not {"kind", "longest_s", "operation"} <= set(payload):
        return JSONResponse({"error": f"give kind, longest_s and operation, optionally work_ref and request_ref"},
                            status_code=400)
    async with request.app.state.pool.acquire() as conn:
        try:
            got = await tool_ledger.admit(conn, being=being, side=side, kind=payload["kind"],
                                          longest_s=payload["longest_s"], operation=payload["operation"],
                                          work_ref=payload.get("work_ref"), request_ref=payload.get("request_ref"))
        except (al.Refused, ValueError) as e:
            return _tool_error(e)
    return JSONResponse(got)


@_authenticated
async def start_tool(request: Request, being: str, side: str, payload: dict):
    if set(payload) != {"admission"} or type(payload["admission"]) is not int:
        return JSONResponse({"error": "give admission"}, status_code=400)
    async with request.app.state.pool.acquire() as conn:
        try:
            return JSONResponse(await tool_ledger.start(conn, being=being, side=side, admission_id=payload["admission"]))
        except (al.Refused, ValueError) as e:
            return _tool_error(e)


@_authenticated
async def tool_status(request: Request, being: str, side: str, payload: dict):
    if set(payload) != {"admission"} or type(payload["admission"]) is not int:
        return JSONResponse({"error": "give admission"}, status_code=400)
    async with request.app.state.pool.acquire() as conn:
        try:
            return JSONResponse(await tool_ledger.status(conn, being=being, side=side, admission_id=payload["admission"]))
        except (al.Refused, ValueError) as e:
            return _tool_error(e)


@_authenticated
async def finish_tool(request: Request, being: str, side: str, payload: dict):
    if set(payload) - {"admission", "outcome", "usd"} or type(payload.get("admission")) is not int:
        return JSONResponse({"error": "give admission and outcome, optionally usd"}, status_code=400)
    async with request.app.state.pool.acquire() as conn:
        try:
            return JSONResponse(await tool_ledger.finish(conn, being=being, side=side,
                                                         admission_id=payload["admission"],
                                                         outcome=payload.get("outcome"), usd=payload.get("usd")))
        except (al.Refused, ValueError) as e:
            return _tool_error(e)


@_authenticated
async def quote(request: Request, being: str, side: str, payload: dict):
    return await execute_quote(request, being, side, payload, allow_fallbacks=True)


async def execute_quote(request: Request, being: str, side: str, payload: dict, *, allow_fallbacks: bool):
    """The price of a chat call before it is made (#96): a quote per route in the side's pointer, and what governs
    it: the open envelope (the only funding limit) and the side's stop and hourly limits. Nothing is dispatched or
    reserved."""
    kind = payload.pop("kind", "chat")
    work_ref, request_ref = payload.pop("work_ref", None), payload.pop("request_ref", None)
    if kind not in CHAT_KINDS or set(payload) - PASS_THROUGH:
        return JSONResponse({"error": "a quote takes a chat request's fields"}, status_code=400)
    try:
        al.attribution(side, work_ref, request_ref)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    async with request.app.state.pool.acquire() as conn:
        pointer = await conn.fetchrow("SELECT * FROM models.current_pointers WHERE being = $1 AND side = $2 "
                                      "AND kind = $3", being, side, kind)
        if pointer is None:
            return JSONResponse({"error": f"{being}'s {side} has no {kind} pointer"}, status_code=409)
        try:
            aid = await al.resolve(conn, being, side)
        except al.Refused as e:
            return JSONResponse({"error": str(e), "refused": "allowance"}, status_code=402)
        governing = await al.governing(conn, aid)
        quotes = []
        for route in [pointer["route"], *(pointer["fallbacks"] if allow_fallbacks else [])]:
            try:
                measured = fit.check(request.app.state.fit_profiles, route, dict(payload))
            except fit.Unfit as e:
                quotes.append({"route": route, **e.entry()})
                continue
            if route.split("/")[0] in providers.chat_hosts():
                quotes.append({"route": route, "estimate_usd": "0", "bound_usd": "0", "fit": measured,
                               "assumptions": ["ЗАУМ's own machine: nothing is paid per call"], "is_estimate": True})
                continue
            if rehearsals.is_script(route):
                quotes.append({"route": route, "estimate_usd": "0", "bound_usd": "0", "fit": measured,
                               "assumptions": ["a rehearsal: the answer comes from its script, nothing is paid"],
                               "is_estimate": True})
                continue
            try:
                quotes.append({**await al.quote(conn, route, dict(payload)), "fit": measured})
            except al.Refused as e:
                quotes.append({"route": route, "refused": str(e), "fit": measured})
    return JSONResponse({"quotes": quotes, "allowance": {"id": aid, **governing}})


@_authenticated
async def read_pointers(request: Request, being: str, side: str, payload: dict):
    if side != "inside":
        return JSONResponse({"error": "only a being's inside is told its models"}, status_code=403)
    async with request.app.state.pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM models.current_pointers WHERE being = $1", being)
    analyses: dict = {}
    for r in rows:
        if r["kind"] != "chat":
            analyses.setdefault(r["side"], {})[r["kind"]] = _pointer(r)
    return JSONResponse({"being": being, "pointers": {r["side"]: _pointer(r) for r in rows if r["kind"] == "chat"},
                         "analyses": analyses, "how_to_change": request.app.state.doctor_report})


@_authenticated
async def analysis_kinds(request: Request, being: str, side: str, payload: dict):
    """The analysis kinds the caller's side can run now, by name and what each gives; not which model runs it."""
    async with request.app.state.pool.acquire() as conn:
        rows = await conn.fetch("SELECT kind FROM models.current_pointers WHERE being = $1 AND side = $2 "
                                "AND kind <> 'chat'", being, side)
    have = {r["kind"] for r in rows}
    return JSONResponse({"kinds": {**{k: v for k, v in ANALYSES.items() if k in have}, "sound": SOUND},
                         "not_set": sorted(set(ANALYSES) - have)})


@_authenticated
async def spend(request: Request, being: str, side: str, payload: dict):
    return await read_spend(request, being)


async def read_spend(request: Request, being: str):
    """What the caller's being has spent on models, by this API's own record: today (UTC), the last hour and since
    its first call, by side, with every being's total today beside it and when a provider last refused for want
    of credit. Facts, as one line of text and as numbers."""
    async with request.app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT side, count(*) FILTER (WHERE at >= date_trunc('day', now())) AS calls_today,
                      COALESCE(sum(cost_usd) FILTER (WHERE at >= date_trunc('day', now())), 0) AS today,
                      COALESCE(sum(cost_usd) FILTER (WHERE at >= now() - interval '1 hour'), 0) AS hour,
                      COALESCE(sum(cost_usd), 0) AS ever, min(at) AS since
               FROM models.calls WHERE being = $1 AND ok GROUP BY side ORDER BY side""", being)
        everyone = await conn.fetchval("SELECT COALESCE(sum(cost_usd), 0) FROM models.calls WHERE ok AND at >= "
                                       "date_trunc('day', now())")
        refused = await conn.fetchval("SELECT max(at) FROM models.calls WHERE NOT ok AND attempts::text LIKE '%402%'")
        unpriced = await conn.fetchval("SELECT count(*) FROM models.calls WHERE being = $1 AND ok AND cost_usd IS NULL "
                                       "AND at >= date_trunc('day', now())", being)
    sides = {r["side"]: {"today_usd": round(float(r["today"]), 2), "calls_today": r["calls_today"],
                         "last_hour_usd": round(float(r["hour"]), 2), "ever_usd": round(float(r["ever"]), 2)}
             for r in rows}
    today = round(sum(v["today_usd"] for v in sides.values()), 2)
    hour = round(sum(v["last_hour_usd"] for v in sides.values()), 2)
    text = (f"{being} today (UTC) ${today:.2f}: " + ", ".join(
        f"{name} ${v['today_usd']:.2f} in {v['calls_today']} calls" for name, v in sides.items())
        + f"; in the last hour ${hour:.2f}; every being together today ${float(everyone):.2f}."
        + (f" {unpriced} of today's calls have no price in the record (pictures, and transcripts on ЗАУМ's own "
           "machine, which cost nothing)." if unpriced else "")
        + (f" A provider last refused a call for want of credit at {refused:%Y-%m-%d %H:%M} UTC." if refused else ""))
    return JSONResponse({"being": being, "sides": sides, "today_usd": today, "last_hour_usd": hour,
                         "all_beings_today_usd": round(float(everyone), 2),
                         "last_refused_for_credit": refused.isoformat() if refused else None, "text": text})


@_authenticated
async def image_routes(request: Request, being: str, side: str, payload: dict):
    """The text-to-image routes this installation has, with what each is for, and which is the caller's own."""
    images = runtime_config.installation()["images"]
    async with request.app.state.pool.acquire() as conn:
        pointer = await conn.fetchrow("SELECT * FROM models.current_pointers WHERE being = $1 AND side = $2 "
                                      "AND kind = 'image'", being, side)
    return JSONResponse({"routes": {r: v["about"] for r, v in images["routes"].items()}, "sizes": images["sizes"],
                         "yours": pointer["route"] if pointer else None})


async def _charge_media_envelope(state) -> int:
    async with state.pool.acquire() as conn, conn.transaction():
        return await envelope.charge(conn, attempt=True)


@_authenticated
async def make_image(request: Request, being: str, side: str, payload: dict):
    """One picture from words. The route is the caller's pointer for the kind image, unless the call names another
    of the installation's image routes; the picture is not kept here."""
    images = runtime_config.installation()["images"]
    prompt, route, size = payload.get("prompt"), payload.get("route"), payload.get("size")
    if not isinstance(prompt, str) or not prompt.strip():
        return JSONResponse({"error": "prompt must be some words"}, status_code=400)
    if size is not None and size not in images["sizes"]:
        return JSONResponse({"error": f"size must be one of {images['sizes']}"}, status_code=400)
    state = request.app.state
    async with state.pool.acquire() as conn:
        pointer = await conn.fetchrow("SELECT * FROM models.current_pointers WHERE being = $1 AND side = $2 "
                                      "AND kind = 'image'", being, side)
    if route is None:
        if pointer is None:
            return JSONResponse({"error": f"{being}'s {side} has no pointer for image, and the call named no route; "
                                          f"routes: {sorted(images['routes'])}"}, status_code=409)
        route = pointer["route"]
    if route not in images["routes"]:
        return JSONResponse({"error": f"no image route {route!r}; routes: {sorted(images['routes'])}"}, status_code=400)
    try:
        await _charge_media_envelope(state)
    except al.Refused as e:
        return JSONResponse({"error": str(e), "refused": "allowance"}, status_code=402)
    attempts, answer = [], None
    try:
        answer = await image(state.http, state.provider_keys, route, images["routes"][route]["path"], prompt, size,
                             state.provider_timeout_s)
        attempts.append({"route": route, "ok": True})
    except ProviderError as e:
        attempts.append({"route": route, "ok": False, "error": str(e), "status": e.status})
    async with state.pool.acquire() as conn:
        call_id = await conn.fetchval(
            "INSERT INTO models.calls (being, side, pointer_id, route, attempts, ok, error, latency_ms, cost_usd, kind) "
            "VALUES ($1,$2,$3,$4,$5::jsonb,$6,$7,$8,$9,'image') RETURNING id",
            being, side, pointer["id"] if pointer and pointer["route"] == route else None, route, json.dumps(attempts),
            answer is not None, None if answer else attempts[0]["error"], answer.latency_ms if answer else None, None)
    if answer is None:
        return JSONResponse({"error": "the image route failed", "call_id": call_id, "attempts": attempts},
                            status_code=502)
    body = answer.body
    return JSONResponse({"call_id": call_id, "route": route, "content_type": body["content_type"],
                         "data_b64": base64.b64encode(body["data"]).decode(), "width": body["width"],
                         "height": body["height"], "seed": body["seed"], "flagged": body["flagged"],
                         "cost_usd": None, "cost_note": "the price of a picture is not in the catalog yet"})


@_authenticated
async def analyze(request: Request, being: str, side: str, payload: dict):
    """Runs one analysis kind on one piece of media, by the caller's pointer for that kind. The media is not kept."""
    kind, media = payload.get("kind"), payload.get("media")
    if kind not in ANALYSES:
        return JSONResponse({"error": f"no analysis kind {kind!r}; kinds: {sorted(ANALYSES)}"}, status_code=400)
    if not isinstance(media, dict) or not isinstance(media.get("data_b64"), str) or not media.get("content_type"):
        return JSONResponse({"error": "media must be {content_type, data_b64}"}, status_code=400)
    try:
        data = base64.b64decode(media["data_b64"], validate=True)
    except ValueError as e:
        return JSONResponse({"error": f"media.data_b64 is not base64: {e}"}, status_code=400)
    state = request.app.state
    async with state.pool.acquire() as conn:
        pointer = await conn.fetchrow("SELECT * FROM models.current_pointers WHERE being = $1 AND side = $2 "
                                      "AND kind = $3", being, side, kind)
    if pointer is None:
        return JSONResponse({"error": f"{being}'s {side} has no pointer for {kind}; ask the model doctor"},
                            status_code=409)
    try:
        await _charge_media_envelope(state)
    except al.Refused as e:
        return JSONResponse({"error": str(e), "refused": "allowance"}, status_code=402)
    attempts, answer = [], None
    for route in [pointer["route"]]:
        try:
            if kind == "look":
                answer = await look(state.http, state.provider_keys, route, data, media["content_type"],
                                    payload.get("prompt"), state.provider_timeout_s)
            else:
                answer = await transcribe(state.http, state.provider_keys, route, data, media["content_type"],
                                          payload.get("language"), payload.get("prompt"),
                                          state.provider_timeout_s)
            attempts.append({"route": route, "ok": True})
            break
        except ProviderError as e:
            attempts.append({"route": route, "ok": False, "error": str(e), "status": e.status})
    seconds = answer.body.get("duration") if answer else None
    cost = Decimal(0) if answer and answer.route.split("/")[0] in providers.transcription_hosts() else None
    usage = (answer.body.get("usage") or {}) if answer and kind == "look" else {}
    async with state.pool.acquire() as conn:
        if usage:
            cost = await _cost(conn, answer.route, usage)
        call_id = await conn.fetchval(
            "INSERT INTO models.calls (being, side, pointer_id, route, attempts, ok, error, latency_ms, cost_usd, "
            "kind, input_seconds, prompt_tokens, completion_tokens) "
            "VALUES ($1,$2,$3,$4,$5::jsonb,$6,$7,$8,$9,$10,$11,$12,$13) RETURNING id",
            being, side, pointer["id"], answer.route if answer else None, json.dumps(attempts), answer is not None,
            None if answer else "every route in the pointer failed", answer.latency_ms if answer else None,
            cost, kind, seconds, usage.get("prompt_tokens"), usage.get("completion_tokens"))
    if answer is None:
        return JSONResponse({"error": "every route in your pointer failed", "call_id": call_id,
                             "attempts": attempts}, status_code=502)
    return JSONResponse({"call_id": call_id, "kind": kind, "route": answer.route,
                         "fallback_used": answer.route != pointer["route"], "attempts": attempts,
                         "result": answer.body, "cost_usd": float(cost) if cost is not None else None})


async def _frames(data: bytes, count: int) -> tuple:
    """A video's length in seconds, `count` frames of it evenly spaced as JPEGs, its (width, height), and whether
    it has sound: by ffprobe and ffmpeg."""
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "video"
        source.write_bytes(data)
        probe = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height,codec_type", "-of", "json",
            str(source), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await probe.communicate()
        if probe.returncode != 0:
            raise RuntimeError(f"ffprobe could not read the video: {err.decode()[:300]}")
        facts = json.loads(out)
        seconds = float(facts["format"]["duration"])
        frames = []
        for i in range(count):
            at = seconds * (i + 0.5) / count
            target = Path(folder) / f"frame_{i}.jpg"
            cut = await asyncio.create_subprocess_exec(
                "ffmpeg", "-v", "error", "-ss", f"{at:.3f}", "-i", str(source), "-frames:v", "1", "-q:v", "3",
                str(target), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            _, err = await cut.communicate()
            if cut.returncode != 0 or not target.exists():
                raise RuntimeError(f"ffmpeg could not take a frame at {at:.1f} s: {err.decode()[:300]}")
            frames.append({"at_s": round(at, 2), "content_type": "image/jpeg",
                           "data_b64": base64.b64encode(target.read_bytes()).decode()})
        streams = [x for x in facts.get("streams", []) if x.get("codec_type") == "video"]
        size = (streams[0].get("width"), streams[0].get("height")) if streams else (None, None)
        return seconds, frames, size, \
            any(x.get("codec_type") == "audio" for x in facts.get("streams", []))


@_authenticated
async def video_routes(request: Request, being: str, side: str, payload: dict):
    """The video routes this installation has, with what each takes and what is known of it."""
    return JSONResponse({"routes": {r: {"takes": v["takes"], "about": v["about"]}
                                    for r, v in runtime_config.installation()["videos"]["routes"].items()}})


@_authenticated
async def make_video(request: Request, being: str, side: str, payload: dict):
    """One short video from words, or from words and a first picture. The route is named in the call, or is the
    caller's pointer for the kind video. The answer carries the video, its length and size, and some frames of it,
    evenly spaced, so that the caller can have them looked at. Nothing is kept here."""
    videos = runtime_config.installation()["videos"]
    prompt, route, picture = payload.get("prompt"), payload.get("route"), payload.get("picture")
    if not isinstance(prompt, str) or not prompt.strip():
        return JSONResponse({"error": "prompt must be some words"}, status_code=400)
    state = request.app.state
    async with state.pool.acquire() as conn:
        pointer = await conn.fetchrow("SELECT * FROM models.current_pointers WHERE being = $1 AND side = $2 "
                                      "AND kind = 'video'", being, side)
    if route is None:
        if pointer is None:
            return JSONResponse({"error": f"{being}'s {side} has no pointer for video, and the call named no route; "
                                          f"routes: {sorted(videos['routes'])}"}, status_code=409)
        route = pointer["route"]
    if route not in videos["routes"]:
        return JSONResponse({"error": f"no video route {route!r}; routes: {sorted(videos['routes'])}"}, status_code=400)
    takes = videos["routes"][route]["takes"]
    if (takes == "words and a first picture") != (picture is not None):
        return JSONResponse({"error": f"{route} takes {takes}"}, status_code=400)
    first = None
    if picture is not None:
        try:
            first = (base64.b64decode(picture["data_b64"], validate=True), picture["content_type"])
        except (ValueError, KeyError, TypeError) as e:
            return JSONResponse({"error": f"picture must be {{content_type, data_b64}}: {e}"}, status_code=400)
    try:
        await _charge_media_envelope(state)
    except al.Refused as e:
        return JSONResponse({"error": str(e), "refused": "allowance"}, status_code=402)
    attempts, answer = [], None
    try:
        answer = await video(state.http, state.provider_keys, route, videos["routes"][route]["path"], prompt, first,
                             videos["timeout_s"])
        attempts.append({"route": route, "ok": True})
    except ProviderError as e:
        attempts.append({"route": route, "ok": False, "error": str(e), "status": e.status})
    async with state.pool.acquire() as conn:
        call_id = await conn.fetchval(
            "INSERT INTO models.calls (being, side, pointer_id, route, attempts, ok, error, latency_ms, cost_usd, kind) "
            "VALUES ($1,$2,$3,$4,$5::jsonb,$6,$7,$8,$9,'video') RETURNING id",
            being, side, pointer["id"] if pointer and pointer["route"] == route else None, route, json.dumps(attempts),
            answer is not None, None if answer else attempts[0]["error"], answer.latency_ms if answer else None, None)
    if answer is None:
        return JSONResponse({"error": "the video route failed", "call_id": call_id, "attempts": attempts},
                            status_code=502)
    body = answer.body
    seconds, frames, (width, height), sound = await _frames(body["data"], videos["review_frames"])
    return JSONResponse({"call_id": call_id, "route": route, "content_type": body["content_type"],
                         "data_b64": base64.b64encode(body["data"]).decode(), "bytes": len(body["data"]),
                         "seconds": seconds, "width": width, "height": height, "has_sound": sound, "frames": frames,
                         "seed": body["seed"], "took_ms": answer.latency_ms, "billable_units": body["billable_units"],
                         "cost_usd": None, "cost_note": "the price of a video is not in the catalog yet"})


def words_parts(payload: dict) -> list[tuple[int, str, str, str]]:
    """A chat request as the parts it is kept as (db/004_call_text.sql): (seq, role, sha256, text) for the tools
    offered (seq 0, when there are any) and for each message in order (seq 1 on). Each part is its JSON with sorted
    keys, so the same message hashes the same in every call."""
    parts = []
    if payload.get("tools"):
        parts.append((0, "tools", payload["tools"]))
    parts += [(i, str(m.get("role", "?")) if isinstance(m, dict) else "?", m)
              for i, m in enumerate(payload["messages"], 1)]
    out = []
    for seq, role, value in parts:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        out.append((seq, role, hashlib.sha256(text.encode()).hexdigest(), text))
    return out


async def _keep_words(conn, call_id: int, payload: dict, reply: Optional[dict]) -> None:
    """Keeps what a chat call sent and what came back, beside its row in models.calls."""
    parts = words_parts(payload)
    await conn.executemany("INSERT INTO models.text_parts (sha256, content, chars) VALUES ($1, $2, $3) "
                           "ON CONFLICT (sha256) DO NOTHING", [(h, t, len(t)) for _, _, h, t in parts])
    await conn.executemany("INSERT INTO models.call_parts (call_id, seq, role, sha256) VALUES ($1, $2, $3, $4)",
                           [(call_id, seq, role, h) for seq, role, h, _ in parts])
    await conn.execute("INSERT INTO models.call_replies (call_id, reply, options) VALUES ($1, $2::jsonb, $3::jsonb)",
                       call_id, json.dumps(reply, ensure_ascii=False) if reply is not None else None,
                       json.dumps({k: v for k, v in payload.items() if k not in ("messages", "tools")},
                                  ensure_ascii=False))


async def _record(state, being: str, side: str, kind: str, route: str, answer, error: Optional[str]) -> int:
    attempts = [{"route": route, "ok": answer is not None, **({"error": error} if error else {}),
                 **({"characters_billed": answer.body.get("characters_billed")} if answer else {})}]
    async with state.pool.acquire() as conn:
        return await conn.fetchval(
            "INSERT INTO models.calls (being, side, pointer_id, route, attempts, ok, error, latency_ms, cost_usd, kind) "
            "VALUES ($1,$2,NULL,$3,$4::jsonb,$5,$6,$7,NULL,$8) RETURNING id",
            being, side, route, json.dumps(attempts), answer is not None, error,
            answer.latency_ms if answer else None, kind)


@_authenticated
async def read_voices(request: Request, being: str, side: str, payload: dict):
    """The voices a being may speak with, the models that speak, and how much of the account's speech is used."""
    voice, state = runtime_config.installation()["voice"], request.app.state
    try:
        return JSONResponse({"voices": await providers.voices(state.http, state.provider_keys, voice["categories"], voice["also"], 60),
                             "models": voice["models"],
                             "account": await providers.account(state.http, state.provider_keys, 60)})
    except ProviderError as e:
        return JSONResponse({"error": str(e)}, status_code=502)


@_authenticated
async def make_speech(request: Request, being: str, side: str, payload: dict):
    """Words spoken aloud by one of the voices a being may use. The sound is not kept here."""
    voice, state = runtime_config.installation()["voice"], request.app.state
    text, who, model = payload.get("text"), payload.get("voice"), payload.get("model")
    if not isinstance(text, str) or not text.strip() or model not in voice["models"]:
        return JSONResponse({"error": f"give text, a voice and a model, one of {sorted(voice['models'])}"}, status_code=400)
    try:
        allowed = {v["voice"] for v in await providers.voices(state.http, state.provider_keys, voice["categories"], voice["also"], 60)}
    except ProviderError as e:
        return JSONResponse({"error": str(e)}, status_code=502)
    if who not in allowed:
        return JSONResponse({"error": f"{who!r} is not a voice you may speak with; /voices lists them. Voices cloned "
                                      "from real people are in the account and are not for beings."}, status_code=403)
    try:
        await _charge_media_envelope(state)
    except al.Refused as e:
        return JSONResponse({"error": str(e), "refused": "allowance"}, status_code=402)
    answer, error = None, None
    try:
        answer = await providers.speech(state.http, state.provider_keys, who, model, text, voice["timeout_s"])
    except ProviderError as e:
        error = str(e)
    call_id = await _record(state, being, side, "speech", f"elevenlabs/elevenlabs/{model}", answer, error)
    if answer is None:
        return JSONResponse({"error": f"the speech failed: {error}", "call_id": call_id}, status_code=502)
    return JSONResponse({"call_id": call_id, "route": answer.route, "content_type": answer.body["content_type"],
                         "data_b64": base64.b64encode(answer.body["data"]).decode(), "characters": len(text),
                         "characters_billed": answer.body["characters_billed"], "took_ms": answer.latency_ms,
                         "account": await providers.account(state.http, state.provider_keys, 60)})


@_authenticated
async def make_sound(request: Request, being: str, side: str, payload: dict):
    """A sound that is not speech (an effect, an ambience, a short piece of music), from words describing it."""
    voice, state = runtime_config.installation()["voice"], request.app.state
    text, seconds = payload.get("text"), payload.get("seconds")
    if not isinstance(text, str) or not text.strip() or (seconds is not None and not isinstance(seconds, (int, float))):
        return JSONResponse({"error": "give text describing the sound, and optionally seconds"}, status_code=400)
    try:
        await _charge_media_envelope(state)
    except al.Refused as e:
        return JSONResponse({"error": str(e), "refused": "allowance"}, status_code=402)
    answer, error = None, None
    try:
        answer = await providers.sound(state.http, state.provider_keys, text, seconds, voice["timeout_s"])
    except ProviderError as e:
        error = str(e)
    call_id = await _record(state, being, side, "sound", "elevenlabs/elevenlabs/sound-generation", answer, error)
    if answer is None:
        return JSONResponse({"error": f"the sound failed: {error}", "call_id": call_id}, status_code=502)
    return JSONResponse({"call_id": call_id, "route": answer.route, "content_type": answer.body["content_type"],
                         "data_b64": base64.b64encode(answer.body["data"]).decode(),
                         "characters_billed": answer.body["characters_billed"], "took_ms": answer.latency_ms,
                         "account": await providers.account(state.http, state.provider_keys, 60)})


@_authenticated
async def design_voice(request: Request, being: str, side: str, payload: dict):
    """Previews of a new voice made from a description. Nothing is kept in the account until one is kept."""
    voice, state = runtime_config.installation()["voice"], request.app.state
    description, text = payload.get("description"), payload.get("sample_text")
    if not isinstance(description, str) or not description.strip() or (
            text is not None and not (isinstance(text, str) and 100 <= len(text) <= 1000)):
        return JSONResponse({"error": "give description, and optionally sample_text of 100 to 1000 characters"},
                            status_code=400)
    try:
        await _charge_media_envelope(state)
    except al.Refused as e:
        return JSONResponse({"error": str(e), "refused": "allowance"}, status_code=402)
    answer, error = None, None
    try:
        answer = await providers.design_voice(state.http, state.provider_keys, description, text, voice["timeout_s"])
    except ProviderError as e:
        error = str(e)
    call_id = await _record(state, being, side, "voice_design", "elevenlabs/elevenlabs/text-to-voice", answer, error)
    if answer is None:
        return JSONResponse({"error": f"the voice design failed: {error}", "call_id": call_id}, status_code=502)
    return JSONResponse({"call_id": call_id, "sample_text": answer.body.get("text"),
                         "previews": [{"preview": p["generated_voice_id"], "content_type": p.get("media_type") or "audio/mpeg",
                                       "data_b64": p["audio_base_64"], "seconds": p.get("duration_secs")}
                                      for p in answer.body.get("previews", [])],
                         "characters_billed": answer.body["characters_billed"], "took_ms": answer.latency_ms,
                         "account": await providers.account(state.http, state.provider_keys, 60)})


@_authenticated
async def keep_voice(request: Request, being: str, side: str, payload: dict):
    """Keeps a designed voice's preview in the account as a voice to speak with, marked with the being that made it."""
    voice, state = runtime_config.installation()["voice"], request.app.state
    preview, name, description = payload.get("preview"), payload.get("name"), payload.get("description")
    if not all(isinstance(x, str) and x.strip() for x in (preview, name, description)):
        return JSONResponse({"error": "give preview, name and description"}, status_code=400)
    try:
        kept = await providers.keep_voice(state.http, state.provider_keys, preview, name, description,
                                          {"made_by": being, "side": side}, voice["timeout_s"])
    except ProviderError as e:
        return JSONResponse({"error": f"the voice was not kept: {e}"}, status_code=502)
    return JSONResponse({"voice": kept["voice_id"], "name": kept.get("name"), "category": kept.get("category")})


async def _run(*command: str) -> bytes:
    process = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await process.communicate()
    if process.returncode != 0:
        raise RuntimeError(f"{command[0]} failed: {err.decode(errors='replace')[-600:]}")
    return out


@_authenticated
async def assemble(request: Request, being: str, side: str, payload: dict):
    """One video put together from pictures and clips, in order, with sounds laid over it: by ffmpeg on this host.
    Each part is {content_type, data_b64, seconds (for a picture)}; each sound is {content_type, data_b64, start_s,
    volume}. The video is as long as its parts; a clip's own sound is left out. Nothing is kept here."""
    import tempfile
    media = runtime_config.installation()["assembly"]
    parts, sounds = payload.get("parts"), payload.get("sounds") or []
    shape, fit = payload.get("shape", media["shape"]), payload.get("fit", "fit")
    if not isinstance(parts, list) or not parts or shape not in media["shapes"] or fit not in ("fit", "fill"):
        return JSONResponse({"error": f"give parts (one or more), shape (one of {sorted(media['shapes'])}) and fit "
                                      "(fit or fill)"}, status_code=400)
    width, height = media["shapes"][shape]
    scale = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:"
             "color=black" if fit == "fit" else
             f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}")
    try:
        with tempfile.TemporaryDirectory() as folder:
            command, filters, total = ["ffmpeg", "-v", "error", "-y"], [], 0.0
            for i, part in enumerate(parts):
                path = Path(folder) / f"part{i}"
                path.write_bytes(base64.b64decode(part["data_b64"], validate=True))
                if part["content_type"].startswith("image/"):
                    seconds = float(part.get("seconds") or media["picture_seconds"])
                    command += ["-loop", "1", "-t", f"{seconds:.3f}", "-i", str(path)]
                elif part["content_type"].startswith("video/"):
                    seconds = float(json.loads(await _run("ffprobe", "-v", "error", "-show_entries", "format=duration",
                                                          "-of", "json", str(path)))["format"]["duration"])
                    command += ["-i", str(path)]
                else:
                    return JSONResponse({"error": f"part {i + 1} is {part['content_type']}, neither a picture nor "
                                                  "a video"}, status_code=400)
                total += seconds
                filters.append(f"[{i}:v]{scale},setsar=1,fps={media['fps']},format=yuv420p[v{i}]")
            filters.append("".join(f"[v{i}]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=0[v]")
            for j, track in enumerate(sounds):
                path = Path(folder) / f"sound{j}"
                path.write_bytes(base64.b64decode(track["data_b64"], validate=True))
                command += ["-i", str(path)]
                filters.append(f"[{len(parts) + j}:a]adelay={int(float(track.get('start_s') or 0) * 1000)}:all=1,"
                               f"volume={float(track.get('volume') or 1.0)}[a{j}]")
            maps = ["-map", "[v]"]
            if sounds:
                filters.append("".join(f"[a{j}]" for j in range(len(sounds)))
                               + f"amix=inputs={len(sounds)}:duration=longest:normalize=0[a]")
                maps += ["-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
            out = Path(folder) / "out.mp4"
            await _run(*command, "-filter_complex", ";".join(filters), *maps, "-t", f"{total:.3f}", "-c:v", "libx264",
                       "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(out))
            data = out.read_bytes()
    except (KeyError, TypeError, ValueError) as e:
        return JSONResponse({"error": f"a part or a sound is not as it should be: {type(e).__name__}: {e}"}, status_code=400)
    except RuntimeError as e:
        return JSONResponse({"error": str(e)}, status_code=502)
    seconds, frames, (w, h), has_sound = await _frames(data, media["review_frames"])
    return JSONResponse({"content_type": "video/mp4", "data_b64": base64.b64encode(data).decode(), "bytes": len(data),
                         "seconds": seconds, "width": w, "height": h, "has_sound": has_sound, "frames": frames})


@_authenticated
async def hear(request: Request, being: str, side: str, payload: dict):
    """A sound's measures on a clock (apis/model/hearing.py) and a spectrogram of it. No model is called."""
    import tempfile
    import numpy as np
    from apis.model import hearing
    media = payload.get("media")
    try:
        data = base64.b64decode(media["data_b64"], validate=True)
    except (ValueError, KeyError, TypeError) as e:
        return JSONResponse({"error": f"media must be {{content_type, data_b64}}: {e}"}, status_code=400)
    started = time.monotonic()
    try:
        with tempfile.TemporaryDirectory() as folder:
            source, picture = Path(folder) / "sound", Path(folder) / "spectrogram.png"
            source.write_bytes(data)
            pcm = await _run("ffmpeg", "-v", "error", "-i", str(source), "-vn", "-ac", "1", "-ar", str(hearing.SR),
                             "-f", "s16le", "-")
            await _run("ffmpeg", "-v", "error", "-y", "-i", str(source), "-vn", "-lavfi",
                       "showspectrumpic=s=1400x500:legend=1:scale=log:fscale=log", str(picture))
            spectrogram = picture.read_bytes()
    except RuntimeError as e:
        return JSONResponse({"error": f"the sound could not be read: {e}"}, status_code=400)
    measures = await asyncio.to_thread(hearing.measure, np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0)
    return JSONResponse({"route": "local/zaum/hearing", "measures": measures, "took_ms": int((time.monotonic() - started) * 1000),
                         "spectrogram": {"content_type": "image/png", "data_b64": base64.b64encode(spectrogram).decode(),
                                         "about": "time runs left to right, pitch low to high (a log scale), "
                                                  "brighter is louder"}})


def _doctor() -> dict:
    return runtime_config.installation()["model_doctor"]


def _route_refused(kind: str, route: str) -> Optional[str]:
    """Why this API cannot serve `route` for `kind`, or None if it can."""
    if not isinstance(route, str) or route.count("/") != 2:
        return f"{route!r} is not a route: inference_provider/model_provider/model"
    if kind in CHAT_KINDS and route.split("/", 1)[0] not in providers.CLOUD_CHAT_PROVIDERS:
        host, model = route.split("/", 1)
        hosts = providers.chat_hosts()
        if host not in hosts:
            return (f"{route} cannot be served for {kind}: chat is wired through "
                    f"{sorted(providers.CLOUD_CHAT_PROVIDERS)} and configured hosts {sorted(hosts)}")
        if model not in hosts[host]["served_as"]:
            return f"{route} cannot be served: {host} serves {sorted(hosts[host]['served_as'])}"
    if kind == "image" and route not in runtime_config.installation()["images"]["routes"]:
        return (f"{route} is not one of the installation's image routes: "
                f"{sorted(runtime_config.installation()['images']['routes'])}")
    if kind == "video" and route not in runtime_config.installation()["videos"]["routes"]:
        return (f"{route} is not one of the installation's video routes: "
                f"{sorted(runtime_config.installation()['videos']['routes'])}")
    if kind == "look" and route.split("/", 1)[0] not in providers.CLOUD_CHAT_PROVIDERS | set(providers.chat_hosts()):
        return f"{route} cannot be served for look"
    if kind == "transcript" and route.split("/")[0] not in ({"openai"} | set(providers.transcription_hosts())):
        return f"{route} cannot be served for {kind}: transcription is wired for openai and {sorted(providers.transcription_hosts())}"
    return None


@_authenticated
async def set_pointer(request: Request, being: str, side: str, payload: dict):
    """The model doctor's one power: a new pointer for a being's side and kind, at that being's request. Nothing is
    overwritten; the new row becomes the current pointer and the old ones stay as its history."""
    if being != _doctor()["being"] or side != "outside":
        return JSONResponse({"error": "only the model doctor's outside changes a being's models"}, status_code=403)
    target, target_side = request.path_params["being"], request.path_params["side"]
    kind, route, reason = payload.get("kind", "chat"), payload.get("route"), payload.get("reason")
    fallbacks, asked_by = payload.get("fallbacks", []), payload.get("asked_by")
    if target_side not in ("inside", "outside"):
        return JSONResponse({"error": "side must be inside or outside"}, status_code=400)
    if kind not in CHAT_KINDS | set(ANALYSES) | {"image", "video"}:
        return JSONResponse({"error": f"kind must be one of {sorted(CHAT_KINDS | set(ANALYSES) | {'image', 'video'})}"},
                            status_code=400)
    if not isinstance(reason, str) or not reason.strip() or not isinstance(asked_by, str) or not asked_by.strip():
        return JSONResponse({"error": "reason (why) and asked_by (who asked for the change, and where) are both "
                                      "required: a model changes at its being's request"}, status_code=400)
    if not isinstance(fallbacks, list) or not all(isinstance(f, str) for f in fallbacks):
        return JSONResponse({"error": "fallbacks must be a list of routes"}, status_code=400)
    for r in [route, *fallbacks]:
        refused = _route_refused(kind, r)
        if refused:
            return JSONResponse({"error": refused}, status_code=400)
    known = {p.parent.name for p in Path(os.environ["MODEL_API_BEINGS_DIR"]).glob("*/keys.json")}
    if target not in known:
        return JSONResponse({"error": f"there is no being {target!r}; beings: {sorted(known)}"}, status_code=404)
    async with request.app.state.pool.acquire() as conn:
        before = await conn.fetchrow("SELECT * FROM models.current_pointers WHERE being = $1 AND side = $2 AND "
                                     "kind = $3", target, target_side, kind)
        row = await conn.fetchrow(
            "INSERT INTO models.pointers (being, side, kind, route, fallbacks, set_by, reason, source) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb) RETURNING *",
            target, target_side, kind, route, fallbacks, being, reason,
            json.dumps({"asked_by": asked_by, "replaces_pointer": before["id"] if before else None}))
    return JSONResponse({"set": {**_pointer(row), "kind": kind}, "before": _pointer(before)}, status_code=201)


@_authenticated
async def record_query(request: Request, being: str, side: str, payload: dict):
    """The model doctor's reading of the whole record, with one read-only SQL query: every call, every pointer and
    its history, the catalog and its prices, and the history carried over from before."""
    doctor = _doctor()
    if being != doctor["being"]:
        return JSONResponse({"error": "only the model doctor reads the whole record"}, status_code=403)
    sql = payload.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        return JSONResponse({"error": "sql must be a non-empty string"}, status_code=400)
    conn = await request.app.state.pool.acquire()
    try:
        async with conn.transaction(readonly=True):
            await conn.execute('SET LOCAL ROLE "zaum_models_reader"')
            await conn.execute(f"SET LOCAL statement_timeout = '{int(doctor['query_timeout_s'])}s'")
            rows = await conn.fetch(sql)
    except asyncpg.PostgresError as e:
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=400)
    finally:
        await request.app.state.pool.release(conn)
    limit = doctor["query_rows"]
    plain = lambda v: v if isinstance(v, (int, float, str, bool, type(None), list, dict)) else str(v)
    return JSONResponse({"rows": [{k: plain(v) for k, v in r.items()} for r in rows[:limit]], "count": len(rows),
                         "shown": min(len(rows), limit)})


@_authenticated
async def probe(request: Request, being: str, side: str, payload: dict):
    """One small call to a route, to learn whether it answers now: the model doctor's test of a model before it
    advises it. Recorded like any call, under the doctor's own name, as kind probe."""
    doctor = _doctor()
    if being != doctor["being"] or side != "outside":
        return JSONResponse({"error": "only the model doctor's outside probes a route"}, status_code=403)
    route = payload.get("route")
    refused = _route_refused("chat", route)
    if refused:
        return JSONResponse({"error": refused}, status_code=400)
    state = request.app.state
    ask = {"messages": [{"role": "user", "content": doctor["probe_words"]}], "max_tokens": doctor["probe_max_tokens"]}
    attempts, answer = [], None
    try:
        answer = await call(state.http, state.provider_keys, route, ask, state.provider_timeout_s)
        attempts.append({"route": route, "ok": True})
    except ProviderError as e:
        attempts.append({"route": route, "ok": False, "error": str(e), "status": e.status})
    usage = (answer.body.get("usage") or {}) if answer else {}
    async with state.pool.acquire() as conn:
        cost = await _cost(conn, route, usage) if answer else None
        call_id = await conn.fetchval(
            "INSERT INTO models.calls (being, side, route, attempts, ok, error, latency_ms, prompt_tokens, "
            "completion_tokens, cost_usd, kind) VALUES ($1,$2,$3,$4::jsonb,$5,$6,$7,$8,$9,$10,'probe') RETURNING id",
            being, side, route, json.dumps(attempts), answer is not None,
            None if answer else attempts[0]["error"], answer.latency_ms if answer else None,
            usage.get("prompt_tokens"), usage.get("completion_tokens"), cost)
    said = ((answer.body["choices"][0].get("message") or {}).get("content") if answer else None)
    return JSONResponse({"route": route, "ok": answer is not None, "latency_ms": answer.latency_ms if answer else None,
                         "said": said, "error": None if answer else attempts[0]["error"], "call_id": call_id,
                         "cost_usd": float(cost) if cost is not None else None})


@_authenticated
async def replay(request: Request, being: str, side: str, payload: dict):
    """A past chat or summary call sent again, word for word as it was kept (db/004_call_text.sql), to another route:
    the model doctor's way to see how a route would have answered a being's real call. Recorded under the doctor's
    own name as kind replay, with its words kept like any call's; nothing reaches the being."""
    doctor = _doctor()
    if being != doctor["being"] or side != "outside":
        return JSONResponse({"error": "only the model doctor's outside replays a call"}, status_code=403)
    route, of = payload.get("route"), payload.get("call_id")
    refused = _route_refused("chat", route)
    if refused:
        return JSONResponse({"error": refused}, status_code=400)
    if not isinstance(of, int):
        return JSONResponse({"error": "call_id must be the id of a kept chat or summary call"}, status_code=400)
    state = request.app.state
    async with state.pool.acquire() as conn:
        original = await conn.fetchrow("SELECT c.*, r.reply, r.options FROM models.calls c JOIN models.call_replies r "
                                       "ON r.call_id = c.id WHERE c.id = $1", of)
        parts = await conn.fetch("SELECT p.seq, t.content FROM models.call_parts p JOIN models.text_parts t USING "
                                 "(sha256) WHERE p.call_id = $1 ORDER BY p.seq", of)
    if original is None or not parts:
        return JSONResponse({"error": f"call {of} has no kept words; calls are kept from 2026-11-12 04:20 UTC on"},
                            status_code=404)
    ask = dict(json.loads(original["options"]) if isinstance(original["options"], str) else original["options"])
    ask["messages"] = [json.loads(p["content"]) for p in parts if p["seq"] > 0]
    tools = [json.loads(p["content"]) for p in parts if p["seq"] == 0]
    if tools:
        ask["tools"] = tools[0]
    attempts, answer = [], None
    try:
        answer = await call(state.http, state.provider_keys, route, ask, state.provider_timeout_s)
        attempts.append({"route": route, "ok": True, "replay_of": of})
    except ProviderError as e:
        attempts.append({"route": route, "ok": False, "error": str(e), "status": e.status, "replay_of": of})
    usage = (answer.body.get("usage") or {}) if answer else {}
    choice = answer.body["choices"][0] if answer else {}
    async with state.pool.acquire() as conn, conn.transaction():
        cost = await _cost(conn, route, usage) if answer else None
        call_id = await conn.fetchval(
            "INSERT INTO models.calls (being, side, route, attempts, ok, error, latency_ms, prompt_tokens, "
            "completion_tokens, cost_usd, finish_reason, kind) VALUES ($1,$2,$3,$4::jsonb,$5,$6,$7,$8,$9,$10,$11,"
            "'replay') RETURNING id", being, side, route, json.dumps(attempts), answer is not None,
            None if answer else attempts[0]["error"], answer.latency_ms if answer else None,
            usage.get("prompt_tokens"), usage.get("completion_tokens"), cost, choice.get("finish_reason"))
        await _keep_words(conn, call_id, ask, choice.get("message") if answer else None)
    reply = original["reply"]
    return JSONResponse({
        "call_id": call_id, "replay_of": of, "route": route, "ok": answer is not None,
        "error": None if answer else attempts[0]["error"],
        "original": {"being": original["being"], "side": original["side"], "kind": original["kind"],
                     "route": original["route"], "latency_ms": original["latency_ms"],
                     "prompt_tokens": original["prompt_tokens"], "completion_tokens": original["completion_tokens"],
                     "cost_usd": float(original["cost_usd"]) if original["cost_usd"] is not None else None,
                     "reply": json.loads(reply) if isinstance(reply, str) else reply},
        "replayed": {"latency_ms": answer.latency_ms if answer else None, "prompt_tokens": usage.get("prompt_tokens"),
                     "completion_tokens": usage.get("completion_tokens"),
                     "cost_usd": float(cost) if cost is not None else None, "reply": choice.get("message")}})


@asynccontextmanager
async def lifespan(app: Starlette):
    app.state.callers = Callers(Path(os.environ["MODEL_API_BEINGS_DIR"]))
    # Outside tokens: MODEL_API_TOKENS names {"host", "broker_keys", "deny_list"}; without it no token is accepted.
    from identity import tokens
    app.state.tokens = tokens.load_config(os.environ["MODEL_API_TOKENS"]) if os.environ.get("MODEL_API_TOKENS") else None
    app.state.provider_keys = read_provider_keys()
    app.state.provider_timeout_s = float(runtime_config.installation()["model_api"]["provider_timeout_s"])
    # Required: with no manifest named, the API doesn't start; with an empty one, every chat route is refused.
    app.state.fit_profiles = fit.load(runtime_config.installation()["model_api"]["fit_profiles"])
    report = Path(__file__).with_name("doctor_report.md")
    app.state.doctor_report = report.read_text() if report.exists() else None
    app.state.pool = await asyncpg.create_pool(os.environ["MODEL_API_DSN"], min_size=1, max_size=10)
    app.state.http = httpx.AsyncClient()
    try:
        yield
    finally:
        await app.state.http.aclose()
        await app.state.pool.close()


app = Starlette(lifespan=lifespan, routes=[
    Route("/chat", chat, methods=["POST"]),
    Route("/quote", quote, methods=["POST"]),
    Route("/tools/admit", admit_tool, methods=["POST"]),
    Route("/tools/start", start_tool, methods=["POST"]),
    Route("/tools/finish", finish_tool, methods=["POST"]),
    Route("/tools/status", tool_status, methods=["POST"]),
    Route("/pointers", read_pointers, methods=["GET"]),
    Route("/analysis/kinds", analysis_kinds, methods=["GET"]),
    Route("/analyze", analyze, methods=["POST"]),
    Route("/spend", spend, methods=["GET"]),
    Route("/image", make_image, methods=["POST"]),
    Route("/image/routes", image_routes, methods=["GET"]),
    Route("/voices", read_voices, methods=["GET"]),
    Route("/voices/design", design_voice, methods=["POST"]),
    Route("/voices/keep", keep_voice, methods=["POST"]),
    Route("/speech", make_speech, methods=["POST"]),
    Route("/sound", make_sound, methods=["POST"]),
    Route("/assemble", assemble, methods=["POST"]),
    Route("/hear", hear, methods=["POST"]),
    Route("/video", make_video, methods=["POST"]),
    Route("/video/routes", video_routes, methods=["GET"]),
    Route("/pointers/{being}/{side}", set_pointer, methods=["PUT"]),
    Route("/record/query", record_query, methods=["POST"]),
    Route("/replay", replay, methods=["POST"]),
    Route("/probe", probe, methods=["POST"]),
])
