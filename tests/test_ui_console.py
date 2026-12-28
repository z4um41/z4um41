"""Tests for the First-Screen Owner Console UI at / and /v1/console."""
import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import httpx
import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import Principal
from api.beings import Registry
from api.custody import CustodyStore
from api.dialogue import Dialogue, Settings
from rehearsal.cluster import Cluster
from witness.daemon import tick_once
from witness.store import WitnessStore

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def console_env():
    c = Cluster()
    try:
        c.models()
        for name in (
            "001_service_role",
            "005_outside_identity",
            "006_being_registry",
            "007_conversation_birth",
            "009_shared_inside_store",
            "010_child_processes",
            "016_outside_custody",
            "017_owner_sovereignty",
            "018_soma_observations",
        ):
            c.psql((ROOT / "api/db" / f"{name}.sql").read_text(), database="zaum_models")
        c.psql(
            "INSERT INTO api.beings(being, inside, outside, room, indexer, registered_by) VALUES "
            "('prime', '@zaum-prime:zaum.local', '@zaum-outside-prime:zaum.local', '!pair-prime:zaum.local', '@memory:zaum.local', 'test'), "
            "('face', '@zaum-face:zaum.local', '@zaum-outside-face:zaum.local', '!pair-face:zaum.local', '@memory:zaum.local', 'test'), "
            "('gmail', '@zaum-child-gmail:zaum.local', '@zaum-outside-gmail:zaum.local', '!pair-gmail:zaum.local', '@memory:zaum.local', 'test'); "
            "INSERT INTO models.envelopes(max_usd, max_attempts, max_tool_executions, ends_at, set_by, reason) VALUES "
            "(25.00, 1000, 100, clock_timestamp() + interval '1 day', 'owner', 'console test'); "
            "INSERT INTO models.calls(being, side, route, attempts, ok, cost_usd) VALUES "
            "('prime', 'inside', 'openai:gpt-5-mini', '[]'::jsonb, true, 0.25), "
            "('face', 'outside', 'openai:gpt-realtime-mini', '[]'::jsonb, true, 0.50);",
            database="zaum_models",
        )
        yield c
    finally:
        c.stop()


def test_first_screen_console_json_and_html(console_env, tmp_path):
    c = console_env
    master_key = os.urandom(32)
    witness = WitnessStore(tmp_path / "witness", slots_per_tick=8)

    matrix_events = {
        "!pair-gmail:zaum.local": {
            "$req1": {
                "event_id": "$req1",
                "room_id": "!pair-gmail:zaum.local",
                "sender": "@zaum-child-gmail:zaum.local",
                "type": "m.room.message",
                "content": {"msgtype": "m.text", "body": "Send email"},
            }
        }
    }
    sent_count = 0

    def matrix_handler(request: httpx.Request):
        nonlocal sent_count
        from urllib.parse import unquote
        path = unquote(request.url.path)
        if path.endswith("/joined_rooms"):
            return httpx.Response(200, json={"joined_rooms": ["!pair-gmail:zaum.local"]})
        if path.endswith("/joined_members"):
            return httpx.Response(200, json={
                "joined": {"@zaum-child-gmail:zaum.local": {}, "@zaum-outside-gmail:zaum.local": {}, "@memory:zaum.local": {}}
            })
        if "/event/" in path:
            ev_id = path.rsplit("/event/", 1)[1]
            return httpx.Response(200, json=matrix_events["!pair-gmail:zaum.local"][ev_id])
        if "/send/m.room.message/" in path:
            sent_count += 1
            return httpx.Response(200, json={"event_id": f"$mx-{sent_count}"})
        raise AssertionError(path)

    @asynccontextmanager
    async def startup(app):
        async def auth(request):
            tok = request.headers["authorization"]
            if tok == "Bearer gmail-outside":
                return Principal("outside", "spiffe://zaum.local/outside/gmail", "gmail", "spiffe://zaum.local")
            if tok == "Bearer owner":
                return Principal("owner", "owner")
            raise AssertionError(tok)

        async with asyncpg.create_pool(c.dsn("zaum_api", "zaum_models"), min_size=1, max_size=4) as pool, \
                httpx.AsyncClient(transport=httpx.MockTransport(matrix_handler)) as matrix_http:
            reg = Registry(pool)
            pairs = await reg.pairs()
            d = Dialogue(matrix_http, "http://synapse:8008", "as-token",
                         Settings(timeout_s=5, page_size=10, poll_interval_s=0.01, max_wait_s=1, pairs=pairs),
                         reg, pool=pool)
            cust = CustodyStore(pool, master_key, dialogue=d)
            app.state.pool = pool
            app.state.beings = reg
            app.state.dialogue = d
            app.state.custody = cust
            app.state.witness = witness
            app.state.origin = "http://testserver"
            app.state.auth = SimpleNamespace(authenticate=auth)
            yield

    app = create_app(startup=startup)
    gh = {"Authorization": "Bearer gmail-outside"}
    own = {"Authorization": "Bearer owner"}

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        assert client.put("/v1/credentials/google-oauth", headers=gh, json={
            "operation": "cred-1", "expected_version": None, "provider": "google", "kind": "oauth_refresh",
            "value": {"refresh_token": "secret-value-never-leaked"}, "authorization": ["$consent"],
        }).status_code == 200
        assert client.post("/v1/outside/action-requests", headers=gh, json={
            "operation": "act-1", "request_event_id": "$req1", "action": "gmail.send",
            "arguments": {"to": "alice@example.com"},
        }).status_code == 200

        async def do_tick():
            async with asyncpg.create_pool(c.dsn("zaum_api", "zaum_models"), min_size=1, max_size=2) as p:
                return await tick_once(p, witness)
        asyncio.run(do_tick())

        # Outside denied access to owner console
        assert client.get("/", headers=gh).status_code == 403
        assert client.get("/v1/console", headers=gh).status_code == 403

        res_json = client.get("/v1/console", headers=own)
        assert res_json.status_code == 200
        assert res_json.headers["cache-control"] == "no-store"
        assert "secret-value-never-leaked" not in res_json.text
        data = res_json.json()
        assert {n["being"] for n in data["network"]["nodes"]} == {"face", "gmail", "prime"}
        assert any(e == {"from": "prime", "to": "gmail", "kind": "child"} for e in data["network"]["edges"])
        assert data["spend"]["envelope"]["max_usd"] == "25.000000"
        assert len(data["spend"]["per_being"]) == 2
        assert len(data["credentials"]) == 1 and data["credentials"][0]["name"] == "google-oauth"
        assert len(data["pending_actions"]) == 1 and data["pending_actions"][0]["action"] == "gmail.send"
        assert data["witness"]["configured"] is True and data["witness"]["commit_count"] == 1

        res_html = client.get("/", headers=own)
        assert res_html.status_code == 200
        assert res_html.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in res_html.headers["content-security-policy"]
        assert "ZAUM Owner Console" in res_html.text
        assert "network-svg" in res_html.text
        assert "secret-value-never-leaked" not in res_html.text


def test_browser_can_parse_owner_console():
    """A malformed inline handler disables all tabs and chat before startup."""
    import shutil
    import subprocess
    from api.ui import render_console_html

    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI"):
            pytest.fail("Node.js is required to check the rendered console in CI")
        pytest.skip("Install Node.js to check the rendered console")
    html = render_console_html({"pulses": [{"world": {"summary": "it's </script> time"}}]}).body.decode()
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    result = subprocess.run([node, "--check"], input=script, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
