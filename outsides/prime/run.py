"""Prime outside: monitors installation beings/spend and executes gated Prime directives via HTTP."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from outsides.common import ZaumAPIError, ZaumOutsideClient, activity

log = logging.getLogger("zaum.outside.prime")


class PrimeOutside:
    """Inward-facing Prime outside strictly severed from api.* and inside.* modules."""

    def __init__(
        self,
        client: ZaumOutsideClient,
        *,
        owner_http: httpx.AsyncClient | None = None,
        owner_headers: dict[str, str] | None = None,
        wait_s: float = 20.0,
    ):
        self.client = client
        self.owner_http = owner_http
        self.owner_headers = dict(owner_headers or {})
        self.wait_s = wait_s
        self.after: str | None = None
        self.inside_id: str | None = None

    async def initialize(self) -> dict[str, Any]:
        identity = await self.client.get_identity()
        cfg = await self.client.request("GET", "/v1/dialogue")
        self.inside_id = cfg["inside_id"]
        return identity

    async def status_report(self) -> dict[str, Any]:
        beings = await self.client.request("GET", "/v1/beings")
        funding = await self.client.request("GET", "/v1/funding")
        return {"beings": beings, "funding": funding}

    async def execute_directive(self, directive: dict[str, Any], *, request_event_id: str) -> dict[str, Any]:
        op = directive.get("kind")
        if op == "status_report":
            report = await self.status_report()
            return {"status": "ok", "report": report}

        if op in ("sleep_being", "wake_being", "birth_being"):
            action_name = f"prime.{op}"
            gate = await self.client.request_action(
                request_event_id=request_event_id,
                action=action_name,
                arguments={k: v for k, v in directive.items() if k != "kind"},
            )
            if gate["decision"] != "allow":
                return {"status": gate["decision"], "request_id": gate["request_id"], "action": action_name}

            if self.owner_http is None:
                return {"status": "blocked_no_owner_channel", "request_id": gate["request_id"]}

            if op in ("sleep_being", "wake_being"):
                target = directive["being"]
                state = "asleep" if op == "sleep_being" else "awake"
                res = await self.owner_http.put(
                    f"{self.client.base_url}/v1/beings/{target}/outside-state",
                    headers=self.owner_headers,
                    json={"operation": f"prime-{op}-{gate['request_id']}", "state": state, "reason": directive.get("reason", "prime directive")},
                )
            else:
                res = await self.owner_http.post(
                    f"{self.client.base_url}/v1/beings",
                    headers=self.owner_headers,
                    json=directive["payload"],
                )
            if res.status_code >= 400:
                raise ZaumAPIError(res.status_code, "prime-directive-failed", res.text)
            outcome = res.json()
            await self.client.report_action(
                request_id=gate["request_id"],
                action=action_name,
                occurred_at=datetime.now(timezone.utc).isoformat(),
                outcome=outcome,
            )
            return {"status": "executed", "request_id": gate["request_id"], "result": outcome}

        raise ValueError(f"Unknown Prime directive kind: {op!r}")

    async def step(self) -> list[dict[str, Any]]:
        if self.inside_id is None:
            await self.initialize()
        page = await self.client.poll_dialogue(wait_s=self.wait_s, after=self.after)
        results: list[dict[str, Any]] = []
        for ev in page.get("events", []):
            if ev.get("sender") != self.inside_id:
                continue
            body_text = (ev.get("content") or {}).get("body") or ""
            try:
                directive = json.loads(body_text)
            except ValueError:
                continue
            if not isinstance(directive, dict) or "kind" not in directive:
                continue
            # Observations and read-only answers are never directives.
            if directive["kind"] in (activity.ANSWER, "being_report", "inside_proposal"):
                continue
            res = await self.execute_directive(directive, request_event_id=ev["event_id"])
            await self.client.post_dialogue(
                json.dumps({"directive": directive["kind"], **res}, sort_keys=True),
                transaction_id=f"prime-res-{ev['event_id']}",
            )
            results.append(res)
        if page.get("next_event_id") is not None:
            self.after = page["next_event_id"]
        return results
