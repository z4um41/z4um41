"""FastAPI application for ZAUM's Unified Voice & Web Face outside."""
from __future__ import annotations

import base64
import json
import os
import uuid
from typing import Any
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from outsides.common import ZaumOutsideClient
from .handoff import (
    HandoffNotConfiguredError,
    HostControlPlaneHandoff,
    OnboardingHandoffHook,
    StandaloneHandoff,
)
from .pipeline import BaseVoicePipeline, DEFAULT_GREETING, create_pipeline
from .pots import ChallengeCard, PotsAuthError, PotsAuthPolicy, build_pots_incoming_twiml, build_pots_pin_twiml
from .twilio import build_voice_twiml, handle_media_stream
from .web import render_face_html


class HandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    caller_name: str = Field(min_length=1, max_length=120)
    caller_phone: str | None = Field(default=None, max_length=40)
    invited_by: str = Field(min_length=1, max_length=120)


def create_face_app(
    *,
    pipeline: BaseVoicePipeline | None = None,
    client: ZaumOutsideClient | None = None,
    handoff: OnboardingHandoffHook | None = None,
    pots_policy: PotsAuthPolicy | None = None,
    greeting: str = DEFAULT_GREETING,
    sms_sender: Any = None,
) -> FastAPI:
    mode = os.environ.get("ZAUM_VOICE_PIPELINE", "mock")
    active_pipeline = pipeline or create_pipeline(mode, client=client, greeting=greeting)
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

    @app.websocket("/ws/voice")
    async def ws_voice(websocket: WebSocket) -> None:
        await websocket.accept()
        session = await active_pipeline.start_session()
        # Outside speaks first immediately on connect.
        await websocket.send_json({"type": "greeting", "text": session["greeting"], **session})
        try:
            while True:
                msg = await websocket.receive_json()
                kind = msg.get("type")
                if kind == "interrupt":
                    await websocket.send_json({"type": "clear"})
                elif kind == "text":
                    turn = await active_pipeline.handle_text(str(msg.get("text", "")), txn_id=msg.get("txn_id"))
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
        except WebSocketDisconnect:
            pass

    @app.post("/twilio/voice")
    async def twilio_voice(request: Request) -> Response:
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
        raw_body = (await request.body()).decode("utf-8", errors="ignore")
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

    @app.post("/twilio/pots/incoming")
    async def pots_incoming(request: Request) -> Response:
        host = request.headers.get("host", "localhost")
        scheme = "https" if request.url.scheme == "https" else "http"
        xml = build_pots_incoming_twiml(f"{scheme}://{host}/twilio/pots/auth")
        return Response(content=xml, media_type="application/xml")

    @app.post("/twilio/pots/auth")
    async def pots_auth(request: Request) -> Response:
        policy = _require_pots()
        raw_body = (await request.body()).decode("utf-8", errors="ignore")
        if request.headers.get("content-type", "").startswith("application/json"):
            data = json.loads(raw_body or "{}")
            digits = str(data.get("Digits", "")).strip()
        else:
            parsed = parse_qs(raw_body, keep_blank_values=True)
            digits = (parsed.get("Digits") or [""])[0].strip()
        if digits == "*":
            host = request.headers.get("host", "localhost")
            scheme = "https" if request.url.scheme == "https" else "http"
            return Response(content=build_pots_pin_twiml(f"{scheme}://{host}/twilio/pots/auth"), media_type="application/xml")
        try:
            res = policy.verify_pin(digits)
        except PotsAuthError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from None
        if not res["authenticated"]:
            raise HTTPException(status_code=403, detail=f"Invalid PIN ({res['remaining_attempts']} remaining)")
        return JSONResponse(res)

    @app.post("/twilio/pots/approve")
    async def pots_approve(body: dict[str, Any]) -> JSONResponse:
        policy = _require_pots()
        try:
            res = policy.verify_action_step_up(
                tier=int(body.get("tier", 0)),
                dtmf_confirm=str(body.get("dtmf_confirm", "")),
                high_risk=bool(body.get("high_risk", False)),
                callback_verified=bool(body.get("callback_verified", False)),
                slot=body.get("slot"),
                code=body.get("code"),
            )
            return JSONResponse(res)
        except PotsAuthError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from None

    return app
