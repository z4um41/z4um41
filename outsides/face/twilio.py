"""Twilio Voice TwiML, Media Streams WebSocket protocol, and custody-gated SMS bridge."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from xml.sax.saxutils import escape

from fastapi import WebSocket, WebSocketDisconnect

from outsides.common import ZaumOutsideClient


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
    session_info = await pipeline.start_session()
    try:
        while True:
            msg = await websocket.receive_json()
            ev = msg.get("event")
            if ev == "connected":
                await websocket.send_json({"event": "session", **session_info})
            elif ev == "start":
                stream_sid = (msg.get("start") or {}).get("streamSid")
                await websocket.send_json({
                    "event": "greeting",
                    "streamSid": stream_sid,
                    "text": session_info["greeting"],
                })
            elif ev == "media":
                payload = (msg.get("media") or {}).get("payload", "")
                raw = base64.b64decode(payload) if payload else b""
                turn = await pipeline.handle_audio(raw, mime_type="audio/mulaw")
                if turn.audio_b64:
                    await websocket.send_json({
                        "event": "media",
                        "streamSid": stream_sid,
                        "media": {"payload": turn.audio_b64},
                        "reply_text": turn.reply_text,
                    })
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
