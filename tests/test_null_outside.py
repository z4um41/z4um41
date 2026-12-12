"""Tests for the severable Null reference outside."""
import ast
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import Principal
from outsides.common import ZaumAPIError, ZaumOutsideClient
from outsides.null import NullOutside

ROOT = Path(__file__).resolve().parents[1]


def test_outsides_directory_is_strictly_severed_from_api_and_inside():
    for py_file in (ROOT / "outsides").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in ("api", "inside", "apis"), f"{py_file} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                assert top not in ("api", "inside", "apis"), f"{py_file} imports from {node.module}"


def test_null_outside_loop_and_sleep_handling():
    calls = []
    asleep = False

    def api_handler(request: httpx.Request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/v1/identity":
            return httpx.Response(200, json={"kind": "outside", "being": "null", "issuer": "zaum", "subject": "sub"})
        if request.url.path == "/v1/dialogue" and request.method == "GET":
            return httpx.Response(200, json={
                "transport": "matrix", "room_id": "!room:zaum.local",
                "inside_id": "@zaum-child-null:zaum.local", "outside_id": "@zaum-outside-null:zaum.local",
                "allowed_members": ["@zaum-child-null:zaum.local", "@zaum-outside-null:zaum.local", "@memory:zaum.local"],
            })
        if request.url.path == "/v1/dialogue/events":
            if asleep:
                return httpx.Response(403, json={"type": "urn:zaum:problem:outside-asleep", "detail": "Outside null is asleep"})
            return httpx.Response(200, json={
                "events": [
                    {"event_id": "$ev1", "sender": "@zaum-child-null:zaum.local", "content": {"body": "ping"}},
                    {"event_id": "$ev2", "sender": "@zaum-outside-null:zaum.local", "content": {"body": "ignore own"}},
                ],
                "next_event_id": "$ev2",
            })
        if request.url.path == "/v1/dialogue" and request.method == "POST":
            body = json.loads(request.content)
            assert body["transaction_id"] == "null-reply-$ev1"
            assert body["body"] == "null-ack: ping"
            return httpx.Response(200, json={"event_id": "$reply1"})
        raise AssertionError(request.url.path)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(api_handler)) as http:
            client = ZaumOutsideClient("http://zaum-api", token_supplier=lambda: "tok", http=http)
            null = NullOutside(client, wait_s=0.0)
            res = await null.step()
            assert res == [{"event_id": "$reply1"}]
            assert null.after == "$ev2"
            assert null.sleeping is False

            nonlocal asleep
            asleep = True
            res2 = await null.step()
            assert res2 == []
            assert null.sleeping is True

    asyncio.run(run())


def test_null_outside_against_live_fastapi_app():
    @asynccontextmanager
    async def startup(app):
        async def auth(request):
            return Principal("outside", "spiffe://zaum.local/outside/null", "null", "spiffe://zaum.local")

        pair = SimpleNamespace(
            inside="@zaum-child-null:zaum.local",
            outside="@zaum-outside-null:zaum.local",
            room="!pair-null:zaum.local",
            indexer="@memory:zaum.local",
        )
        app.state.beings = SimpleNamespace(pair=httpx.AsyncClient)
        async def get_pair(being):
            return pair
        async def check(p):
            return None
        async def send(being, body):
            return {"event_id": f"$live-{body.transaction_id}"}
        app.state.beings = SimpleNamespace(pair=get_pair)
        app.state.dialogue = SimpleNamespace(check=check, send=send)
        app.state.origin = "http://testserver"
        app.state.auth = SimpleNamespace(authenticate=auth)
        yield

    app = create_app(startup=startup)
    with TestClient(app, client=("127.0.0.1", 50000)) as tc:
        r = tc.get("/v1/identity", headers={"Authorization": "Bearer any"})
        assert r.status_code == 200 and r.json()["being"] == "null"
        p = tc.post("/v1/dialogue", headers={"Authorization": "Bearer any"}, json={"transaction_id": "t1", "body": "hello"})
        assert p.status_code == 200 and p.json()["event_id"] == "$live-t1"
