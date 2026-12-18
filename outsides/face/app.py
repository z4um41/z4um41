"""FastAPI application for ZAUM's Unified Voice & Web Face outside."""
from __future__ import annotations

import base64
import json
import os
import uuid
from typing import Any
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from outsides.common import ZaumOutsideClient
from .brain import PersonalFaceBrain
from .handoff import (
    HandoffNotConfiguredError,
    HostControlPlaneHandoff,
    OnboardingHandoffHook,
    StandaloneHandoff,
)
from .pipeline import BaseVoicePipeline, DEFAULT_GREETING, create_pipeline
from .pots import ChallengeCard, PotsAuthError, PotsAuthPolicy, build_pots_incoming_twiml, build_pots_pin_twiml
from .site_ingest import PublicSiteKnowledgeStore
from .turn_taking import evaluate_turn_end
from .twilio import build_voice_twiml, handle_media_stream, verify_twilio_signature
from .web import render_face_html
from .widget import WIDGET_JS


class HandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    caller_name: str = Field(min_length=1, max_length=120)
    caller_phone: str | None = Field(default=None, max_length=40)
    invited_by: str = Field(min_length=1, max_length=120)


def _resolve_auto_brain(explicit_brain: PersonalFaceBrain | None) -> PersonalFaceBrain | None:
    if explicit_brain is not None:
        return explicit_brain
    brain_mode = os.environ.get("ZAUM_FACE_BRAIN", "").strip().lower()
    if brain_mode in ("off", "0", "false", "no"):
        return None
    if brain_mode in ("auto", "1", "true", "yes", "on", "anthropic", "openai", "huggingface"):
        if not PersonalFaceBrain.has_configured_provider():
            return None
        preferred = brain_mode if brain_mode in ("anthropic", "openai", "huggingface") else None
        return PersonalFaceBrain(provider=preferred)
    return None


