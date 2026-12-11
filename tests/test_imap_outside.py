"""Tests for the severable read-only IMAP outside."""
import asyncio
import email.message
import json

import httpx

from outsides.common import ZaumOutsideClient
from outsides.imap import ImapOutside
from outsides.imap.message import mail_event
from outsides.imap.store import Store


class FakeMailbox:
    def __init__(self, uidvalidity: int, newest_uid: int, messages: dict[int, bytes]):
        self.uidvalidity = uidvalidity
        self._newest = newest_uid
        self._messages = messages

    def newest(self) -> int:
        return self._newest

    def after(self, uid: int, limit: int) -> list[int]:
        return sorted(u for u in self._messages if u > uid)[:limit]

    def fetch(self, uid: int) -> bytes:
        return self._messages[uid]


def test_mail_event_passes_facts_unjudged():
    msg = email.message.EmailMessage()
    msg["From"] = "Alerts <no-reply@bank.example>"
    msg["Subject"] = "Password reset requested"
    msg["Authentication-Results"] = "mx.local; spf=pass; dkim=pass"
    msg.set_content("Click to reset your password.")
    ev = mail_event(msg.as_bytes(), account="user@example.com", id="1:5")
    assert "entry" not in ev
    assert set(ev) == {
        "kind",
        "account",
        "id",
        "message_id",
        "sha256",
        "received_at",
        "from",
        "to",
        "subject",
        "text",
        "authentication_results",
    }
    assert ev["subject"] == "Password reset requested"
    assert "spf=pass" in ev["authentication_results"]


def test_imap_outside_cursor_and_custody_release(tmp_path):
    posted = []

    def handler(request: httpx.Request):
        if request.url.path == "/v1/credentials/imap-mailbox/releases":
            return httpx.Response(200, json={"version": 1, "value": {"password": "app-pw"}})
        if request.url.path == "/v1/dialogue":
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"event_id": "$mx-imap-1"})
        raise AssertionError(request.url.path)

    msg = email.message.EmailMessage()
    msg["From"] = "security@service.example"
    msg["Subject"] = "New sign-in from Tokyo"
    msg.set_content("New login detected.")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = ZaumOutsideClient("http://zaum-api", token_supplier=lambda: "imap-tok", http=http)
            store = Store(tmp_path / "imap.db")
            watcher = ImapOutside(client, store, account="me@example.com")
            creds = await watcher.release_imap_credentials()
            assert creds["password"] == "app-pw"

            mbox = FakeMailbox(uidvalidity=99, newest_uid=10, messages={11: msg.as_bytes()})
            assert await watcher.poll_once(mbox) == 0  # initializes cursor at UID 10
            assert await watcher.poll_once(mbox) == 1
            assert store.cursor("me@example.com", "INBOX")["uid"] == 11
            assert posted[0]["transaction_id"] == "mail.99.11-11"
            posted_ev = json.loads(posted[0]["body"])["events"][0]
            assert "entry" not in posted_ev
            assert posted_ev["subject"] == "New sign-in from Tokyo"

    asyncio.run(run())
