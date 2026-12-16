"""End to end for 3d, the witness: OTS replay to a merkle root, concurrent commits, the daemon as writer, disclosure."""
from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import httpx
import pytest
from fastapi.testclient import TestClient

import witness.store as store_module
from api.app import create_app
from api.auth import Principal
from api.soma import SomaStore
from rehearsal.cluster import Cluster
from tests.test_zaum_api import AUTH, application, client, problem
from witness import VerificationError, WitnessStore, export_disclosure, verify_bundle
from witness.daemon import tick_once
from witness.device import generate_device_keypair, sign_observation
from witness.digests import keccak256, keccak_sponge_256, ripemd160
from witness.ots import confirm_proof, replay_op_tree, submit_commit, upgrade_pending_proofs
from witness.store import mmr_append

ROOT = Path(__file__).resolve().parents[1]

BTC_TAG = bytes.fromhex("0588960d73d71901")
PENDING_TAG = bytes.fromhex("83dfe30d2ef90c8e")
SHA1, RIPEMD160, SHA256, KECCAK256, REVERSE, HEXLIFY = b"\x02", b"\x03", b"\x08", b"\x67", b"\xf2", b"\xf3"
FORK = b"\xff"
HEIGHT = 912345
BLOCK_HASH = "00000000000000000001" + "ab" * 22
CALENDARS = ("https://cal1.test/digest", "https://cal2.test/digest")


# --- Op-tree construction, independent of the evaluator under test ---

def varint(n: int) -> bytes:
    out = bytearray()
    while n > 0x7F:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def varbytes(data: bytes) -> bytes:
    return varint(len(data)) + data


def append(data: bytes) -> bytes:
    return b"\xf0" + varbytes(data)


def prepend(data: bytes) -> bytes:
    return b"\xf1" + varbytes(data)


def bitcoin(height: int) -> bytes:
    return b"\x00" + BTC_TAG + varbytes(varint(height))


def pending(uri: bytes) -> bytes:
    return b"\x00" + PENDING_TAG + varbytes(varbytes(uri))


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


NONCE = bytes(range(16))
TX_PREFIX, TX_SUFFIX = b"\x01\x00\x00\x00synthetic-tx:", b"\x00\x00\x00\x00"
SIBLING = sha256(b"sibling transaction")


def calendar_commitment(digest: bytes) -> bytes:
    """What a calendar does first: salt the submitted digest with a nonce."""
    return sha256(digest + NONCE)


PENDING_PATH = append(NONCE) + SHA256
# From the commitment into a transaction, double-SHA256 to its ID, then one step up the block's merkle tree.
BLOCK_PATH = prepend(TX_PREFIX) + append(TX_SUFFIX) + SHA256 + SHA256 + append(SIBLING) + SHA256 + SHA256


def block_root(commitment: bytes) -> bytes:
    txid = sha256(sha256(TX_PREFIX + commitment + TX_SUFFIX))
    return sha256(sha256(txid + SIBLING))


def confirmed_proof(op_tree: bytes) -> dict:
    return {
        "calendar": CALENDARS[0],
        "status": "confirmed",
        "ots_b64": base64.b64encode(op_tree).decode("ascii"),
        "btc_block_height": HEIGHT,
        "btc_block_hash": BLOCK_HASH,
    }


def header_for(digest: bytes) -> dict[int, dict]:
    """Header as Bitcoin software prints it: hashes are byte-reversed."""
    return {HEIGHT: {"hash": BLOCK_HASH, "merkle_root": block_root(calendar_commitment(digest))[::-1].hex()}}


# --- Digests and the evaluator ---

@pytest.mark.parametrize("message, expected", [
    (b"", "9c1185a5c5e9fc54612808977ee8f548b2258d31"),
    (b"abc", "8eb208f7e05d987a9b044a8e98c6b087f15a0bfc"),
    (b"message digest", "5d0689ef49d2fae572b881b123a85ffa21595f36"),
    (b"1234567890" * 8, "9b752e45573d4b39f4dbd3323cab82bf63326bfb"),
])
def test_ripemd160_published_vectors(message, expected):
    assert ripemd160(message).hex() == expected


