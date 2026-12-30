"""First-pair registration: Matrix accounts, pair room membership, registry rows, and repeat runs."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from urllib.parse import unquote

import httpx
import pytest

from scripts.register_pairs import ACTOR, Matrix, RegistrationError, admin_register_mac, register_pair

SERVER = "zaum.test"
INDEXER = f"@memory:{SERVER}"
SECRET = "shared-registration-secret"  # hygiene: allow


class FakeHomeserver:
    """Enough of Synapse's client and admin APIs to exercise registration."""

    def __init__(self):
        self.users: set[str] = set()
        self.tokens: dict[str, str] = {}
        self.rooms: dict[str, dict[str, str]] = {}
        self.created = 0

    def _actor(self, request: httpx.Request) -> str:
        token = request.headers["authorization"].removeprefix("Bearer ")
        if token == "as-token":
            return request.url.params["user_id"]
        return self.tokens[token]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, body = unquote(request.url.path), json.loads(request.content or b"{}")
        if path == "/_synapse/admin/v1/register":
            if request.method == "GET":
                return httpx.Response(200, json={"nonce": "n1"})
            assert body["mac"] == admin_register_mac(SECRET, "n1", body["username"], body["password"])
            user = f"@{body['username']}:{SERVER}"
            if user in self.users:
                return httpx.Response(400, json={"errcode": "M_USER_IN_USE"})
            self.users.add(user)
            self.tokens["tok-" + body["username"]] = user
            return httpx.Response(200, json={"user_id": user, "access_token": "tok-" + body["username"]})
        actor = self._actor(request)
        if path.endswith("/register"):
            if actor in self.users:
                return httpx.Response(400, json={"errcode": "M_USER_IN_USE"})
            self.users.add(actor)
            return httpx.Response(200, json={"user_id": actor})
        if path.endswith("/account/whoami"):
            return httpx.Response(200, json={"user_id": actor})
        if path.endswith("/joined_rooms"):
            return httpx.Response(200, json={"joined_rooms": [r for r, m in self.rooms.items() if m.get(actor) == "join"]})
        if path.endswith("/createRoom"):
            self.created += 1
            room = f"!room{self.created}:{SERVER}"
            self.rooms[room] = {actor: "join", **{u: "invite" for u in body["invite"]}}
            return httpx.Response(200, json={"room_id": room})
        room = path.split("/rooms/", 1)[1].split("/", 1)[0]
        if path.endswith("/join"):
            if actor not in self.rooms[room]:
                return httpx.Response(403, json={"errcode": "M_FORBIDDEN"})
            self.rooms[room][actor] = "join"
            return httpx.Response(200, json={"room_id": room})
        if path.endswith("/joined_members"):
            return httpx.Response(200, json={"joined": {u: {} for u, m in self.rooms[room].items() if m == "join"}})
        raise AssertionError(f"unexpected Matrix call {request.method} {path}")


class FakeConnection:
    def __init__(self):
        self.beings: dict[str, dict[str, str]] = {}
        self.identities: dict[str, dict[str, str]] = {}

    async def fetchrow(self, sql, being):
        return (self.beings if "api.beings" in sql else self.identities).get(being)

    async def execute(self, sql, *args):
        if "api.beings" in sql:
            being, inside, outside, room, indexer, actor = args
            self.beings[being] = {"inside": inside, "outside": outside, "room": room, "indexer": indexer, "by": actor}
        else:
            issuer, subject, being, actor, _ = args
            self.identities[being] = {"issuer": issuer, "subject": subject, "by": actor}


def run(homeserver, conn, being, tmp_path):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(homeserver)) as http:
            matrix = Matrix(http, "http://synapse.test", "as-token")
            token = await matrix.indexer_token(INDEXER, SECRET, tmp_path / "indexer-matrix-token.json")
            return await register_pair(conn, matrix, being, server=SERVER, indexer=INDEXER, indexer_token=token,
                                       issuer=SERVER, trust_domain=SERVER)
    return asyncio.run(go())


def test_admin_register_mac_matches_synapse_definition():
    expected = hmac.new(b"s", b"n\x00u\x00p\x00notadmin", hashlib.sha1).hexdigest()
    assert admin_register_mac("s", "n", "u", "p") == expected


def test_registers_a_pair_with_exactly_three_members(tmp_path):
    homeserver, conn = FakeHomeserver(), FakeConnection()
    result = run(homeserver, conn, "face", tmp_path)

    inside, outside = f"@zaum-inside-face:{SERVER}", f"@zaum-outside-face:{SERVER}"
    assert result == {"being": "face", "pair": "registered", "room": f"!room1:{SERVER}", "outside_identity": "registered"}
    assert homeserver.rooms[result["room"]] == {outside: "join", inside: "join", INDEXER: "join"}
    assert conn.beings["face"] == {"inside": inside, "outside": outside, "room": result["room"],
                                   "indexer": INDEXER, "by": ACTOR}
    assert conn.identities["face"]["subject"] == f"spiffe://{SERVER}/outside/face"
    saved = json.loads((tmp_path / "indexer-matrix-token.json").read_text())
    assert saved["user_id"] == INDEXER and (tmp_path / "indexer-matrix-token.json").stat().st_mode & 0o777 == 0o600


