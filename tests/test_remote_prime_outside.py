"""Deterministic offline unit tests for the severable remote_prime outside."""
import asyncio
import hashlib
import json

import httpx
import pytest

from outsides.common import ZaumOutsideClient
from outsides.remote_prime import (
    RemotePrimeBridge,
    RemotePrimeError,
    RemotePrimeRevokedError,
    SignInReceipt,
)
from witness.store import WitnessStore

FORBIDDEN_SECRET_KEYS = {
    "access_token",
    "refresh_token",
    "client_secret",
    "password",
    "secret",
    "private_key",
    "api_key",
    "value",
}


def _has_forbidden_key(obj) -> bool:
    if isinstance(obj, dict):
        return any(str(k).lower() in FORBIDDEN_SECRET_KEYS or _has_forbidden_key(v) for k, v in obj.items())
    if isinstance(obj, list):
        return any(_has_forbidden_key(x) for x in obj)
    return False


def test_remote_prime_sign_in_receipt_is_content_free_and_commits_to_3d(tmp_path):
    raw_secret = "work-bearer-secret-xyz-999"
    remote_pub = "ed25519-pub-work-install-01"
    signed_stmt = "sig.header.payload.signature"
    remote_calls = []

    def local_handler(request: httpx.Request):
        if request.url.path == "/v1/credentials/work-prime/releases" and request.method == "POST":
            return httpx.Response(200, json={
                "name": "work-prime",
                "version": 3,
                "value": {"bearer_token": raw_secret, "remote_public_key": remote_pub},
                "receipt_event_id": "$rel-1",
            })
        raise AssertionError(f"Unexpected local request: {request.method} {request.url.path}")

    def remote_handler(request: httpx.Request):
        remote_calls.append((request.method, str(request.url), request.headers.get("authorization")))
        if request.url.path == "/v1/identity" and request.method == "GET":
            assert request.headers["authorization"] == f"Bearer {raw_secret}"
            return httpx.Response(200, json={
                "kind": "outside",
                "being": "work-prime",
                "subject": "role:engineer@work.example",
                "signed_token": signed_stmt,
            })
        raise AssertionError(f"Unexpected remote request: {request.method} {request.url.path}")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(local_handler)) as local_http:
            local_client = ZaumOutsideClient("http://local-zaum", token_supplier=lambda: "local-svid", http=local_http)
            async with RemotePrimeBridge(
                local_client,
                remote_url="https://work.zaum.example/ignored/path",
                credential_name="work-prime",
                remote_transport=httpx.MockTransport(remote_handler),
            ) as bridge:
                receipt = await bridge.sign_in(operation="op-signin-1")
                assert isinstance(receipt, SignInReceipt)
                assert bridge.revoked is False
                payload = receipt.to_3d_payload()
                assert payload["kind"] == "remote_prime_sign_in"
                assert payload["remote_origin"] == "https://work.zaum.example"
                assert payload["credential"] == {"name": "work-prime", "version": 3}
                assert payload["token_sha256"] == hashlib.sha256(raw_secret.encode()).hexdigest()
                assert payload["remote_key_digest"] == hashlib.sha256(remote_pub.encode()).hexdigest()
                assert payload["signed_statement_sha256"] == hashlib.sha256(signed_stmt.encode()).hexdigest()
                assert payload["remote_subject"] == "role:engineer@work.example"
                assert payload["remote_being"] == "work-prime"
                assert raw_secret not in json.dumps(payload)
                assert signed_stmt not in json.dumps(payload)
                assert not _has_forbidden_key(payload)
                return payload

    payload = asyncio.run(run())
    assert len(remote_calls) == 1

    # Verify payload commits cleanly into 3d (WitnessStore) and discloses cleanly
    from witness.disclosure import export_disclosure
    from witness.verify import verify_bundle

    store = WitnessStore(tmp_path / "3d", slots_per_tick=4)
    envelope, overflow = store.commit_tick([payload])
    assert overflow == []
    assert envelope["commit_hash"]
    disclosure = export_disclosure(store, payload["kind"], payload["id"])
    verified = verify_bundle(disclosure)
    assert verified["verified"] is True
    assert disclosure["entry"]["token_sha256"] == payload["token_sha256"]
    assert raw_secret not in json.dumps(disclosure)