def test_keccak256_published_vectors_and_permutation_against_hashlib():
    assert keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert keccak256(b"abc").hex() == "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"
    # SHA3-256 is the same sponge with a different domain byte, so hashlib checks block boundaries.
    for length in (0, 1, 135, 136, 137, 300):
        message = b"\x5a" * length
        assert keccak_sponge_256(message, 0x06) == hashlib.sha3_256(message).digest()


def test_every_op_replays_in_order():
    digest = sha256(b"start")
    tree = (append(b"tail") + SHA1 + prepend(b"head") + RIPEMD160 + KECCAK256 + REVERSE + HEXLIFY + SHA256
            + bitcoin(HEIGHT))
    expected = hashlib.sha1(digest + b"tail").digest()
    expected = keccak256(ripemd160(b"head" + expected))
    expected = sha256(expected[::-1].hex().encode("ascii"))
    [attestation] = replay_op_tree(tree, digest)
    assert attestation.message == expected
    assert attestation.btc_block_height == HEIGHT
    assert attestation.path + bitcoin(HEIGHT) == tree


def test_forks_evaluate_each_branch_from_the_same_message():
    digest = sha256(b"fork")
    tree = (FORK + append(b"a") + SHA256 + pending(b"https://cal.test")
            + FORK + pending(b"https://other.test")
            + append(b"b") + SHA256 + bitcoin(HEIGHT))
    first, second, third = replay_op_tree(tree, digest)
    assert first.message == sha256(digest + b"a") and first.btc_block_height is None
    assert second.message == digest
    assert third.message == sha256(digest + b"b") and third.btc_block_height == HEIGHT


@pytest.mark.parametrize("tree, reason", [
    (b"", "Truncated"),
    (append(b"x"), "Truncated"),
    (b"\x44" + bitcoin(1), "Unknown OTS operation"),
    (bitcoin(1) + b"\x00", "Trailing"),
    (b"\xf0\x00" + bitcoin(1), "outside"),
    (HEXLIFY * 8 + bitcoin(1), "too long"),
    ((FORK + SHA256) * 300 + bitcoin(1), "too deeply"),
    (SHA256 * 20000 + bitcoin(1), "exceeds"),
], ids=["empty", "no-attestation", "unknown-op", "trailing", "empty-operand", "long-result", "deep-forks", "oversized"])
def test_malformed_op_trees_are_refused(tree, reason):
    with pytest.raises(ValueError, match=reason):
        replay_op_tree(tree, sha256(b"x"))


# --- Confirmation and forgery ---

def test_confirm_proof_replays_to_merkle_root_in_either_byte_order():
    digest = sha256(b"commit")
    proof = confirmed_proof(PENDING_PATH + BLOCK_PATH + bitcoin(HEIGHT))
    root = block_root(calendar_commitment(digest))
    for merkle_root in (root.hex(), root[::-1].hex()):
        header = {"hash": BLOCK_HASH, "merkle_root": merkle_root}
        result = confirm_proof(proof, digest.hex(), btc_header_lookup=lambda h: header)
        assert result["verified_confirmed"] is True and result["op_tree_verified"] is True

    # A header without a root still passes the older height-and-hash check, and the result says so.
    weak = confirm_proof(proof, digest.hex(), btc_header_lookup=lambda h: {"hash": BLOCK_HASH})
    assert weak["verified_confirmed"] is True and weak["op_tree_verified"] is False


