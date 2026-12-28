"""Tests for the severable Prime outside."""
import asyncio
import json

import httpx

from outsides.common import ZaumOutsideClient
from outsides.prime import PrimeOutside


def test_prime_outside_directives_and_gated_sleep():
    posted = []
    reported = []
    owner_puts = []

    def api_handler(request: httpx.Request):
        if request.url.path == "/v1/beings/gmail/outside-state" and request.method == "PUT":
            owner_puts.append(json.loads(request.content))
            return httpx.Response(200, json={"being": "gmail", "state": "asleep"})
        if request.url.path == "/v1/identity":
            return httpx.Response(200, json={"kind": "outside", "being": "prime"})
        if request.url.path == "/v1/dialogue" and request.method == "GET":
            return httpx.Response(200, json={"inside_id": "@zaum-prime:zaum.local", "outside_id": "@zaum-outside-prime:zaum.local", "room_id": "!prime:zaum.local"})
        if request.url.path == "/v1/dialogue/events":
            return httpx.Response(200, json={
                "events": [
                    {"event_id": "$r1", "sender": "@zaum-prime:zaum.local", "content": {"body": json.dumps({"kind": "prime_activity_answer", "text": "Read only"})}},
                    {"event_id": "$d1", "sender": "@zaum-prime:zaum.local", "content": {"body": json.dumps({"kind": "sleep_being", "being": "gmail", "reason": "night"})}},
                ],
                "next_event_id": "$d1",
            })
        if request.url.path == "/v1/outside/action-requests":
            body = json.loads(request.content)
            assert body["action"] == "prime.sleep_being"
            return httpx.Response(200, json={"request_id": "req-9", "decision": "allow"})
        if request.url.path == "/v1/outside/actions":
            reported.append(json.loads(request.content))
            return httpx.Response(200, json={"receipt_id": 1})
        if request.url.path == "/v1/dialogue" and request.method == "POST":
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"event_id": "$ack1"})
        if request.url.path == "/v1/beings":
            return httpx.Response(200, json=[{"being": "prime"}, {"being": "gmail"}])
        if request.url.path == "/v1/funding":
            return httpx.Response(200, json={"envelope": {"max_usd": "20"}})
        raise AssertionError(request.url.path)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(api_handler)) as http:
            client = ZaumOutsideClient("http://zaum-api", token_supplier=lambda: "prime-tok", http=http)
            prime = PrimeOutside(client, owner_http=http, owner_headers={"Authorization": "Bearer owner"}, wait_s=0.0)
            rep = await prime.status_report()
            assert len(rep["beings"]) == 2
            res = await prime.step()
            assert res[0]["status"] == "executed"
            assert owner_puts[0]["state"] == "asleep"
            assert len(reported) == 1
            assert len(posted) == 1

    asyncio.run(run())