def create_face_app(
    *,
    pipeline: BaseVoicePipeline | None = None,
    client: ZaumOutsideClient | None = None,
    handoff: OnboardingHandoffHook | None = None,
    pots_policy: PotsAuthPolicy | None = None,
    greeting: str = DEFAULT_GREETING,
    sms_sender: Any = None,
    twilio_auth_token: str | None = None,
    brain: PersonalFaceBrain | None = None,
) -> FastAPI:
    mode = os.environ.get("ZAUM_VOICE_PIPELINE", "mock")
    active_brain = _resolve_auto_brain(brain)
    active_pipeline = pipeline or create_pipeline(mode, client=client, greeting=greeting, brain=active_brain)
    if handoff is not None:
        active_handoff: OnboardingHandoffHook = handoff
    else:
        host_url = os.environ.get("ZAUM_HOST_CONTROL_URL", "").strip()
        host_tok = os.environ.get("ZAUM_HOST_ADMIN_TOKEN", "").strip()
        active_handoff = (
            HostControlPlaneHandoff(host_url, host_tok) if host_url and host_tok else StandaloneHandoff()
        )

    app = FastAPI(title="ZAUM Unified Voice & Web Face", version="1")
    app.state.pipeline = active_pipeline
    app.state.brain = active_brain if active_brain is not None else getattr(active_pipeline, "brain", None)
    app.state.visitor_brains: dict[str, PersonalFaceBrain] = {}
    app.state.client = client
    app.state.handoff = active_handoff
    app.state.pots_policy = pots_policy
    app.state.sms_sender = sms_sender

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "alive", "pipeline": active_pipeline.mode}

    @app.get("/")
    async def index():
        return render_face_html(greeting=active_pipeline.greeting)

    @app.get("/widget.js")
    async def widget_script() -> Response:
        return Response(
            content=WIDGET_JS,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "public, max-age=300", "Access-Control-Allow-Origin": "*"},
        )

    @app.get("/v1/face/site-knowledge")
    async def get_site_knowledge() -> dict[str, Any]:
        brain_ref = app.state.brain
        store = getattr(brain_ref, "site_knowledge", None) if brain_ref is not None else None
        if store is None:
            return {"site_url": None, "ingested_at": None, "pages_ingested": 0, "pages": []}
        return store.summary()

    @app.post("/v1/face/site-ingest")
    async def ingest_public_site(request: Request) -> dict[str, Any]:
        body = await request.json()
        url = str(body.get("url") or "").strip()
        max_pages = max(1, min(int(body.get("max_pages") or 20), 50))
        brain_ref = app.state.brain
        store = getattr(brain_ref, "site_knowledge", None) if brain_ref is not None else PublicSiteKnowledgeStore()
        try:
            return await store.ingest(url, max_pages=max_pages)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @app.post("/v1/face/reset")
    async def face_reset(scope: str = "conversation") -> dict[str, Any]:
        brain_ref = app.state.brain
        if brain_ref is None:
            return {"status": "reset", "turns": 0, "facts": 0}
        if scope.strip().lower() == "memory":
            return brain_ref.reset_memory()
        return brain_ref.reset_conversation()

    @app.post("/v1/face/chat/completions")
    async def face_chat_completions(request: Request) -> Response:
        """OpenAI-compatible SSE/JSON Custom LLM endpoint for WebRTC voice frontends (e.g. ElevenLabs Agents).

        Lives strictly inside the Face Outside so the Outside owns all external voice transport
        while keeping context hydration, memory, tools, and Matrix dialogue on this side.
        """
        expected_secret = os.environ.get("ZAUM_CUSTOM_LLM_SECRET", "").strip()
        if expected_secret:
            auth = request.headers.get("authorization", "").strip()
            if auth != f"Bearer {expected_secret}":
                raise HTTPException(status_code=401, detail="Invalid custom LLM bearer token")

        body = await request.json()
        messages = body.get("messages") or []
        stream = bool(body.get("stream", False))
        model_name = str(body.get("model") or "zaum-outside")
        visitor_id = str(body.get("user") or request.headers.get("x-visitor-id") or "").strip()

        # Extract the latest user utterance from OpenAI messages[]
        user_text = ""
        for msg in reversed(messages):
            if isinstance(msg, dict) and msg.get("role") == "user":
                content = msg.get("content")
                if isinstance(content, str) and content.strip():
                    user_text = content.strip()
                    break
                if isinstance(content, list):
                    parts = [
                        str(p.get("text", "")).strip()
                        for p in content
                        if isinstance(p, dict) and p.get("type") == "text"
                    ]
                    joined = " ".join(p for p in parts if p).strip()
                    if joined:
                        user_text = joined
                        break

        brain_ref, is_visitor = _get_session_brain(visitor_id)
        if not user_text:
            reply_text = ""
        elif is_visitor and brain_ref is not None:
            reply = await brain_ref.respond(user_text)
            reply_text = reply.text
        elif brain_ref is not None:
            if client is not None:
                try:
                    await client.post_dialogue(user_text)
                except Exception:
                    pass
            reply = await brain_ref.respond(user_text)
            reply_text = reply.text
        else:
            turn = await active_pipeline.handle_text(user_text)
            reply_text = turn.reply_text

        comp_id = f"chatcmpl-{uuid.uuid4().hex[:16]}"
        created = int(os.environ.get("ZAUM_TEST_NOW", "0") or 0) or int(__import__("time").time())

        if not stream:
            return JSONResponse({
                "id": comp_id,
                "object": "chat.completion",
                "created": created,
                "model": model_name,
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": reply_text},
                    "finish_reason": "stop",
                }],
            })

        async def _sse_chunks():
            first = {
                "id": comp_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_name,
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply_text}, "finish_reason": None}],
            }
            yield f"data: {json.dumps(first)}\n\n"
            done = {
                "id": comp_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_name,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            yield f"data: {json.dumps(done)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(_sse_chunks(), media_type="text/event-stream")

    async def _synthesize_text(text: str) -> tuple[str, str]:
        synth = getattr(active_pipeline, "synthesize", None)
        if callable(synth):
            return await synth(text)
        return base64.b64encode(f"MOCK_WAV:{text}".encode("utf-8")).decode("ascii"), "audio/wav"

    def _get_session_brain(visitor_id: str | None) -> tuple[PersonalFaceBrain | None, bool]:
        base = app.state.brain
        if base is None:
            return None, False
        slug = PersonalFaceBrain.sanitize_visitor_id(visitor_id or "")
        if not slug:
            return base, False
        cache: dict[str, PersonalFaceBrain] = app.state.visitor_brains
        existing = cache.get(slug)
        if existing is not None:
            return existing, True
        if len(cache) >= 128:
            cache.pop(next(iter(cache)))
        isolated = base.for_visitor(slug)
        cache[slug] = isolated
        return isolated, True

    @app.websocket("/ws/voice")
    async def ws_voice(websocket: WebSocket) -> None:
        await websocket.accept()
        contextual = websocket.query_params.get("mode", "").strip().lower() == "contextual"
        visitor_id = websocket.query_params.get("visitor_id", "").strip()
        brain_ref, is_visitor = _get_session_brain(visitor_id)
        if contextual:
            await websocket.send_json({
                "type": "ready",
                "mode": active_pipeline.mode,
                "history": brain_ref.recent_history(12) if brain_ref is not None else [],
                "situational_awareness": brain_ref.situational_awareness() if brain_ref is not None else {},
            })
        else:
            session = await active_pipeline.start_session()
            # Legacy mode: outside speaks first immediately on connect.
            await websocket.send_json({"type": "greeting", "text": session["greeting"], **session})
        try:
            while True:
                msg = await websocket.receive_json()
                kind = msg.get("type")
                if kind == "interrupt":
                    await websocket.send_json({"type": "clear"})
                elif kind == "open":
                    immediate = str(msg.get("immediate_text") or "").strip() or None
                    raw_arrival = msg.get("arrival_context")
                    arrival_ctx: dict[str, Any] = dict(raw_arrival) if isinstance(raw_arrival, dict) else {}
                    accept_lang = websocket.headers.get("accept-language", "").split(",")[0].strip()
                    if accept_lang and "language" not in arrival_ctx:
                        arrival_ctx["language"] = accept_lang
                    if brain_ref is not None:
                        opening = await brain_ref.plan_opening(
                            immediate_user_text=immediate,
                            is_visitor=is_visitor,
                            arrival_context=arrival_ctx or None,
                        )
                    elif immediate:
                        turn = await active_pipeline.handle_text(immediate, txn_id=msg.get("txn_id"))
                        await websocket.send_json({
                            "type": "opening",
                            "silent": False,
                            "user_text": turn.user_text,
                            "text": turn.reply_text,
                            "audio_b64": turn.audio_b64,
                            "audio_mime": turn.audio_mime,
                        })
                        continue
                    else:
                        opening = None
                    if opening is None:
                        await websocket.send_json({"type": "opening", "silent": True})
                    else:
                        audio_b64, audio_mime = await _synthesize_text(opening.text)
                        await websocket.send_json({
                            "type": "opening",
                            "silent": False,
                            "user_text": immediate or "",
                            "text": opening.text,
                            "audio_b64": audio_b64,
                            "audio_mime": audio_mime,
                        })
                elif kind == "reset":
                    scope = str(msg.get("scope") or "conversation").strip().lower()
                    if brain_ref is not None:
                        if scope == "memory":
                            brain_ref.reset_memory()
                        elif scope == "conversation":
                            brain_ref.reset_conversation()
                    await websocket.send_json({"type": "reset_ack", "scope": scope})
                elif kind == "text":
                    user_text = str(msg.get("text", ""))
                    if is_visitor and brain_ref is not None:
                        reply = await brain_ref.respond(user_text)
                        audio_b64, audio_mime = await _synthesize_text(reply.text)
                        await websocket.send_json({
                            "type": "reply",
                            "user_text": user_text,
                            "text": reply.text,
                            "audio_b64": audio_b64,
                            "audio_mime": audio_mime,
                        })
                    else:
                        turn = await active_pipeline.handle_text(user_text, txn_id=msg.get("txn_id"))
                        await websocket.send_json({
                            "type": "reply",
                            "user_text": turn.user_text,
                            "text": turn.reply_text,
                            "audio_b64": turn.audio_b64,
                            "audio_mime": turn.audio_mime,
                        })
                elif kind == "audio":
                    raw = base64.b64decode(msg.get("audio_b64", ""))
                    turn = await active_pipeline.handle_audio(raw, mime_type=msg.get("mime_type", "audio/wav"), txn_id=msg.get("txn_id"))
                    await websocket.send_json({
                        "type": "reply",
                        "user_text": turn.user_text,
                        "text": turn.reply_text,
                        "audio_b64": turn.audio_b64,
                        "audio_mime": turn.audio_mime,
                    })
                elif kind == "utterance_check":
                    text = str(msg.get("text", ""))
                    silence_ms = int(msg.get("silence_ms") or 0)
                    decision = evaluate_turn_end(text, silence_ms=silence_ms)
                    await websocket.send_json({
                        "type": "utterance_decision",
                        "action": decision.action,
                        "reason": decision.reason,
                        "suggested_wait_ms": decision.suggested_wait_ms,
                    })
                elif kind == "partial_transcript":
                    text = str(msg.get("text", ""))
                    silence_ms = int(msg.get("silence_ms") or 0)
                    decision = evaluate_turn_end(text, silence_ms=silence_ms)
                    if decision.action == "wait":
                        await websocket.send_json({
                            "type": "turn_wait",
                            "reason": decision.reason,
                            "suggested_wait_ms": decision.suggested_wait_ms,
                        })
                    elif decision.action == "ignore":
                        await websocket.send_json({
                            "type": "turn_ignore",
                            "reason": decision.reason,
                        })
                    else:
                        clean_text = text.strip()
                        if is_visitor and brain_ref is not None:
                            reply = await brain_ref.respond(clean_text)
                            audio_b64, audio_mime = await _synthesize_text(reply.text)
                            await websocket.send_json({
                                "type": "reply",
                                "user_text": clean_text,
                                "text": reply.text,
                                "audio_b64": audio_b64,
                                "audio_mime": audio_mime,
                            })
                        else:
                            turn = await active_pipeline.handle_text(clean_text, txn_id=msg.get("txn_id"))
                            await websocket.send_json({
                                "type": "reply",
                                "user_text": turn.user_text,
                                "text": turn.reply_text,
                                "audio_b64": turn.audio_b64,
                                "audio_mime": turn.audio_mime,
                            })
        except WebSocketDisconnect:
            pass

    def _active_twilio_auth_token() -> str:
        if twilio_auth_token is not None:
            return twilio_auth_token.strip()
        return os.environ.get("ZAUM_TWILIO_AUTH_TOKEN", "").strip()

    async def _read_and_verify_twilio(request: Request) -> bytes:
        raw_body = await request.body()
        token = _active_twilio_auth_token()
        if not token:
            return raw_body
        sig = request.headers.get("X-Twilio-Signature", "")
        ctype = request.headers.get("content-type", "").lower()
        if "application/json" in ctype:
            params: dict[str, str] = {}
        else:
            parsed = parse_qs(raw_body.decode("utf-8", errors="ignore"), keep_blank_values=True)
            params = {k: (v[0] if v else "") for k, v in parsed.items()}
        if not verify_twilio_signature(str(request.url), params, sig, token):
            raise HTTPException(status_code=403, detail="Invalid or missing Twilio signature")
        return raw_body

    @app.post("/twilio/voice")
    async def twilio_voice(request: Request) -> Response:
        await _read_and_verify_twilio(request)
        host = request.headers.get("host", "localhost")
        scheme = "wss" if request.url.scheme == "https" else "ws"
        stream_url = os.environ.get("ZAUM_TWILIO_STREAM_URL") or f"{scheme}://{host}/twilio/media-stream"
        xml = build_voice_twiml(stream_url, greeting=None)
        return Response(content=xml, media_type="application/xml")

    @app.websocket("/twilio/media-stream")
    async def twilio_media_stream(websocket: WebSocket) -> None:
        await handle_media_stream(websocket, pipeline=active_pipeline)

    @app.post("/twilio/sms")
    async def twilio_sms(request: Request) -> Response:
        raw_bytes = await _read_and_verify_twilio(request)
        raw_body = raw_bytes.decode("utf-8", errors="ignore")
        parsed = parse_qs(raw_body, keep_blank_values=True)
        sender = (parsed.get("From") or [""])[0]
        body = (parsed.get("Body") or [""])[0]
        sid = (parsed.get("SmsMessageSid") or [uuid.uuid4().hex])[0]
        if client is not None and body.strip():
            await client.post_dialogue(f"[SMS from {sender}] {body}", transaction_id=f"sms-{sid}")
        return Response(content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>', media_type="application/xml")

    @app.post("/v1/face/handoff")
    async def face_handoff(body: HandoffRequest) -> JSONResponse:
        try:
            res = await active_handoff.request_new_person_stack(
                caller_name=body.caller_name,
                caller_phone=body.caller_phone,
                invited_by=body.invited_by,
            )
            return JSONResponse(res, status_code=201)
        except HandoffNotConfiguredError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from None

    def _require_pots() -> PotsAuthPolicy:
        if pots_policy is None:
            raise HTTPException(status_code=501, detail="POTS telephony auth is not configured")
        return pots_policy

    def _parse_bool(val: Any) -> bool:
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() in ("1", "true", "yes", "on")

    async def _handle_pots_pin(request: Request, *, verify_path: str) -> Response:
        raw_bytes = await _read_and_verify_twilio(request)
        policy = _require_pots()
        raw_body = raw_bytes.decode("utf-8", errors="ignore")
        if request.headers.get("content-type", "").startswith("application/json"):
            data = json.loads(raw_body or "{}")
            digits = str(data.get("Digits", "")).strip()
        else:
            parsed = parse_qs(raw_body, keep_blank_values=True)
            digits = (parsed.get("Digits") or [""])[0].strip()
        if digits == "*":
            host = request.headers.get("host", "localhost")
            scheme = "https" if request.url.scheme == "https" else "http"
            return Response(content=build_pots_pin_twiml(f"{scheme}://{host}{verify_path}"), media_type="application/xml")
        try:
            res = policy.verify_pin(digits)
        except PotsAuthError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from None
        if not res["authenticated"]:
            raise HTTPException(status_code=403, detail=f"Invalid PIN ({res['remaining_attempts']} remaining)")
        return JSONResponse(res)

    async def _handle_pots_action_confirm(request: Request) -> JSONResponse:
        raw_bytes = await _read_and_verify_twilio(request)
        policy = _require_pots()
        raw_body = raw_bytes.decode("utf-8", errors="ignore")
        if request.headers.get("content-type", "").startswith("application/json"):
            body: dict[str, Any] = json.loads(raw_body or "{}")
        else:
            parsed = parse_qs(raw_body, keep_blank_values=True)
            body = {k: (v[0] if v else "") for k, v in parsed.items()}
        dtmf_confirm = str(body.get("dtmf_confirm", body.get("Digits", "")))
        try:
            res = policy.verify_action_step_up(
                tier=int(body.get("tier", 0)),
                dtmf_confirm=dtmf_confirm,
                high_risk=_parse_bool(body.get("high_risk", False)),
                callback_verified=_parse_bool(body.get("callback_verified", False)),
                slot=body.get("slot") or None,
                code=body.get("code") or None,
            )
            return JSONResponse(res)
        except PotsAuthError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from None

    @app.post("/twilio/pots/incoming")
    async def pots_incoming(request: Request) -> Response:
        await _read_and_verify_twilio(request)
        host = request.headers.get("host", "localhost")
        scheme = "https" if request.url.scheme == "https" else "http"
        xml = build_pots_incoming_twiml(f"{scheme}://{host}/twilio/pots/auth")
        return Response(content=xml, media_type="application/xml")

    @app.post("/twilio/pots/auth")
    async def pots_auth(request: Request) -> Response:
        return await _handle_pots_pin(request, verify_path="/twilio/pots/auth")

    @app.post("/twilio/pots/pin")
    async def pots_pin(request: Request) -> Response:
        return await _handle_pots_pin(request, verify_path="/twilio/pots/pin")

    @app.post("/twilio/pots/approve")
    async def pots_approve(request: Request) -> JSONResponse:
        return await _handle_pots_action_confirm(request)

    @app.post("/twilio/pots/action-confirm")
    async def pots_action_confirm(request: Request) -> JSONResponse:
        return await _handle_pots_action_confirm(request)

    return app