def test_forged_proof_with_valid_block_but_wrong_op_tree_is_refused(tmp_path):
    store = WitnessStore(tmp_path / "w", slots_per_tick=4)
    commit, _ = store.commit_tick([{"kind": "note", "id": "n1", "body": {"text": "sealed"}}])
    digest = bytes.fromhex(commit["commit_hash"])
    headers = header_for(digest)
    genuine = PENDING_PATH + BLOCK_PATH + bitcoin(HEIGHT)
    bundle = export_disclosure(store, "note", "n1")

    bundle["ots_proofs"] = [confirmed_proof(genuine)]
    summary = verify_bundle(bundle, btc_headers=headers, require_confirmed=True)
    assert summary["ots_status"] == "confirmed" and summary["ots_op_tree_verified"] is True

    # The same real proof does not transfer to another commit in the same block.
    other = sha256(b"some other commit").hex()
    stolen = confirm_proof(confirmed_proof(genuine), other, btc_header_lookup=headers.get)
    assert stolen["verified_confirmed"] is False
    assert "does not hash" in stolen["verification_error"]

    forgeries = [
        bitcoin(HEIGHT),  # claims the commit hash itself is the merkle root
        append(b"anything") + SHA256 + bitcoin(HEIGHT),
        PENDING_PATH + BLOCK_PATH + bitcoin(HEIGHT - 1),
        PENDING_PATH + pending(b"https://cal.test"),
        b"\x00OTS_PREFIX" + bitcoin(HEIGHT),
    ]
    for forged in forgeries:
        bundle["ots_proofs"] = [confirmed_proof(forged)]
        assert verify_bundle(bundle, btc_headers=headers)["ots_status"] == "pending"
        with pytest.raises(VerificationError, match="confirmation required"):
            verify_bundle(bundle, btc_headers=headers, require_confirmed=True)


def test_flipping_any_byte_of_the_op_tree_breaks_confirmation():
    digest = sha256(b"commit")
    tree = PENDING_PATH + BLOCK_PATH + bitcoin(HEIGHT)
    lookup = header_for(digest).get
    assert confirm_proof(confirmed_proof(tree), digest.hex(), btc_header_lookup=lookup)["verified_confirmed"]
    for i in range(len(tree)):
        mutated = tree[:i] + bytes([tree[i] ^ 1]) + tree[i + 1:]
        result = confirm_proof(confirmed_proof(mutated), digest.hex(), btc_header_lookup=lookup)
        assert result["verified_confirmed"] is False, f"byte {i}"


def test_calendar_submit_upgrade_and_offline_cli_verification(tmp_path):
    store = WitnessStore(tmp_path / "w", slots_per_tick=4)
    commit, _ = store.commit_tick([{"kind": "note", "id": "n1", "body": {"text": "sealed"}}])
    digest = bytes.fromhex(commit["commit_hash"])
    commitment = calendar_commitment(digest)
    headers = header_for(digest)

    def submit(request: httpx.Request) -> httpx.Response:
        assert request.content == digest
        return httpx.Response(200, content=PENDING_PATH + pending(b"https://cal.test"))

    proofs = submit_commit(commit["commit_hash"], CALENDARS, transport=httpx.MockTransport(submit))
    assert all(p["commitment_hex"] == commitment.hex() and "op_tree_error" not in p for p in proofs)
    store.save_ots_proofs(commit["commit_hash"], proofs)

    def upgrade(request: httpx.Request) -> httpx.Response:
        # A calendar's answer starts at the commitment. The second calendar lies about the path.
        assert request.url.path == f"/timestamp/{commitment.hex()}"
        path = BLOCK_PATH if request.url.host == "cal1.test" else append(b"lie") + SHA256
        return httpx.Response(200, content=path + bitcoin(HEIGHT))

    summary = upgrade_pending_proofs(store, transport=httpx.MockTransport(upgrade), btc_headers=headers)
    assert (summary["upgraded"], summary["still_pending"]) == (1, 1)
    honest, liar = store.load_ots_proofs()[commit["commit_hash"]]
    assert base64.b64decode(honest["ots_b64"]) == PENDING_PATH + BLOCK_PATH + bitcoin(HEIGHT)
    assert liar["status"] == "pending" and "does not hash" in liar["last_upgrade_error"]

    bundle_path, headers_path = tmp_path / "bundle.json", tmp_path / "headers.json"
    bundle_path.write_text(json.dumps(export_disclosure(store, "note", "n1")))
    headers_path.write_text(json.dumps(headers))
    ran = subprocess.run(
        [sys.executable, "-m", "witness.verify", str(bundle_path), "--btc-headers", str(headers_path),
         "--require-confirmed"], cwd=ROOT, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout)["ots_op_tree_verified"] is True


