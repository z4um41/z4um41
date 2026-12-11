"""Gmail, Calendar, and Pub/Sub client."""
from __future__ import annotations

import base64
import email.message
import json
from typing import Any, Callable
from urllib.parse import quote

from .http import Expired, Missing, request

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CALENDAR = "https://www.googleapis.com/calendar/v3/calendars/"
PUBSUB = "https://pubsub.googleapis.com/v1/"
GMAIL_PUSH = "serviceAccount:gmail-api-push@system.gserviceaccount.com"


class Google:
    def __init__(self, token_fn: Callable[[], str], timeout_s: float = 30.0, http_request: Callable[..., dict[str, Any]] = request):
        self.token_fn = token_fn
        self.timeout_s = timeout_s
        self.http_request = http_request

    def call(self, method: str, url: str, *, timeout: float | None = None, **kw: Any) -> dict[str, Any]:
        return self.http_request(method, url, token=self.token_fn(), timeout=timeout or self.timeout_s, **kw)

    def profile(self) -> dict[str, Any]:
        return self.call("GET", f"{GMAIL}/profile")

    def watch(self, topic: str) -> dict[str, Any]:
        return self.call("POST", f"{GMAIL}/watch", body={"topicName": topic, "labelIds": ["INBOX"]})

    def added(self, start: str) -> tuple[list[str], str]:
        ids: list[str] = []
        page: str | None = None
        latest = start
        while True:
            params: dict[str, Any] = {"startHistoryId": start, "historyTypes": "messageAdded", "labelId": "INBOX"}
            if page:
                params["pageToken"] = page
            try:
                reply = self.call("GET", f"{GMAIL}/history", params=params)
            except Missing as error:
                raise Expired(str(error)) from None
            for record in reply.get("history", []):
                for item in record.get("messagesAdded", []):
                    mid = item["message"]["id"]
                    if mid not in ids:
                        ids.append(mid)
            latest = str(reply.get("historyId", latest))
            page = reply.get("nextPageToken")
            if not page:
                return ids, latest

    def raw(self, message_id: str) -> bytes | None:
        try:
            reply = self.call("GET", f"{GMAIL}/messages/{message_id}", params={"format": "raw"})
        except Missing:
            return None
        return base64.urlsafe_b64decode(reply["raw"] + "=" * (-len(reply["raw"]) % 4))

    def send_message(self, *, to: str, subject: str, body_text: str) -> dict[str, Any]:
        msg = email.message.EmailMessage()
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body_text)
        raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        return self.call("POST", f"{GMAIL}/messages/send", body={"raw": raw_b64})

    def calendar(self, calendar_id: str, sync: str | None = None) -> tuple[list[dict[str, Any]], str]:
        events: list[dict[str, Any]] = []
        page: str | None = None
        while True:
            params: dict[str, Any] = {"maxResults": 250, "showDeleted": "true"}
            if sync:
                params["syncToken"] = sync
            if page:
                params["pageToken"] = page
            reply = self.call("GET", f"{CALENDAR}{quote(calendar_id, safe='')}/events", params=params)
            events.extend(reply.get("items", []))
            page = reply.get("nextPageToken")
            if not page:
                return events, reply["nextSyncToken"]

    def create_calendar_event(self, calendar_id: str, event_body: dict[str, Any]) -> dict[str, Any]:
        return self.call("POST", f"{CALENDAR}{quote(calendar_id, safe='')}/events", body=event_body)

    def pull(self, subscription: str, limit: int, hold_s: float) -> tuple[list[str], list[str]]:
        reply = self.call("POST", f"{PUBSUB}{subscription}:pull", body={"maxMessages": limit}, timeout=hold_s)
        received = reply.get("receivedMessages", [])
        return (
            [m["ackId"] for m in received],
            [str(json.loads(base64.b64decode(m["message"]["data"]))["historyId"]) for m in received],
        )

    def ack(self, subscription: str, ack_ids: list[str]) -> None:
        self.call("POST", f"{PUBSUB}{subscription}:acknowledge", body={"ackIds": ack_ids})
