"""FastAPI application for ZAUM's Corporate Slack Agent Outside."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, Mapping
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from outsides.common import ZaumOutsideClient
from .prime_messages import PrimeMessageApprovalError, PrimeMessageBroker
from .security import (
    ReleaseGate,
    TrustedLinkPolicy,
    validate_bot_token,
    verify_slack_signature,
)


def create_slack_app(
    *,
    signing_secret: str = "",
    bot_token: str | None = None,
    client: ZaumOutsideClient | None = None,
    link_policy: TrustedLinkPolicy | None = None,
    release_gate: ReleaseGate | None = None,
    prime_broker: PrimeMessageBroker | None = None,
    on_dm_post: Callable[[dict[str, Any]], Any] | None = None,
    agent_name: str = "zaum-slack",
) -> FastAPI:
    """Create a severable FastAPI Slack Agent Outside for any corporate workspace."""
    if bot_token:
        validate_bot_token(bot_token)

    app = FastAPI(title="ZAUM Corporate Slack Outside", version="1")
    app.state.signing_secret = signing_secret
    app.state.bot_token = bot_token
    app.state.client = client
    app.state.link_policy = link_policy or TrustedLinkPolicy()
    app.state.release_gate = release_gate
    app.state.prime_broker = prime_broker
    app.state.agent_name = agent_name
    app.state.events_received: list[dict[str, Any]] = []
    app.state.stopped_sessions: set[str] = set()
    app.state.reactions: list[dict[str, Any]] = []
    app.state._background_tasks: set[asyncio.Task[Any]] = set()

    def _verify_request(request: Request, raw_body: bytes) -> None:
        secret = app.state.signing_secret
        if not secret:
            return
        ok = verify_slack_signature(
            signing_secret=secret,
            timestamp=request.headers.get("X-Slack-Request-Timestamp", ""),
            raw_body=raw_body,
            signature=request.headers.get("X-Slack-Signature", ""),
        )
        if not ok:
            raise HTTPException(status_code=403, detail="Invalid or expired Slack signature")

    def _schedule_inside_handoff(text: str, *, transaction_id: str) -> None:
        """Non-blocking outside->inside handoff so Slack acks immediately (<3s)."""
        if client is None or not text.strip():
            return

        async def _send() -> None:
            try:
                await client.post_dialogue(text, transaction_id=transaction_id)
            except Exception:
                pass

        task = asyncio.create_task(_send())
        app.state._background_tasks.add(task)
        task.add_done_callback(app.state._background_tasks.discard)

    def _emit_post(channel: str, text: str, *, thread_ts: str | None = None, tool_urls: tuple[str, ...] = ()) -> dict[str, Any]:
        sanitized, hidden = app.state.link_policy.sanitize_text_links(text, tool_result_urls=tool_urls)
        if release_gate is not None:
            dest = release_gate.resolve_destination(
                agent_name=agent_name,
                target_channel=channel,
                text=sanitized,
                thread_ts=thread_ts,
            )
        else:
            dest = {"channel": channel, "thread_ts": thread_ts, "text": sanitized, "rerouted": None}
        dest["hidden_links"] = hidden
        if on_dm_post is not None:
            on_dm_post(dest)
        return dest

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {
            "status": "alive",
            "outside": "slack",
            "agent": agent_name,
            "trusted_link_rules": len(app.state.link_policy.rules),
        }

    @app.post("/slack/events")
    async def slack_events(request: Request) -> JSONResponse:
        raw_body = await request.body()
        _verify_request(request, raw_body)
        payload = json.loads(raw_body.decode("utf-8") or "{}")

        if payload.get("type") == "url_verification":
            return JSONResponse({"challenge": payload.get("challenge", "")})

        event = payload.get("event") or {}
        if not isinstance(event, dict):
            return JSONResponse({"ok": True})

        # Ignore bot echoes so the agent never loops on its own posts.
        if event.get("bot_id") or event.get("subtype") == "bot_message":
            return JSONResponse({"ok": True, "ignored": "bot_message"})

        ev_type = str(event.get("type") or "")
        event_id = str(payload.get("event_id") or event.get("client_msg_id") or event.get("ts") or "ev")
        app.state.events_received.append({"event_id": event_id, "type": ev_type})

        if ev_type == "agent_session_stopped":
            thread_key = f"{event.get('channel', '')}:{event.get('thread_ts', '')}"
            app.state.stopped_sessions.add(thread_key)
            return JSONResponse({"ok": True, "stopped": thread_key})

        if ev_type in ("reaction_added", "reaction_removed"):
            app.state.reactions.append({
                "type": ev_type,
                "user": event.get("user"),
                "reaction": event.get("reaction"),
                "item": event.get("item"),
            })
            return JSONResponse({"ok": True, "recorded": ev_type})

        if ev_type == "message" and str(event.get("channel_type") or "") == "im":
            user = str(event.get("user") or "unknown")
            text = str(event.get("text") or "").strip()
            _schedule_inside_handoff(f"[Slack DM from {user}] {text}", transaction_id=f"slack-{event_id}")
            return JSONResponse({"ok": True, "queued": True, "route": "dm"})

        if ev_type == "app_mention":
            user = str(event.get("user") or "unknown")
            src_channel = str(event.get("channel") or "")
            text = str(event.get("text") or "").strip()
            _schedule_inside_handoff(
                f"[Slack mention from {user} in {src_channel}] {text}",
                transaction_id=f"slack-{event_id}",
            )
            # Privacy boundary: channel mentions answer in the person's private DM, never in shared rooms.
            dm_channel = f"D_{user}"
            post = _emit_post(
                dm_channel,
                f"Got your mention from <#{src_channel}> — following up privately here.",
            )
            return JSONResponse({"ok": True, "queued": True, "route": "dm_redirect", "delivery": post})

        return JSONResponse({"ok": True, "ignored": ev_type})

    @app.post("/slack/interactivity")
    async def slack_interactivity(request: Request) -> JSONResponse:
        raw_body = await request.body()
        _verify_request(request, raw_body)
        ctype = request.headers.get("content-type", "").lower()
        if "application/json" in ctype:
            payload = json.loads(raw_body.decode("utf-8") or "{}")
        else:
            parsed = parse_qs(raw_body.decode("utf-8", errors="ignore"), keep_blank_values=True)
            raw_payload = (parsed.get("payload") or ["{}"])[0]
            payload = json.loads(raw_payload)

        user_id = str((payload.get("user") or {}).get("id") or "")
        actions = payload.get("actions") or []
        if not actions or not isinstance(actions[0], dict):
            return JSONResponse({"ok": True, "ignored": "no_actions"})

        action_id = str(actions[0].get("action_id") or "")
        draft_id = str(actions[0].get("value") or "")
        channel_id = str((payload.get("channel") or {}).get("id") or "")

        if not channel_id.startswith("D"):
            raise HTTPException(status_code=403, detail="Draft approvals are only accepted in direct messages")

        if prime_broker is None:
            raise HTTPException(status_code=501, detail="Prime message approval broker is not configured")

        try:
            decided = prime_broker.decide(
                draft_id=draft_id,
                actor_slack_user_id=user_id,
                action=action_id,
            )
        except PrimeMessageApprovalError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None

        return JSONResponse({
            "ok": True,
            "draft_id": decided.draft_id,
            "status": decided.status,
            "matrix_event_id": decided.matrix_event_id,
        })

    return app
