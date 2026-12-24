"""Google connector outside: custody-backed OAuth, inbound watchers, and exact-action-gated outbound actions."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from outsides.common import ZaumOutsideClient
from outsides.imap.message import mail_event
from outsides.imap.store import Store
from .google import Google
from .oauth import CustodyAccess


def calendar_event(item: dict[str, Any], *, account: str, calendar_id: str, text_chars: int = 4000) -> dict[str, Any]:
    return {
        "kind": "calendar",
        "account": account,
        "calendar": calendar_id,
        "id": item["id"],
        "status": item.get("status"),
        "summary": item.get("summary"),
        "start": item.get("start"),
        "end": item.get("end"),
        "recurrence": item.get("recurrence"),
        "updated": item.get("updated"),
        "location": item.get("location"),
        "description": (item.get("description") or "")[:text_chars] or None,
        "organizer": (item.get("organizer") or {}).get("email"),
        "attendees": [{"address": a.get("email"), "response": a.get("responseStatus")} for a in item.get("attendees", [])],
        "link": item.get("htmlLink"),
    }


class GoogleOutside:
    def __init__(
        self,
        client: ZaumOutsideClient,
        store: Store,
        access: CustodyAccess,
        *,
        account: str,
        text_chars: int = 4000,
    ):
        self.client = client
        self.store = store
        self.access = access
        self.account = account
        self.text_chars = text_chars

    async def _google(self) -> Google:
        token = await self.access.get_access_token()
        return Google(lambda: token, timeout_s=self.access.timeout_s, http_request=self.access.http_request)

    async def poll_mail(self) -> int:
        google = await self._google()
        start = self.store.get("gmail.history")
        if start is None:
            self.store.set("gmail.history", str(google.profile()["historyId"]))
            return 0
        ids, latest = google.added(start)
        posted = 0
        for mid in ids:
            seen_key = f"gmail.seen.{mid}"
            if self.store.get(seen_key) is not None:
                continue
            raw = google.raw(mid)
            if raw is None:
                self.store.set(seen_key, "missing")
                continue
            ev = mail_event(raw, account=self.account, id=mid, text_chars=self.text_chars)
            await self.client.post_dialogue(json.dumps({"events": [ev]}, ensure_ascii=False), transaction_id=f"gmail.{mid}")
            self.store.set(seen_key, "1")
            posted += 1
        self.store.set("gmail.history", latest)
        return posted

    async def poll_calendar(self, calendar_id: str = "primary") -> int:
        google = await self._google()
        key = f"calendar.{calendar_id}"
        sync = self.store.get(key)
        if sync is None:
            self.store.set(key, google.calendar(calendar_id)[1])
            return 0
        items, following = google.calendar(calendar_id, sync)
        tag = hashlib.sha256(calendar_id.encode("utf-8")).hexdigest()[:12]
        for item in items:
            ver = hashlib.sha256(json.dumps(item, sort_keys=True).encode("utf-8")).hexdigest()[:24]
            ev = calendar_event(item, account=self.account, calendar_id=calendar_id, text_chars=self.text_chars)
            await self.client.post_dialogue(
                json.dumps({"events": [ev]}, ensure_ascii=False),
                transaction_id=f"calendar.{tag}.{ver}",
            )
        self.store.set(key, following)
        return len(items)

    async def execute_outbound_action(
        self,
        *,
        request_event_id: str,
        action: str,
        arguments: dict[str, Any],
        operation: str | None = None,
    ) -> dict[str, Any]:
        """Request exact-action gate before executing any world-changing Gmail/Calendar call."""
        if action not in ("gmail.send", "calendar.create_event"):
            raise ValueError(f"Unsupported Google outbound action: {action!r}")
        await self.access.get_access_token()  # ensure current credential version is known
        cred_ref = {"name": self.access.credential_name, "version": self.access.credential_version}
        gate = await self.client.request_action(
            request_event_id=request_event_id,
            action=action,
            arguments=arguments,
            credential=cred_ref if cred_ref["version"] is not None else None,
            operation=operation,
        )
        if gate["decision"] != "allow":
            return {"status": gate["decision"], "request_id": gate["request_id"], "action": action}

        google = await self._google()
        if action == "gmail.send":
            outcome = google.send_message(to=arguments["to"], subject=arguments["subject"], body_text=arguments["body"])
        else:
            outcome = google.create_calendar_event(arguments.get("calendar_id", "primary"), arguments["event"])
        receipt = await self.client.report_action(
            request_id=gate["request_id"],
            action=action,
            occurred_at=datetime.now(timezone.utc).isoformat(),
            credential=cred_ref if cred_ref["version"] is not None else None,
            outcome=outcome,
        )
        return {"status": "executed", "request_id": gate["request_id"], "outcome": outcome, "receipt": receipt}
