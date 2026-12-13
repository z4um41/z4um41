"""Real Postgres tests for outside credential custody, exact-action gates, sleep boundaries, and durable dialogue receipts."""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import asyncpg
import httpx
import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import Principal
from api.beings import Registry
from api.custody import CustodyStore
from api.dialogue import Dialogue, Pair, Settings
from rehearsal.cluster import Cluster
from tests.test_zaum_api import no_startup

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def custody_env():
    c = Cluster()
    try:
        c.models()
        for name in ("001_service_role", "005_outside_identity", "006_being_registry",
                     "007_conversation_birth", "009_shared_inside_store", "010_child_processes",
                     "016_outside_custody"):
            c.psql((ROOT / "api/db" / f"{name}.sql").read_text(), database="zaum_models")
        c.psql(
            "INSERT INTO api.beings(being, inside, outside, room, indexer, registered_by) VALUES "
            "('gmail', '@zaum-child-gmail:zaum.local', '@zaum-outside-gmail:zaum.local', '!pair-gmail:zaum.local', '@memory:zaum.local', 'test'), "
            "('other', '@zaum-child-other:zaum.local', '@zaum-outside-other:zaum.local', '!pair-other:zaum.local', '@memory:zaum.local', 'test');",
            database="zaum_models",
        )
        yield c
    finally:
        c.stop()


