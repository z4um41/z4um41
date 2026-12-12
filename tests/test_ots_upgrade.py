"""Deterministic offline tests for OpenTimestamps calendar upgrade polling and daemon upgrade ticks."""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timezone

import httpx
import pytest

from witness import VerificationError, WitnessStore, export_disclosure, verify_bundle
from witness.daemon import tick_once, upgrade_tick
from witness.ots import (
    _BTC_ATTESTATION_TAG,
    derive_upgrade_url,
    submit_commit,
    upgrade_pending_proofs,
    upgrade_proof,
)


def _encode_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _make_binary_btc_ots(height: int) -> bytes:
    height_bytes = _encode_varint(height)
    return b"\x00OTS_PREFIX" + _BTC_ATTESTATION_TAG + _encode_varint(len(height_bytes)) + height_bytes


def test_upgrade_proof_404_and_202_remain_pending_never_confirmed():
    proof = {
        "calendar": "https://cal-a.test/digest",
        "status": "pending",
        "commit_hash": "a" * 64,
        "ots_b64": base64.b64encode(b"pending-commitment-bytes").decode("ascii"),
        "btc_block_height": None,
        "btc_block_hash": None,
    }
    expected_url = derive_upgrade_url(proof)
    assert expected_url.startswith("https://cal-a.test/timestamp/")

    for status_code in (404, 202, 503):
        seen_urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_urls.append(str(request.url))
            return httpx.Response(status_code, content=b"pending")

        upgraded = upgrade_proof(proof, transport=httpx.MockTransport(handler))
        assert seen_urls == [expected_url]
        assert upgraded["status"] == "pending"
        assert upgraded["btc_block_height"] is None
        assert upgraded["btc_block_hash"] is None