# --- Concurrent commits and crashes ---

STRESS = """
import sys
from concurrent.futures import ThreadPoolExecutor
from witness.store import WitnessStore
root, worker = sys.argv[1:]
def run(thread):
    store = WitnessStore(root, slots_per_tick=4)
    for i in range(6):
        commit, _ = store.commit_tick([{"kind": "stress", "id": f"{worker}-{thread}-{i}", "body": {"n": i}}])
        store.save_ots_proofs(commit["commit_hash"], [{"status": "pending"}])
with ThreadPoolExecutor(2) as pool:
    list(pool.map(run, range(2)))
"""


def test_concurrent_processes_and_threads_extend_one_linear_chain(tmp_path):
    root = tmp_path / "w"  # absent, so the workers also race to create the signing key
    workers = [subprocess.Popen([sys.executable, "-c", STRESS, str(root), str(n)], cwd=ROOT,
                                stderr=subprocess.PIPE, text=True) for n in range(4)]
    for worker in workers:
        _, err = worker.communicate(timeout=120)
        assert worker.returncode == 0, err

    total = 4 * 2 * 6
    store = WitnessStore(root, slots_per_tick=4)
    commits = store.list_commits()
    assert [c["commit_body"]["seq"] for c in commits] == list(range(1, total + 1))
    prev, peaks = None, []
    for c in commits:
        assert c["commit_body"]["prev_commit"] == prev
        peaks = mmr_append(peaks, c["commit_body"]["merkle_root"])
        assert c["commit_body"]["mmr_peaks"] == peaks
        prev = c["commit_hash"]
    assert store.head() == prev

    # Every commit object on disk is on the chain, so no writer forked HEAD.
    assert {p.stem for p in store.objects_dir.glob("*.json")} == {c["commit_hash"] for c in commits}
    assert {c["witness_pubkey_pem"] for c in commits} == {store.public_key_pem}
    assert set(store.load_ots_proofs()) == {c["commit_hash"] for c in commits}
    assert list(root.rglob("*.tmp")) == []

    records = store.list_private_records()
    assert len(records) == total
    for r in records:
        assert verify_bundle(export_disclosure(store, r["kind"], r["record_id"]))["verified"] is True