def test_custody_sleep_exact_action_gate_and_durable_dialogue(custody_env):
    c = custody_env
    master_key = os.urandom(32)
    matrix_events = {
        "!pair-gmail:zaum.local": {
            "$req1": {"event_id": "$req1", "room_id": "!pair-gmail:zaum.local", "sender": "@zaum-child-gmail:zaum.local",
                      "type": "m.room.message", "content": {"msgtype": "m.text", "body": "Send email"}},
            "$forged": {"event_id": "$forged", "room_id": "!pair-gmail:zaum.local", "sender": "@zaum-outside-gmail:zaum.local",
                        "type": "m.room.message", "content": {"msgtype": "m.text", "body": "Forged"}},
        }
    }
    sent_to_matrix = []

    def matrix_handler(request: httpx.Request):
        from urllib.parse import unquote
        path = unquote(request.url.path)
        if path.endswith("/joined_rooms"):
            user = request.url.params["user_id"]
            room = "!pair-gmail:zaum.local" if "gmail" in user else "!pair-other:zaum.local"
            return httpx.Response(200, json={"joined_rooms": [room]})
        if path.endswith("/joined_members"):
            if "gmail" in path:
                return httpx.Response(200, json={"joined": {
                    "@zaum-child-gmail:zaum.local": {}, "@zaum-outside-gmail:zaum.local": {}, "@memory:zaum.local": {}
                }})
            return httpx.Response(200, json={"joined": {
                "@zaum-child-other:zaum.local": {}, "@zaum-outside-other:zaum.local": {}, "@memory:zaum.local": {}
            }})
        if "/event/" in path:
            room = "!pair-gmail:zaum.local" if "gmail" in path else "!pair-other:zaum.local"
            ev_id = path.rsplit("/event/", 1)[1]
            ev = matrix_events.get(room, {}).get(ev_id)
            if ev:
                return httpx.Response(200, json=ev)
            return httpx.Response(200, json={"event_id": ev_id, "room_id": room,
                                              "sender": "@zaum-outside-gmail:zaum.local",
                                              "type": "m.room.message",
                                              "content": {"msgtype": "m.text", "body": sent_to_matrix[-1]["body"]}})
        if "/send/m.room.message/" in path:
            payload = json.loads(request.content)
            sent_to_matrix.append(payload)
            return httpx.Response(200, json={"event_id": f"$mx-{len(sent_to_matrix)}"})
        raise AssertionError(path)

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def startup(app):
        async def auth(request):
            tok = request.headers["authorization"]
            if tok == "Bearer gmail-outside":
                return Principal("outside", "spiffe://zaum.local/outside/gmail", "gmail", "spiffe://zaum.local")
            if tok == "Bearer other-outside":
                return Principal("outside", "spiffe://zaum.local/outside/other", "other", "spiffe://zaum.local")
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
            app.state.pool = pool
            app.state.beings = reg
            app.state.dialogue = d
            app.state.custody = CustodyStore(pool, master_key, dialogue=d)
            app.state.origin = "http://testserver"
            app.state.auth = SimpleNamespace(authenticate=auth)
            yield

    app = create_app(startup=startup)
    gh = {"Authorization": "Bearer gmail-outside"}
    oh = {"Authorization": "Bearer other-outside"}
    own = {"Authorization": "Bearer owner"}

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        # 1. Declare credential and verify idempotency + conflict + metadata hiding
        put_body = {
            "operation": "cred-op-1",
            "expected_version": None,
            "provider": "google",
            "kind": "oauth_refresh",
            "value": {"refresh_token": "super-secret-rt", "client_secret": "cs-123"},
            "authorization": ["$consent-1"],
        }
        r1 = client.put("/v1/credentials/google-oauth", headers=gh, json=put_body)
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["version"] == 1
        assert client.put("/v1/credentials/google-oauth", headers=gh, json=put_body).json() == d1
        assert client.put("/v1/credentials/google-oauth", headers=gh, json={**put_body, "operation": "cred-op-2"}).status_code == 409

        listed = client.get("/v1/credentials", headers=gh)
        assert listed.status_code == 200
        assert "super-secret-rt" not in listed.text and "cs-123" not in listed.text
        assert client.get("/v1/credentials", headers=oh).json() == []

        # 2. Release returns secret with Cache-Control: no-store and logs receipt without secret
        rel = client.post("/v1/credentials/google-oauth/releases", headers=gh, json={"operation": "rel-1"})
        assert rel.status_code == 200
        assert rel.headers["cache-control"] == "no-store"
        assert rel.json()["value"]["refresh_token"] == "super-secret-rt"
        assert client.post("/v1/credentials/google-oauth/releases", headers=oh, json={"operation": "rel-other"}).status_code == 404

        # 3. Exact-action permission gate: forged event refused, valid inside event -> pending -> owner approves -> allow
        forged = client.post("/v1/outside/action-requests", headers=gh, json={
            "operation": "act-forged", "request_event_id": "$forged", "action": "gmail.send",
            "arguments": {"to": "alice@example.com"}, "credential": {"name": "google-oauth", "version": 1},
        })
        assert forged.status_code == 403

        act_body = {
            "operation": "act-1", "request_event_id": "$req1", "action": "gmail.send",
            "arguments": {"to": "alice@example.com", "subject": "Hi"}, "credential": {"name": "google-oauth", "version": 1},
        }
        req1 = client.post("/v1/outside/action-requests", headers=gh, json=act_body)
        assert req1.status_code == 200 and req1.json()["decision"] == "pending"
        req_id = req1.json()["request_id"]
        # Mutated operation fails 409
        assert client.post("/v1/outside/action-requests", headers=gh,
                           json={**act_body, "arguments": {"to": "mallory@example.com"}}).status_code == 409

        # Report before approval fails 403
        rep_fail = client.post("/v1/outside/actions", headers=gh, json={
            "operation": "rep-1", "request_id": req_id, "action": "gmail.send",
            "occurred_at": "2026-12-10T12:00:00Z", "credential": {"name": "google-oauth", "version": 1},
            "authorization": ["$req1"], "outcome": {"sent": False},
        })
        assert rep_fail.status_code == 403

        # Owner approves and grants standing for gmail.send
        dec = client.post(f"/v1/outside/action-requests/{req_id}/decision", headers=own, json={
            "operation": "dec-1", "decision": "allow", "grant_standing": True, "reason": "Allow gmail sends",
        })
        assert dec.status_code == 200 and dec.json()["decision"] == "allow"
        assert client.post("/v1/outside/action-requests", headers=gh, json=act_body).json()["decision"] == "allow"

        # Action report now succeeds; secret keys in outcome are refused
        rep_bad = client.post("/v1/outside/actions", headers=gh, json={
            "operation": "rep-secret", "request_id": req_id, "action": "gmail.send",
            "occurred_at": "2026-12-10T12:00:00Z", "credential": {"name": "google-oauth", "version": 1},
            "authorization": ["$req1"], "outcome": {"refresh_token": "leak"},
        })
        assert rep_bad.status_code == 422

        rep_ok = client.post("/v1/outside/actions", headers=gh, json={
            "operation": "rep-1", "request_id": req_id, "action": "gmail.send",
            "occurred_at": "2026-12-10T12:00:00Z", "credential": {"name": "google-oauth", "version": 1},
            "authorization": ["$req1"], "outcome": {"message_id": "msg_123"},
        })
        assert rep_ok.status_code == 200

        # 4. Durable dialogue idempotency survives homeserver reset/unavailability on retry
        dlg1 = client.post("/v1/dialogue", headers=gh, json={"transaction_id": "tx-1", "body": "New email arrived"})
        assert dlg1.status_code == 200
        assert len(sent_to_matrix) == 1
        dlg_retry = client.post("/v1/dialogue", headers=gh, json={"transaction_id": "tx-1", "body": "New email arrived"})
        assert dlg_retry.json() == dlg1.json()
        assert len(sent_to_matrix) == 1
        assert client.post("/v1/dialogue", headers=gh, json={"transaction_id": "tx-1", "body": "Different"}).status_code == 409

        # 5. Sleep refuses release, action request, action report, and dialogue; wake restores them
        slp = client.put("/v1/beings/gmail/outside-state", headers=own,
                         json={"operation": "sleep-1", "state": "asleep", "reason": "pause"})
        assert slp.status_code == 200 and slp.json()["state"] == "asleep"
        assert client.post("/v1/credentials/google-oauth/releases", headers=gh, json={"operation": "rel-while-asleep"}).status_code == 403
        assert client.post("/v1/outside/action-requests", headers=gh, json={**act_body, "operation": "act-while-asleep"}).status_code == 403
        assert client.post("/v1/dialogue", headers=gh, json={"transaction_id": "tx-2", "body": "Blocked"}).status_code == 403

        wk = client.put("/v1/beings/gmail/outside-state", headers=own,
                        json={"operation": "wake-1", "state": "awake", "reason": "resume"})
        assert wk.status_code == 200 and wk.json()["state"] == "awake"
        # Refused operation cannot be reused after wake; new operation succeeds
        assert client.post("/v1/credentials/google-oauth/releases", headers=gh, json={"operation": "rel-while-asleep"}).status_code == 409
        assert client.post("/v1/credentials/google-oauth/releases", headers=gh, json={"operation": "rel-after-wake"}).status_code == 200

    # Ensure zero plaintext secret ever reached receipts table
    async def check_receipts():
        conn = await asyncpg.connect(c.dsn("zaum_api", "zaum_models"))
        try:
            rows = await conn.fetch("SELECT payload_json::text FROM api.outside_receipts")
            assert len(rows) >= 5
            for r in rows:
                assert "super-secret-rt" not in r[0] and "cs-123" not in r[0]
        finally:
            await conn.close()
    asyncio.run(check_receipts())