def test_second_run_changes_nothing(tmp_path):
    homeserver, conn = FakeHomeserver(), FakeConnection()
    first = run(homeserver, conn, "face", tmp_path)
    second = run(homeserver, conn, "face", tmp_path)

    assert second == {**first, "pair": "already registered", "outside_identity": "already registered"}
    assert homeserver.created == 1


def test_run_interrupted_after_room_creation_reuses_the_room(tmp_path):
    homeserver, conn = FakeHomeserver(), FakeConnection()
    run(homeserver, conn, "face", tmp_path)
    conn.beings.clear()  # The room exists in Matrix but the registry row was never written.

    result = run(homeserver, conn, "face", tmp_path)

    assert result["pair"] == "registered" and result["room"] == f"!room1:{SERVER}"
    assert homeserver.created == 1


def test_existing_outside_identity_is_kept_and_reported(tmp_path):
    homeserver, conn = FakeHomeserver(), FakeConnection()
    conn.identities["prime"] = {"issuer": "spiffe://other", "subject": "spiffe://other/outside/prime"}

    result = run(homeserver, conn, "prime", tmp_path)

    assert result["outside_identity"] == "kept existing spiffe://other spiffe://other/outside/prime"
    assert conn.identities["prime"]["issuer"] == "spiffe://other"


def test_registration_with_other_identities_is_refused(tmp_path):
    homeserver, conn = FakeHomeserver(), FakeConnection()
    conn.beings["face"] = {"inside": f"@someone:{SERVER}", "outside": f"@zaum-outside-face:{SERVER}",
                           "room": "!elsewhere:zaum.test", "indexer": INDEXER}
    with pytest.raises(RegistrationError, match="different Matrix identities"):
        run(homeserver, conn, "face", tmp_path)
    assert homeserver.created == 0


def test_extra_member_in_a_registered_room_is_refused(tmp_path):
    homeserver, conn = FakeHomeserver(), FakeConnection()
    result = run(homeserver, conn, "face", tmp_path)
    homeserver.rooms[result["room"]][f"@intruder:{SERVER}"] = "join"

    with pytest.raises(RegistrationError, match="differ from its registration"):
        run(homeserver, conn, "face", tmp_path)


def test_indexer_token_for_another_user_is_refused(tmp_path):
    (tmp_path / "indexer-matrix-token.json").write_text(json.dumps({"user_id": "@other:zaum.test", "access_token": "x"}))
    with pytest.raises(RegistrationError, match="not @memory"):
        run(FakeHomeserver(), FakeConnection(), "face", tmp_path)


def test_register_skips_indexer_token_when_all_beings_already_registered(monkeypatch, tmp_path):
    from scripts import register_pairs

    data_dir = tmp_path / "data"
    creds = data_dir / "credentials"
    creds.mkdir(parents=True)
    (creds / "as-token").write_text("as-token\n", encoding="utf-8")
    # Deliberately omit indexer-matrix-token.json and synapse-reg-secret.
    (data_dir / "zaum-api-config.json").write_text(
        json.dumps(
            {
                "homeserver": f"http://{SERVER}",
                "dialogue": {"timeout_s": 5},
                "outside_identity": {"issuer": "zaum.test", "trust_domain": "zaum.test"},
            }
        ),
        encoding="utf-8",
    )
    (data_dir / "installation.json").write_text(
        json.dumps({"memory": {"matrix_id": INDEXER}}),
        encoding="utf-8",
    )

    homeserver = FakeHomeserver()
    conn = FakeConnection()
    run(homeserver, conn, "face", tmp_path / "seed")

    async def _fetch(query, beings):
        return [{"being": b} for b in beings if b in conn.beings]

    async def _execute(query, *args):
        return "OK"

    conn.fetch = _fetch
    conn.execute = _execute
    conn.close = lambda: asyncio.sleep(0)

    async def _fake_connect(dsn):
        return conn

    real_client = httpx.AsyncClient
    monkeypatch.setattr(register_pairs.asyncpg, "connect", _fake_connect)
    monkeypatch.setattr(register_pairs.httpx, "AsyncClient", lambda **_: real_client(transport=httpx.MockTransport(homeserver)))

    out = asyncio.run(register_pairs.register(data_dir, ["face"], dsn="postgresql://test"))
    assert out[0]["pair"] == "already registered"
