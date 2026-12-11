"""Minimal reference ZAUM outside implementing the pair dialogue loop over HTTP."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from outsides.common import ZaumAPIError, ZaumOutsideClient

log = logging.getLogger("zaum.outside.null")


class NullOutside:
    """Reference outside: verifies identity, reads inside messages, and echoes deterministic acks."""

    def __init__(self, client: ZaumOutsideClient, *, wait_s: float = 20.0):
        self.client = client
        self.wait_s = wait_s
        self.after: str | None = None
        self.inside_id: str | None = None
        self.sleeping = False

    async def initialize(self) -> dict[str, Any]:
        identity = await self.client.get_identity()
        cfg = await self.client.request("GET", "/v1/dialogue")
        self.inside_id = cfg["inside_id"]
        return identity

    async def step(self) -> list[dict[str, Any]]:
        """Run one poll/reply cycle; returns sent dialogue receipts."""
        if self.inside_id is None:
            await self.initialize()
        try:
            page = await self.client.poll_dialogue(wait_s=self.wait_s, after=self.after)
        except ZaumAPIError as exc:
            if exc.status in (403, 409) and ("asleep" in exc.code or "asleep" in exc.detail.lower()):
                self.sleeping = True
                log.info("null outside is asleep; waiting cleanly")
                return []
            raise

        self.sleeping = False
        receipts: list[dict[str, Any]] = []
        for ev in page.get("events", []):
            ev_id = ev["event_id"]
            if ev.get("sender") != self.inside_id:
                continue
            body_text = (ev.get("content") or {}).get("body") or ""
            reply = f"null-ack: {body_text}"
            try:
                rec = await self.client.post_dialogue(reply, transaction_id=f"null-reply-{ev_id}")
                receipts.append(rec)
            except ZaumAPIError as exc:
                if exc.status in (403, 409) and ("asleep" in exc.code or "asleep" in exc.detail.lower()):
                    self.sleeping = True
                    return receipts
                raise
        if page.get("next_event_id") is not None:
            self.after = page["next_event_id"]
        return receipts

    async def run_forever(self, *, sleep_poll_s: float = 5.0) -> None:
        await self.initialize()
        while True:
            await self.step()
            if self.sleeping:
                await asyncio.sleep(sleep_poll_s)