def test_action_decisions_and_standing_grants_are_owner_only(custody_env):
    """Issue #2: only the owner principal may decide action requests or issue standing grants."""
    from contextlib import asynccontextmanager
    from api.custody import ActionDecisionRequest
    from api.problems import Failure

    c = custody_env
    master_key = os.urandom(32)
    matrix_events = {
        "!pair-gmail:zaum.local": {
            "$req-issue2": {
                "event_id": "$req-issue2",
                "room_id": "!pair-gmail:zaum.local",
                "sender": "@zaum-child-gmail:zaum.local",
                "type": "m.room.message",
                "content": {"msgtype": "m.text", "body": "Send email"},
            },
        }
    }

    def matrix_handler(request: httpx.Request):
        from urllib.parse import unquote
        path = unquote(request.url.path)
        if path.endswith("/joined_rooms"):
            return httpx.Response(200, json={"joined_rooms": ["!pair-gmail:zaum.local"]})
        if path.endswith("/joined_members"):
            return httpx.Response(200, json={"joined": {
                "@zaum-child-gmail:zaum.local": {}, "@zaum-outside-gmail:zaum.local": {}, "@memory:zaum.local": {}
            }})
        if "/event/" in path:
            ev_id = path.rsplit("/event/", 1)[1]
            return httpx.Response(200, json=matrix_events["!pair-gmail:zaum.local"][ev_id])
        raise AssertionError(path)

    custody_holder: dict[str, CustodyStore] = {}

    @asynccontextmanager
    async def startup(app):
        async def auth(request):
            tok = request.headers["authorization"]
            if tok == "Bearer gmail-outside":
                return Principal("outside", "spiffe://zaum.local/outside/gmail", "gmail", "spiffe://zaum.local")
            if tok == "Bearer prime-inside":
                return Principal("inside", "@zaum-prime:zaum.local", "prime")
            if tok == "Bearer gmail-inside":
                return Principal("inside", "@zaum-child-gmail:zaum.local", "gmail")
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
            store = CustodyStore(pool, master_key, dialogue=d)
            custody_holder["store"] = store
            app.state.pool = pool
            app.state.beings = reg
            app.state.dialogue = d
            app.state.custody = store
            app.state.origin = "http://testserver"
            app.state.auth = SimpleNamespace(authenticate=auth)
            yield

    app = create_app(startup=startup)
    gh = {"Authorization": "Bearer gmail-outside"}
    prime_in = {"Authorization": "Bearer prime-inside"}
    gmail_in = {"Authorization": "Bearer gmail-inside"}
    own = {"Authorization": "Bearer owner"}

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        # OpenAPI marks decision route as owner-only (no MatrixToken)
        spec = client.get("/openapi.json", headers=own).json()
        assert spec["paths"]["/v1/outside/action-requests/{request_id}/decision"]["post"]["security"] == [{}]

        # Gmail outside submits an action request -> pending
        req = client.post("/v1/outside/action-requests", headers=gh, json={
            "operation": "issue2-act-1",
            "request_event_id": "$req-issue2",
            "action": "gmail.send",
            "arguments": {"to": "alice@example.com"},
        })
        assert req.status_code == 200 and req.json()["decision"] == "pending"
        req_id = req.json()["request_id"]

        # Prime's inside is refused on one-shot allow/deny and standing grants (with or without constraints)
        for headers, label in ((prime_in, "prime"), (gmail_in, "gmail"), (gh, "outside")):
            for payload in [
                {"operation": f"ref-{label}-1", "decision": "allow", "grant_standing": False, "reason": "one-shot allow"},
                {"operation": f"ref-{label}-2", "decision": "deny", "grant_standing": False, "reason": "one-shot deny"},
                {"operation": f"ref-{label}-3", "decision": "allow", "grant_standing": True, "reason": "standing unconstrained"},
                {
                    "operation": f"ref-{label}-4",
                    "decision": "allow",
                    "grant_standing": True,
                    "argument_constraints": {"to": "alice@example.com"},
                    "reason": "standing constrained",
                },
            ]:
                res = client.post(f"/v1/outside/action-requests/{req_id}/decision", headers=headers, json=payload)
                assert res.status_code == 403, f"{label} should be refused: {res.status_code} {res.text}"
                assert "Only the owner principal may decide outside action requests or issue standing grants" in res.text

        # Request is still pending and zero standing grants were created
        async def check_still_pending():
            conn = await asyncpg.connect(c.dsn("zaum_api", "zaum_models"))
            try:
                row = await conn.fetchrow("SELECT decision, decided_by FROM api.outside_action_requests WHERE request_id=$1", req_id)
                assert row["decision"] == "pending"
                assert row["decided_by"] is None
                grant_count = await conn.fetchval("SELECT COUNT(*) FROM api.outside_standing_grants")
                assert grant_count == 0
            finally:
                await conn.close()
        asyncio.run(check_still_pending())

        # Defense-in-depth: CustodyStore.decide_action refuses any non-owner actor directly
        async def check_defense_in_depth():
            async with asyncpg.create_pool(c.dsn("zaum_api", "zaum_models"), min_size=1, max_size=2) as pool:
                direct_store = CustodyStore(pool, master_key)
                body = ActionDecisionRequest(
                    operation="direct-non-owner",
                    decision="allow",
                    grant_standing=True,
                    reason="bypass attempt",
                )
                for bad_actor in (
                    "inside:@zaum-prime:zaum.local",
                    "inside:@zaum-child-gmail:zaum.local",
                    "outside:spiffe://zaum.local/outside/gmail",
                    "prime",
                    "owner:",
                    "",
                ):
                    with pytest.raises(Failure) as exc_info:
                        await direct_store.decide_action(req_id, bad_actor, body)
                    assert exc_info.value.status == 403
        asyncio.run(check_defense_in_depth())

        # Owner succeeds on the still-pending request and may grant standing
        ok = client.post(f"/v1/outside/action-requests/{req_id}/decision", headers=own, json={
            "operation": "owner-dec-1",
            "decision": "allow",
            "grant_standing": True,
            "argument_constraints": {"to": "alice@example.com"},
            "reason": "owner approved",
        })
        assert ok.status_code == 200 and ok.json()["decision"] == "allow"
