"""Twilio Voice TwiML, Media Streams WebSocket protocol, and custody-gated SMS bridge."""
from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from xml.sax.saxutils import escape

from fastapi import WebSocket, WebSocketDisconnect

from outsides.common import ZaumOutsideClient


def compute_twilio_signature(url: str, params: Mapping[str, Any] | None, auth_token: str) -> str:
    """Compute Twilio X-Twilio-Signature (HMAC-SHA1 + base64 over URL + sorted form params)."""
    payload = url
    if params:
        for key in sorted(params.keys()):
            payload += f"{key}{params[key]}"
    digest = hmac.new(auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_twilio_signature(
    url: str,
    params: Mapping[str, Any] | None,
    signature: str | None,
    auth_token: str,
) -> bool:
    """Verify Twilio webhook X-Twilio-Signature using constant-time comparison."""
    if not signature or not auth_token:
        return False
    expected = compute_twilio_signature(url, params, auth_token)
    return hmac.compare_digest(expected, signature.strip())


def build_voice_twiml(stream_url: str, *, greeting: str | None = None) -> str:
    say_block = f"<Say>{escape(greeting)}</Say>" if greeting else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response>{say_block}<Connect><Stream url=\"{escape(stream_url)}\"/></Connect></Response>"
    )


async def handle_media_stream(websocket: WebSocket, *, pipeline: Any) -> None:
    """Handle Twilio Media Streams WebSocket lifecycle: connected, start, media, mark, stop."""
    await websocket.accept()
    stream_sid: str | None = None
    is_elevenlabs = getattr(pipeline, "mode", None) == "elevenlabs"
    session_info = (
        await pipeline.start_session(output_format="ulaw_8000")
        if is_elevenlabs
        else await pipeline.start_session()
    )
    try:
        while True:
            msg = await websocket.receive_json()
            ev = msg.get("event")
            if ev == "connected":
                await websocket.send_json({"event": "session", **session_info})
            elif ev == "start":
                stream_sid = (msg.get("start") or {}).get("streamSid")
                greeting_msg: dict[str, Any] = {
                    "event": "greeting",
                    "streamSid": stream_sid,
                    "text": session_info["greeting"],
                }
                if session_info.get("audio_b64"):
                    greeting_msg["audio_b64"] = session_info["audio_b64"]
                    greeting_msg["audio_mime"] = session_info.get("audio_mime")
                await websocket.send_json(greeting_msg)
            elif ev == "media":
                payload = (msg.get("media") or {}).get("payload", "")
                raw = base64.b64decode(payload) if payload else b""
                turn = (
                    await pipeline.handle_audio(raw, mime_type="audio/mulaw", output_format="ulaw_8000")
                    if is_elevenlabs
                    else await pipeline.handle_audio(raw, mime_type="audio/mulaw")
                )
                if turn.audio_b64:
                    media_msg: dict[str, Any] = {
                        "event": "media",
                        "streamSid": stream_sid,
                        "media": {"payload": turn.audio_b64},
                        "reply_text": turn.reply_text,
                    }
                    if turn.audio_mime:
                        media_msg["audio_mime"] = turn.audio_mime
                    await websocket.send_json(media_msg)
            elif ev == "barge_in":
                await websocket.send_json({"event": "clear", "streamSid": stream_sid})
            elif ev == "stop":
                break
    except WebSocketDisconnect:
        pass


async def send_sms(
    client: ZaumOutsideClient,
    *,
    request_event_id: str,
    to: str,
    body: str,
    credential_name: str = "twilio",
    operation: str | None = None,
    transport_send: Callable[[dict[str, Any], str, str], Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Custody-backed and exact-action-gated outbound SMS sender."""
    rel = await client.release_credential(credential_name)
    cred_ref = {"name": credential_name, "version": rel["version"]}
    gate = await client.request_action(
        request_event_id=request_event_id,
        action="twilio.send_sms",
        arguments={"to": to, "body": body},
        credential=cred_ref,
        operation=operation,
    )
    if gate["decision"] != "allow":
        return {"status": gate["decision"], "request_id": gate["request_id"], "action": "twilio.send_sms"}

    if transport_send is None:
        raise RuntimeError("No SMS transport sender configured")
    outcome = await transport_send(rel["value"], to, body)
    receipt = await client.report_action(
        request_id=gate["request_id"],
        action="twilio.send_sms",
        occurred_at=datetime.now(timezone.utc).isoformat(),
        credential=cred_ref,
        outcome=outcome,
    )
    return {"status": "executed", "request_id": gate["request_id"], "outcome": outcome, "receipt": receipt}