def test_remote_prime_send_prompt_enforces_action_gate_and_reports_receipt():
    raw_secret = "work-secret-tok-2"
    gate_decision = "pending"
    action_requests = []
    action_reports = []
    remote_posts = []

    def local_handler(request: httpx.Request):
        if request.url.path == "/v1/outside/action-requests":
            body = json.loads(request.content)
            action_requests.append(body)
            return httpx.Response(200, json={"request_id": "req_rprime_1", "decision": gate_decision})
        if request.url.path == "/v1/credentials/work-prime/releases":
            return httpx.Response(200, json={
                "name": "work-prime",
                "version": 1,
                "value": {"token": raw_secret},
            })
        if request.url.path == "/v1/outside/actions":
            body = json.loads(request.content)
            action_reports.append(body)
            return httpx.Response(200, json={"receipt_event_id": "$rep-1"})
        raise AssertionError(request.url.path)

    def remote_handler(request: httpx.Request):
        if request.url.path == "/v1/dialogue" and request.method == "POST":
            assert request.headers["authorization"] == f"Bearer {raw_secret}"
            remote_posts.append(json.loads(request.content))
            return httpx.Response(200, json={"event_id": "$work-ev-42", "subject": "role:member"})
        raise AssertionError(request.url.path)

    async def run():
        nonlocal gate_decision
        async with httpx.AsyncClient(transport=httpx.MockTransport(local_handler)) as local_http:
            local_client = ZaumOutsideClient("http://local-zaum", token_supplier=lambda: "local-svid", http=local_http)
            async with RemotePrimeBridge(
                local_client,
                remote_url="https://work.zaum.example",
                credential_name="work-prime",
                remote_transport=httpx.MockTransport(remote_handler),
            ) as bridge:
                # Pending gate: remote is NOT called
                res_pending = await bridge.send_prompt(
                    request_event_id="$inside-ev-1",
                    prompt="Summarize Q4 roadmap",
                )
                assert res_pending["status"] == "pending"
                assert remote_posts == []
                assert action_reports == []
                # Prompt content itself is not leaked into action request arguments
                assert "Summarize Q4 roadmap" not in json.dumps(action_requests[0])

                # Allowed gate: remote IS called and content-free receipt IS reported
                gate_decision = "allow"
                res_ok = await bridge.send_prompt(
                    request_event_id="$inside-ev-2",
                    prompt="Summarize Q4 roadmap",
                )
                assert res_ok["status"] == "executed"
                assert res_ok["remote_event_id"] == "$work-ev-42"
                assert len(remote_posts) == 1
                assert remote_posts[0]["body"] == "Summarize Q4 roadmap"
                assert len(action_reports) == 1
                rep_json = json.dumps(action_reports[0])
                assert raw_secret not in rep_json
                assert "Summarize Q4 roadmap" not in rep_json
                assert not _has_forbidden_key(action_reports[0])

    asyncio.run(run())


@pytest.mark.parametrize("status_code", [401, 403])
def test_remote_prime_revocation_fails_closed_without_affecting_local(status_code):
    raw_secret = "revoked-secret-token"
    reports = []

    def local_handler(request: httpx.Request):
        if request.url.path == "/v1/credentials/work-prime/releases":
            return httpx.Response(200, json={
                "name": "work-prime",
                "version": 2,
                "value": {"bearer_token": raw_secret},
            })
        if request.url.path == "/v1/outside/action-requests":
            return httpx.Response(200, json={"request_id": "req_rev_1", "decision": "allow"})
        if request.url.path == "/v1/outside/actions":
            reports.append(json.loads(request.content))
            return httpx.Response(200, json={"receipt_event_id": "$rep-rev"})
        raise AssertionError(request.url.path)

    def remote_handler(request: httpx.Request):
        return httpx.Response(status_code, json={"detail": "revoked"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(local_handler)) as local_http:
            local_client = ZaumOutsideClient("http://local-zaum", token_supplier=lambda: "local-svid", http=local_http)
            async with RemotePrimeBridge(
                local_client,
                remote_url="https://work.zaum.example",
                credential_name="work-prime",
                remote_transport=httpx.MockTransport(remote_handler),
            ) as bridge:
                with pytest.raises(RemotePrimeRevokedError) as exc1:
                    await bridge.sign_in()
                assert exc1.value.status == status_code
                assert exc1.value.remote_origin == "https://work.zaum.example"
                assert raw_secret not in str(exc1.value)
                assert bridge.revoked is True

                with pytest.raises(RemotePrimeRevokedError) as exc2:
                    await bridge.send_prompt(request_event_id="$ev-rev", prompt="Hello remote")
                assert exc2.value.status == status_code
                assert bridge.revoked is True
                assert len(reports) == 1
                assert reports[0]["outcome"]["status"] == "revoked"
                assert reports[0]["outcome"]["http_status"] == status_code
                assert raw_secret not in json.dumps(reports[0])

    asyncio.run(run())


def test_remote_prime_step_handles_revocation_and_rejects_bad_urls():
    with pytest.raises(ValueError):
        RemotePrimeBridge(
            ZaumOutsideClient("http://local-zaum", token_supplier=lambda: "t"),
            remote_url="https://user:secret@work.zaum.example",
            credential_name="work-prime",
        )

    posted_local = []

    def local_handler(request: httpx.Request):
        if request.url.path == "/v1/identity":
            return httpx.Response(200, json={"kind": "outside", "being": "remote-prime"})
        if request.url.path == "/v1/dialogue" and request.method == "GET":
            return httpx.Response(200, json={"inside_id": "@zaum-prime:zaum.local"})
        if request.url.path == "/v1/dialogue/events":
            return httpx.Response(200, json={
                "events": [
                    {
                        "event_id": "$d1",
                        "sender": "@zaum-prime:zaum.local",
                        "content": {"body": json.dumps({"kind": "sign_in"})},
                    },
                ],
                "next_event_id": "$d1",
            })
        if request.url.path == "/v1/credentials/work-prime/releases":
            return httpx.Response(200, json={"name": "work-prime", "version": 1, "value": {"bearer_token": "tok-rev"}})
        if request.url.path == "/v1/dialogue" and request.method == "POST":
            posted_local.append(json.loads(request.content))
            return httpx.Response(200, json={"event_id": "$ack-1"})
        raise AssertionError(request.url.path)

    def remote_handler(request: httpx.Request):
        return httpx.Response(403, json={"detail": "role revoked"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(local_handler)) as local_http:
            local_client = ZaumOutsideClient("http://local-zaum", token_supplier=lambda: "local-svid", http=local_http)
            async with RemotePrimeBridge(
                local_client,
                remote_url="https://work.zaum.example",
                credential_name="work-prime",
                remote_transport=httpx.MockTransport(remote_handler),
                wait_s=0.0,
            ) as bridge:
                res = await bridge.step()
                assert len(res) == 1
                assert res[0]["status"] == "revoked"
                assert res[0]["http_status"] == 403
                assert len(posted_local) == 1
                assert "tok-rev" not in posted_local[0]["body"]

    asyncio.run(run())
