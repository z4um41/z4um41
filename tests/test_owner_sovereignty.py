"""Real Postgres tests for owner sovereignty controls: factory reset, memory edits, and verified export/import."""
import asyncio
import copy
import json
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
from api.owner_ops import OwnerOps
from rehearsal.cluster import Cluster
from witness.daemon import tick_once
from witness.store import WitnessStore

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def owner_env():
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
            "('gmail', '@zaum-child-gmail:zaum.local', '@zaum-outside-gmail:zaum.local', '!pair-gmail:zaum.local', '@memory:zaum.local', 'test'); "
            "INSERT INTO being.summaries(being, side, scope, level, covers, text) VALUES "
            "('gmail', 'inside', 'dialogue', 0, '[1]'::jsonb, 'Initial summary text'); "
            "INSERT INTO being.runtime_state(being, state, self_text) VALUES "
            "('gmail', '{\"cursor\": 7}'::jsonb, 'I am gmail');",
            database="zaum_models",
        )
        yield c
    finally:
        c.stop()


def test_owner_sovereignty_reset_memory_export_import(owner_env, tmp_path):
    c = owner_env
    master_key = os.urandom(32)
    witness_dir = tmp_path / "witness"
    witness = WitnessStore(witness_dir, slots_per_tick=8)

    matrix_events = {
        "!pair-gmail:zaum.local": {
            "$req1": {
                "event_id": "$req1",
                "room_id": "!pair-gmail:zaum.local",
                "sender": "@zaum-child-gmail:zaum.local",
                "type": "m.room.message",
                "content": {"msgtype": "m.text", "body": "Send email"},
            },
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
            app.state.owner_ops = OwnerOps(pool, witness=witness, custody=cust)
            app.state.origin = "http://testserver"
            app.state.auth = SimpleNamespace(authenticate=auth)
            yield

    app = create_app(startup=startup)
    gh = {"Authorization": "Bearer gmail-outside"}
    own = {"Authorization": "Bearer owner"}

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        # Create an action request + approve with standing grant so custody receipts exist
        req = client.post("/v1/outside/action-requests", headers=gh, json={
            "operation": "act-1", "request_event_id": "$req1", "action": "gmail.send",
            "arguments": {"to": "alice@example.com"},
        })
        assert req.status_code == 200
        req_id = req.json()["request_id"]
        dec = client.post(f"/v1/outside/action-requests/{req_id}/decision", headers=own, json={
            "operation": "dec-1", "decision": "allow", "grant_standing": True,
            "argument_constraints": {"to": "alice@example.com"}, "reason": "trust alice",
        })
        assert dec.status_code == 200

        # Non-owner refused 403 on owner endpoints
        assert client.get("/v1/owner/memory/summaries", headers=gh).status_code == 403
        assert client.post("/v1/owner/factory-reset", headers=gh, json={"confirmation": "FACTORY_RESET", "reason": "nope"}).status_code == 403

        # Inspect and edit/hide summaries
        sums = client.get("/v1/owner/memory/summaries", headers=own)
        assert sums.status_code == 200 and len(sums.json()) == 1
        sid = sums.json()[0]["id"]
        edited = client.patch(f"/v1/owner/memory/summaries/gmail:{sid}", headers=own,
                              json={"text": "Corrected summary", "reason": "typo fix"})
        assert edited.status_code == 200
        assert client.get("/v1/owner/memory/summaries", headers=own).json()[0]["text"] == "Corrected summary"

        assert client.delete(f"/v1/owner/memory/summaries/gmail:{sid}?reason=remove+noise", headers=own).status_code == 200
        assert client.get("/v1/owner/memory/summaries", headers=own).json() == []

        # Edit and revoke standing grant + edit/clear runtime state
        grants = client.get("/v1/owner/memory/standing_grants", headers=own).json()
        assert len(grants) == 1
        gid = grants[0]["grant_id"]
        assert client.patch(f"/v1/owner/memory/standing_grants/{gid}", headers=own,
                            json={"argument_constraints": {"to": "bob@example.com"}, "reason": "tighten"}).status_code == 200
        assert client.get("/v1/owner/memory/runtime_state", headers=own).json()[0]["state"]["cursor"] == 7
        assert client.patch("/v1/owner/memory/runtime_state/gmail", headers=own,
                            json={"state": {"cursor": 42}, "reason": "manual wind"}).status_code == 200
        assert client.get("/v1/owner/memory/runtime_state", headers=own).json()[0]["state"]["cursor"] == 42

        assert client.get("/v1/owner/memory/does_not_exist", headers=own).status_code == 404

        # Tick Witness to seal receipts before exporting Sovereignty Kit
        async def run_tick():
            async with asyncpg.create_pool(c.dsn("zaum_api", "zaum_models"), min_size=1, max_size=2) as p:
                return await tick_once(p, witness)
        commit = asyncio.run(run_tick())
        assert commit["commit_hash"]

        exported = client.post("/v1/owner/export", headers=own, json={"reason": "backup before reset"})
        assert exported.status_code == 200
        kit = exported.json()
        assert kit["version"] == 1
        assert len(kit["disclosures"]) >= 1
        assert len(kit["records"]["outside_receipts"]) >= 1

        # Factory reset: wrong confirmation refused 422
        assert client.post("/v1/owner/factory-reset", headers=own,
                           json={"confirmation": "wrong", "reason": "test"}).status_code == 422

        reset = client.post("/v1/owner/factory-reset", headers=own,
                            json={"confirmation": "FACTORY_RESET", "reason": "fresh start"})
        assert reset.status_code == 200
        rj = reset.json()
        assert rj["reset"] is True
        assert rj["witness_preserved"] is True
        assert rj["witness_head"] == witness.head()

        assert client.get("/v1/owner/memory/outside_receipts", headers=own).json() == []
        assert client.get("/v1/owner/memory/standing_grants", headers=own).json() == []
        assert client.get("/v1/owner/memory/runtime_state", headers=own).json()[0]["state"] == {}

        # Tamper 1 byte in disclosure entry -> import fails 422 with ZERO DB writes
        bad_kit = copy.deepcopy(kit)
        bad_kit["disclosures"][0]["entry"]["body"]["being"] = "tampered"
        imp_bad = client.post("/v1/owner/import", headers=own, json={"kit": bad_kit, "reason": "should fail"})
        assert imp_bad.status_code == 422
        assert client.get("/v1/owner/memory/outside_receipts", headers=own).json() == []

        # Tamper 1 byte in records payload mismatch -> fails 422 with ZERO DB writes
        bad_rec_kit = copy.deepcopy(kit)
        bad_rec_kit["records"]["outside_receipts"][0]["being"] = "evil"
        assert client.post("/v1/owner/import", headers=own, json={"kit": bad_rec_kit, "reason": "mismatch"}).status_code == 422
        assert client.get("/v1/owner/memory/outside_receipts", headers=own).json() == []

        # Valid Sovereignty Kit import restores receipts, standing grants, and overrides cleanly
        imp_ok = client.post("/v1/owner/import", headers=own, json={"kit": kit, "reason": "restore backup"})
        assert imp_ok.status_code == 200, imp_ok.text
        ij = imp_ok.json()
        assert ij["imported"] is True
        assert ij["verified_disclosures"] == len(kit["disclosures"])
        assert ij["restored"]["outside_receipts"] == len(kit["records"]["outside_receipts"])
        assert len(client.get("/v1/owner/memory/standing_grants", headers=own).json()) == 1
        assert client.get("/v1/owner/memory/summaries", headers=own).json() == []