def test_crash_before_head_moves_leaves_the_chain_intact(tmp_path, monkeypatch):
    store = WitnessStore(tmp_path / "w", slots_per_tick=4)
    first, _ = store.commit_tick([{"kind": "note", "id": "a", "body": {}}])
    real_write = store_module.atomic_write

    def crash_on_head(path, data, **kwargs):
        if path.name == "HEAD":
            raise OSError("simulated crash")
        real_write(path, data, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(store_module, "atomic_write", crash_on_head)
        with pytest.raises(OSError, match="simulated crash"):
            store.commit_tick([{"kind": "note", "id": "b", "body": {}}])

    assert store.head() == first["commit_hash"]
    assert store.chained_commit_for("note", "a") == first["commit_hash"]
    assert store.chained_commit_for("note", "b") is None
    # The failed commit released the lock, and the next one continues the chain.
    second, _ = store.commit_tick([{"kind": "note", "id": "b", "body": {}}])
    assert second["commit_body"]["seq"] == 2
    assert store.chained_commit_for("note", "b") == second["commit_hash"]


# --- The daemon as sole writer ---

def observations(count: int, device_id: str = "device-01") -> list[dict]:
    private_key, _ = generate_device_keypair()
    signed, prev = [], None
    for seq in range(1, count + 1):
        signed.append(sign_observation(private_key, {
            "device_id": device_id,
            "seq": seq,
            "prev_device_hash": prev,
            "recorded_at": f"2026-12-12T10:{seq:02d}:00Z",
            "phone_state": {"motion": "walking", "charging": False, "battery_pct": 80.5},
            "coupling_state": {"mode": "in_hand", "p_attached": 0.9, "signals": ["touch"]},
            "person_state": {"status": "observed", "activity": "walking", "location_confidence": 0.9},
            "world_state": {"pressure_hpa": 1013.25},
        }))
        prev = signed[-1]["observation_hash"]
    return signed


class MemoryPool:
    """The three statements a tick runs, over rows held in memory."""

    def __init__(self, signed: list[dict], receipts: list[dict] = ()):
        start = datetime(2026, 12, 12, 11, 0, tzinfo=timezone.utc)
        self.fail_updates = False
        self.receipts = list(receipts)
        self.rows = [{
            "obs_id": i, "observation_hash": s["observation_hash"], "device_pubkey_pem": s["device_pubkey_pem"],
            "device_signature_b64": s["device_signature_b64"], "payload_json": json.dumps(s["observation"]),
            "created_at": start + timedelta(minutes=i), "witness_commit_hash": None,
        } for i, s in enumerate(signed, start=1)]

    @asynccontextmanager
    async def acquire(self):
        yield self

    async def fetch(self, query, after):
        if "api.outside_receipts" in query:
            return [r for r in self.receipts if r["receipt_id"] > after]
        assert "api.soma_observations" in query
        return [r for r in self.rows if r["witness_commit_hash"] is None and r["obs_id"] > after]

    async def execute(self, query, hashes, commits):
        assert query.startswith("UPDATE api.soma_observations")
        if self.fail_updates:
            raise ConnectionError("simulated database outage")
        for observation_hash, commit_hash in zip(hashes, commits, strict=True):
            for row in self.rows:
                if row["observation_hash"] == observation_hash and row["witness_commit_hash"] is None:
                    row["witness_commit_hash"] = commit_hash

    def anchors(self) -> list[str | None]:
        return [r["witness_commit_hash"] for r in self.rows]


def test_daemon_commits_observations_oldest_first_and_writes_back(tmp_path):
    store = WitnessStore(tmp_path / "w", slots_per_tick=4)
    pool = MemoryPool(observations(5), receipts=[{
        "receipt_id": 1, "being": "mail", "kind": "action", "operation_id": "op-1", "payload_json": "{}",
        "matrix_event_id": "$event", "created_at": datetime(2026, 12, 12, 11, 2, 30, tzinfo=timezone.utc),
    }])
    first = asyncio.run(tick_once(pool, store))["commit_hash"]
    assert pool.anchors() == [first, first, first, None, None]  # the receipt arrived third and took a slot
    assert store.chained_commit_for("outside_receipt", "1") == first
    second = asyncio.run(tick_once(pool, store))["commit_hash"]
    assert pool.anchors() == [first, first, first, second, second]
    asyncio.run(tick_once(pool, store))
    assert len(store.list_private_records()) == 6
    assert json.loads((store.root / "cursor.json").read_text()) == {"last_receipt_id": 1, "overflow": []}


def test_daemon_recovers_a_lost_write_back_without_committing_twice(tmp_path):
    store = WitnessStore(tmp_path / "w", slots_per_tick=4)
    pool = MemoryPool(observations(2))
    pool.fail_updates = True
    with pytest.raises(ConnectionError):
        asyncio.run(tick_once(pool, store))
    held_by = store.head()
    assert pool.anchors() == [None, None]

    pool.fail_updates = False
    asyncio.run(tick_once(pool, store))
    assert pool.anchors() == [held_by, held_by]
    assert {r["commit_hash"] for r in store.list_private_records()} == {held_by}


def test_daemon_leaves_an_unverifiable_row_unanchored_and_continues(tmp_path, caplog):
    store = WitnessStore(tmp_path / "w", slots_per_tick=4)
    pool = MemoryPool(observations(3))
    altered = json.loads(pool.rows[0]["payload_json"])
    altered["world_state"]["pressure_hpa"] = 999.0
    pool.rows[0]["payload_json"] = json.dumps(altered)
    commit = asyncio.run(tick_once(pool, store))["commit_hash"]
    assert pool.anchors() == [None, commit, commit]
    assert "obs_id=1 stays unanchored" in caplog.text


@pytest.fixture
def database():
    cluster = Cluster()
    try:
        cluster.models()
        for name in (
            "001_service_role", "005_outside_identity", "006_being_registry", "007_conversation_birth",
            "009_shared_inside_store", "010_child_processes", "016_outside_custody", "017_owner_sovereignty",
            "018_soma_observations",
        ):
            cluster.psql((ROOT / "api/db" / f"{name}.sql").read_text(), database="zaum_models")
        yield cluster
    finally:
        cluster.stop()


def test_api_without_witness_writes_then_daemon_anchors_in_postgres_then_owner_discloses(database, tmp_path):
    store = WitnessStore(tmp_path / "w", slots_per_tick=8)
    dsn = database.dsn("zaum_api", "zaum_models")

    @asynccontextmanager
    async def startup(app):
        async def authenticate(request):
            return Principal("owner", "owner")

        async with asyncpg.create_pool(dsn, min_size=1, max_size=2) as pool:
            app.state.pool = pool
            app.state.witness = store
            app.state.soma = SomaStore(pool, witness=None)
            app.state.origin = "http://testserver"
            app.state.auth = SimpleNamespace(authenticate=authenticate)
            yield

    async def tick():
        async with asyncpg.create_pool(dsn, min_size=1, max_size=1) as pool:
            return await tick_once(pool, store)

    signed = observations(2)
    with TestClient(create_app(startup=startup), client=("127.0.0.1", 50000)) as http:
        ingested = http.post("/v1/soma/observations", json={"observations": signed})
        assert ingested.status_code == 200, ingested.text
        assert ingested.json()["accepted"] == 2 and ingested.json()["witness_commits"] == []
        assert store.head() is None
        assert http.get("/v1/soma/state").json()["anchored_observations"] == 0

        commit = asyncio.run(tick())
        state = http.get("/v1/soma/state").json()
        assert state["anchored_observations"] == 2
        assert state["latest"]["witness_commit_hash"] == commit["commit_hash"]

        disclosed = http.post("/v1/witness/disclose", json={
            "kind": "soma_observation", "record_id": signed[1]["observation_hash"]})
        assert disclosed.status_code == 200, disclosed.text
    summary = verify_bundle(disclosed.json())
    assert summary["device_verified"] is True
    assert summary["attestation"] == {"tier": "device_signed", "attester": "device-01"}


# --- Selective disclosure over HTTP ---

@pytest.fixture
def disclosing(tmp_path):
    store = WitnessStore(tmp_path / "w", slots_per_tick=4)
    store.commit_tick([
        {"kind": "note", "id": "n1", "body": {"text": "first secret"}},
        {"kind": "note", "id": "n/2", "body": {"text": "second secret"}},
        {"kind": "badge", "id": "b1", "body": {"door": "third secret"}},
    ])
    app = application()
    app.state.witness = store
    return app, store


def test_records_route_lists_ids_without_salts_or_bodies(disclosing):
    app, store = disclosing
    with client(app, owner=True) as c:
        result = c.get("/v1/witness/records")
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == {"records": [
        {"kind": "badge", "record_id": "b1", "commit_hash": store.head()},
        {"kind": "note", "record_id": "n/2", "commit_hash": store.head()},
        {"kind": "note", "record_id": "n1", "commit_hash": store.head()},
    ]}
    assert "secret" not in result.text
    for kind, record_id in (("note", "n1"), ("note", "n/2"), ("badge", "b1")):
        assert store.read_private_record(kind, record_id)["salt"] not in result.text


def test_only_the_owner_reaches_witness_routes(disclosing):
    app, _ = disclosing
    body = {"kind": "note", "record_id": "n1"}
    with client(app) as c:
        problem(c.get("/v1/witness/records"), 401)
        problem(c.post("/v1/witness/disclose", json=body), 401)
        problem(c.get("/v1/witness/records", headers=AUTH), 403)
        refused = c.post("/v1/witness/disclose", headers=AUTH, json=body)
        problem(refused, 403)
        assert "secret" not in refused.text
    with client(application(), owner=True) as c:  # no witness configured
        problem(c.get("/v1/witness/records"), 503)
        problem(c.post("/v1/witness/disclose", json=body), 503)


def test_disclose_returns_one_entry_that_verifies_offline(disclosing, tmp_path, capsys):
    app, store = disclosing
    with client(app, owner=True) as c:
        result = c.post("/v1/witness/disclose", json={"kind": "note", "record_id": "n1"})
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    assert "first secret" in result.text
    for hidden in ("second secret", "third secret", store.read_private_record("note", "n/2")["salt"]):
        assert hidden not in result.text
    assert "n1" not in capsys.readouterr().err  # the operational log names no record
    assert verify_bundle(result.json())["entry_id"] == "n1"

    saved = tmp_path / "disclosure.json"
    saved.write_text(result.text, encoding="utf-8")
    ran = subprocess.run([sys.executable, "-m", "witness.verify", str(saved)],
                         cwd=ROOT, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr


def test_disclose_refuses_unknown_colliding_and_malformed_requests(disclosing):
    app, _ = disclosing
    with client(app, owner=True) as c:
        # "n_2" shares a file name with "n/2" but was never committed.
        for record_id in ("missing", "n_2", "../keys/witness.key", "é" * 200):
            problem(c.post("/v1/witness/disclose", json={"kind": "note", "record_id": record_id}), 404)
        for body in ({"kind": "note"}, {"kind": "note", "record_id": ""}, {"kind": "note", "record_id": "a\x00"},
                     {"kind": "note", "record_id": "n1", "attestation": {"tier": "third_party"}}):
            problem(c.post("/v1/witness/disclose", json=body), 422)


def test_disclose_refuses_a_record_altered_on_disk(disclosing):
    app, store = disclosing
    path = store.records_dir / "note__n1.json"
    path.write_text(path.read_text().replace("first secret", "other secret"))
    with client(app, owner=True) as c:
        result = c.post("/v1/witness/disclose", json={"kind": "note", "record_id": "n1"})
    problem(result, 500)
    assert result.json()["type"] == "urn:zaum:problem:witness-verification"
    assert "secret" not in result.text


def test_single_byte_mutations_of_a_disclosed_bundle_fail_offline(disclosing):
    app, _ = disclosing
    with client(app, owner=True) as c:
        bundle = c.post("/v1/witness/disclose", json={"kind": "note", "record_id": "n1"}).json()
    verify_bundle(bundle)

    def refused_at_every_byte(holder_of, key):
        original = holder_of(bundle)[key]
        assert original
        for i, char in enumerate(original):
            mutated = copy.deepcopy(bundle)
            holder_of(mutated)[key] = original[:i] + chr(ord(char) ^ 1) + original[i + 1:]
            with pytest.raises(VerificationError):
                verify_bundle(mutated)

    refused_at_every_byte(lambda b: b, "salt")
    for step in range(len(bundle["tree_path"])):
        refused_at_every_byte(lambda b: b["tree_path"][step], "hash")
        refused_at_every_byte(lambda b: b["tree_path"][step], "side")
    refused_at_every_byte(lambda b: b["attestation"], "tier")

    # A well-formed but different tier is refused too: the witness signed the original.
    raised = copy.deepcopy(bundle)
    raised["attestation"] = {"tier": "third_party", "attester": "someone.example"}
    with pytest.raises(VerificationError, match="Disclosure attestation signature"):
        verify_bundle(raised)