def test_upgrade_proof_json_and_binary_attestation_and_header_mismatch():
    block_height = 901234
    block_hash = "00000000000000000002f3a1b9c8d7e6f5a4b3c2d1e0f9a8b7c6d5e4f3a2b1c0"
    headers = {block_height: {"hash": block_hash}}

    # Explicit upgrade_url + JSON attestation
    proof_json = {
        "calendar": "https://cal-a.test/digest",
        "upgrade_url": "https://cal-a.test/timestamp/custom-commitment",
        "status": "pending",
        "commit_hash": "b" * 64,
        "ots_b64": base64.b64encode(b"initial").decode("ascii"),
        "btc_block_height": None,
        "btc_block_hash": None,
    }

    def json_ok(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://cal-a.test/timestamp/custom-commitment"
        return httpx.Response(
            200,
            json={
                "btc_block_height": block_height,
                "btc_block_hash": block_hash,
                "ots_b64": base64.b64encode(b"confirmed-ots-payload").decode("ascii"),
            },
        )

    confirmed = upgrade_proof(proof_json, transport=httpx.MockTransport(json_ok), btc_headers=headers)
    assert confirmed["status"] == "confirmed"
    assert confirmed["btc_block_height"] == block_height
    assert confirmed["btc_block_hash"] == block_hash
    assert "upgraded_at" in confirmed

    # Mismatched Bitcoin block header MUST refuse confirmation and stay pending
    bad_headers = {block_height: {"hash": "0" * 64}}
    rejected = upgrade_proof(proof_json, transport=httpx.MockTransport(json_ok), btc_headers=bad_headers)
    assert rejected["status"] == "pending"
    assert rejected["btc_block_height"] is None
    assert rejected["btc_block_hash"] is None

    # Binary OpenTimestamps BitcoinBlockHeaderAttestation payload resolved against btc_headers
    binary_payload = _make_binary_btc_ots(block_height)
    proof_bin = {
        "calendar": "https://cal-b.test/digest",
        "status": "pending",
        "commit_hash": "c" * 64,
        "ots_b64": base64.b64encode(b"raw-pending").decode("ascii"),
        "btc_block_height": None,
        "btc_block_hash": None,
    }

    def binary_ok(request: httpx.Request) -> httpx.Response:
        assert request.url.path.startswith("/timestamp/")
        return httpx.Response(
            200,
            content=binary_payload,
            headers={"Content-Type": "application/vnd.opentimestamps.v1"},
        )

    confirmed_bin = upgrade_proof(proof_bin, transport=httpx.MockTransport(binary_ok), btc_headers=headers)
    assert confirmed_bin["status"] == "confirmed"
    assert confirmed_bin["btc_block_height"] == block_height
    assert confirmed_bin["btc_block_hash"] == block_hash
    assert base64.b64decode(confirmed_bin["ots_b64"]) == binary_payload


def test_upgrade_pending_proofs_persists_and_verifies_bundle_offline(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=4)
    commit, _ = store.commit_tick([{"kind": "note", "id": "n1", "body": {"msg": "sealed"}}])
    commit_hash = commit["commit_hash"]

    submit_transport = httpx.MockTransport(
        lambda r: httpx.Response(200, content=b"pending-" + r.url.host.encode("ascii"))
    )
    proofs = submit_commit(
        commit_hash,
        ("https://cal1.test/digest", "https://cal2.test/digest"),
        transport=submit_transport,
    )
    store.save_ots_proofs(commit_hash, proofs)
    assert commit_hash in store.pending_ots_commits()

    # Before upgrade: require_confirmed must fail
    bundle_before = export_disclosure(store, "note", "n1")
    with pytest.raises(VerificationError, match="pending"):
        verify_bundle(bundle_before, require_confirmed=True)

    # First poll: cal1 returns 404 (still pending), cal2 returns confirmed Bitcoin attestation
    btc_height = 905000
    btc_hash = "00000000000000000001deadbeef00000000000000000000000000000000cafe"
    btc_headers = {btc_height: {"hash": btc_hash}}

    def poll_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cal1.test":
            return httpx.Response(404)
        if request.url.host == "cal2.test":
            return httpx.Response(
                200,
                json={"btc_block_height": btc_height, "btc_block_hash": btc_hash},
            )
        raise AssertionError(f"Unexpected host: {request.url}")

    summary = upgrade_pending_proofs(
        store,
        transport=httpx.MockTransport(poll_handler),
        btc_headers=btc_headers,
    )
    assert summary["checked"] == 2
    assert summary["upgraded"] == 1
    assert summary["still_pending"] == 1
    assert summary["commits_updated"] == [commit_hash]

    # Persisted state reflects cal1 pending, cal2 confirmed
    saved = store.load_ots_proofs()[commit_hash]
    assert saved[0]["status"] == "pending"
    assert saved[1]["status"] == "confirmed"
    assert saved[1]["btc_block_height"] == btc_height

    # Fresh selective disclosure bundle now passes require_confirmed=True offline!
    bundle_after = export_disclosure(store, "note", "n1")
    verified = verify_bundle(bundle_after, btc_headers=btc_headers, require_confirmed=True)
    assert verified["verified"] is True
    assert verified["ots_status"] == "confirmed"


def test_daemon_tick_once_opportunistically_upgrades_without_blocking(tmp_path):
    store = WitnessStore(tmp_path / "daemon_witness", slots_per_tick=4)

    class FakeConn:
        async def fetch(self, query, last_id):
            if last_id == 0:
                return [
                    {
                        "receipt_id": 1,
                        "being": "gmail",
                        "kind": "action",
                        "operation_id": "op-1",
                        "payload_json": '{"ok": true}',
                        "matrix_event_id": "$ev1",
                        "created_at": datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc),
                    }
                ]
            return []

    class FakeAcquire:
        async def __aenter__(self):
            return FakeConn()

        async def __aexit__(self, *args):
            return False

    class FakePool:
        def acquire(self):
            return FakeAcquire()

    btc_height = 906000
    btc_hash = "0000000000000000000112233445566778899aabbccddeeff001122334455667"
    btc_headers = {btc_height: {"hash": btc_hash}}

    # Tick 1: submit pending proofs; upgrade polling returns 202 (still pending)
    def tick1_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/digest":
            return httpx.Response(200, content=b"pending-digest-" + request.url.host.encode("ascii"))
        if request.method == "GET" and request.url.path.startswith("/timestamp/"):
            return httpx.Response(202)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    c1 = asyncio.run(
        tick_once(
            FakePool(),
            store,
            ots_calendars=("https://cal1.test/digest", "https://cal2.test/digest"),
            upgrade_pending=True,
            ots_transport=httpx.MockTransport(tick1_handler),
            btc_headers=btc_headers,
        )
    )
    assert all(p["status"] == "pending" for p in store.load_ots_proofs()[c1["commit_hash"]])

    # Tick 2: upgrade_tick promotes both calendars to confirmed
    def tick2_handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path.startswith("/timestamp/")
        return httpx.Response(200, json={"btc_block_height": btc_height, "btc_block_hash": btc_hash})

    res = asyncio.run(
        upgrade_tick(
            store,
            transport=httpx.MockTransport(tick2_handler),
            btc_headers=btc_headers,
        )
    )
    assert res["upgraded"] == 2
    assert res["still_pending"] == 0
    assert store.pending_ots_commits() == {}

    # Even if upgrade transport raises an exception during tick_once, commit tick still succeeds!
    def broken_upgrade(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, content=b"pending-tick3")
        raise httpx.ConnectError("simulated calendar outage")

    c2 = asyncio.run(
        tick_once(
            FakePool(),
            store,
            ots_calendars=("https://cal1.test/digest", "https://cal2.test/digest"),
            upgrade_pending=True,
            ots_transport=httpx.MockTransport(broken_upgrade),
        )
    )
    assert c2["commit_body"]["seq"] == 2
    assert all(p["status"] == "pending" for p in store.load_ots_proofs()[c2["commit_hash"]])
