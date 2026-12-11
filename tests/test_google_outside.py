"""Tests for the severable custody-backed and action-gated Google outside."""
import asyncio
import base64
import email.message
import json

import httpx

from outsides.common import ZaumOutsideClient
from outsides.google import CustodyAccess, GoogleOutside
from outsides.imap.store import Store


def test_google_outside_custody_polling_and_gated_outbound(tmp_path):
    stored_creds = {}
    posted_dialogue = []
    reported_actions = []
    sent_gmail = []
    decision = "pending"

    def zaum_handler(request: httpx.Request):
        if request.url.path == "/v1/credentials/google-oauth" and request.method == "PUT":
            stored_creds["google-oauth"] = json.loads(request.content)["value"]
            return httpx.Response(200, json={"name": "google-oauth", "version": 1})
        if request.url.path == "/v1/credentials/google-oauth/releases":
            return httpx.Response(200, json={"name": "google-oauth", "version": 1, "value": stored_creds["google-oauth"]})
        if request.url.path == "/v1/dialogue" and request.method == "POST":
            posted_dialogue.append(json.loads(request.content))
            return httpx.Response(200, json={"event_id": f"$dlg-{len(posted_dialogue)}"})
        if request.url.path == "/v1/outside/action-requests":
            return httpx.Response(200, json={"request_id": "req-g1", "decision": decision})
        if request.url.path == "/v1/outside/actions":
            reported_actions.append(json.loads(request.content))
            return httpx.Response(200, json={"receipt_id": 7})
        raise AssertionError(request.url.path)

    msg = email.message.EmailMessage()
    msg["From"] = "security@github.com"
    msg["To"] = "user@example.com"
    msg["Subject"] = "Your verification code is 123456"
    msg.set_content("Use OTP 123456")
    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")

    def fake_google_http(method, url, *, token=None, params=None, body=None, form=None, timeout=15.0):
        if "oauth2.googleapis.com/token" in url:
            return {"access_token": "ya29.mock", "expires_in": 3600}
        if url.endswith("/profile"):
            return {"historyId": "100"}
        if url.endswith("/history"):
            return {"history": [{"messagesAdded": [{"message": {"id": "m1"}}]}], "historyId": "101"}
        if "/messages/m1" in url:
            return {"raw": raw_b64}
        if url.endswith("/messages/send"):
            sent_gmail.append(body)
            return {"id": "sent-1"}
        raise AssertionError(url)

    async def run():
        nonlocal decision
        async with httpx.AsyncClient(transport=httpx.MockTransport(zaum_handler)) as http:
            client = ZaumOutsideClient("http://zaum-api", token_supplier=lambda: "g-tok", http=http)
            access = CustodyAccess(client, http_request=fake_google_http)
            meta = await access.store_oauth_credential(
                client_id="cid", client_secret="csec", refresh_token="rt-secret", authorization=["$consent"]
            )
            assert meta["version"] == 1
            store = Store(tmp_path / "google.db")
            g = GoogleOutside(client, store, access, account="user@gmail.com")

            # First poll initializes history cursor to present without backfilling
            assert await g.poll_mail() == 0
            # Second poll ingests 1 message unjudged
            assert await g.poll_mail() == 1
            payload = json.loads(posted_dialogue[0]["body"])
            assert "entry" not in payload["events"][0]
            assert payload["events"][0]["subject"] == "Your verification code is 123456"

            # Outbound send refused cleanly while pending
            r_pending = await g.execute_outbound_action(
                request_event_id="$req1",
                action="gmail.send",
                arguments={"to": "alice@example.com", "subject": "Hi", "body": "Hello"},
            )
            assert r_pending["status"] == "pending"
            assert sent_gmail == []

            # Approved by owner -> executes once and reports durable action receipt
            decision = "allow"
            r_ok = await g.execute_outbound_action(
                request_event_id="$req1",
                action="gmail.send",
                arguments={"to": "alice@example.com", "subject": "Hi", "body": "Hello"},
            )
            assert r_ok["status"] == "executed"
            assert len(sent_gmail) == 1
            assert len(reported_actions) == 1

    asyncio.run(run())
