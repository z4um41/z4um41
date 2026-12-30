"""Register the first pairs of a new installation: Matrix accounts, pair rooms and registry rows.

`api/birth.py` births a child from a parent's pair room, so it cannot make the first pair.
This script makes the pairs a fresh `docker compose up` needs. It is idempotent: a pair that
is already registered is checked against Matrix and left alone, and a differing one fails.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
from urllib.parse import quote

import asyncpg
import httpx

CLIENT = "/_matrix/client/v3"
ACTOR = "scripts.register_pairs"


class RegistrationError(RuntimeError):
    """A step was refused or found state that differs from what this script records."""


def admin_register_mac(shared_secret: str, nonce: str, username: str, password: str) -> str:
    """HMAC-SHA1 that Synapse's shared-secret registration requires for a non-admin user."""
    message = b"\x00".join(part.encode("utf-8") for part in (nonce, username, password, "notadmin"))
    return hmac.new(shared_secret.encode("utf-8"), message, hashlib.sha1).hexdigest()


class Matrix:
    def __init__(self, http: httpx.AsyncClient, homeserver: str, as_token: str):
        self.http, self.homeserver, self.as_token = http, homeserver.rstrip("/"), as_token

    async def call(self, method, path, *, as_user=None, token=None, body=None, accepted=(200,)):
        params = {"user_id": as_user} if as_user else None
        response = await self.http.request(
            method, self.homeserver + path, params=params, json=body,
            headers={"Authorization": "Bearer " + (token or self.as_token)})
        if response.status_code not in accepted:
            raise RegistrationError(f"Matrix {method} {path} returned HTTP {response.status_code}: {response.text[:200]}")
        value = response.json()
        if not isinstance(value, dict):
            raise RegistrationError(f"Matrix {method} {path} returned a non-object")
        return response.status_code, value

    async def service_account(self, user: str) -> None:
        """Create a user in the application service's namespace, or confirm it exists."""
        status, result = await self.call("POST", CLIENT + "/register", as_user=user, accepted=(200, 400), body={
            "type": "m.login.application_service", "username": user[1:].split(":", 1)[0], "inhibit_login": True})
        if status == 400 and result.get("errcode") != "M_USER_IN_USE":
            raise RegistrationError(f"Matrix refused to register {user}: {result.get('errcode')}")
        _, current = await self.call("GET", CLIENT + "/account/whoami", as_user=user)
        if current.get("user_id") != user:
            raise RegistrationError(f"Matrix returned another identity for {user}")

    async def indexer_token(self, user: str, shared_secret: str, token_path: Path) -> str:
        """Return the indexer's access token, registering the account on first use.

        The indexer's Matrix ID comes from installation.json and is outside the application
        service's namespace, so the service cannot act as it.
        """
        if token_path.is_file():
            saved = json.loads(token_path.read_text(encoding="utf-8"))
            if saved.get("user_id") != user:
                raise RegistrationError(f"{token_path} holds a token for {saved.get('user_id')}, not {user}")
            return saved["access_token"]
        _, nonce = await self.call("GET", "/_synapse/admin/v1/register")
        username, password = user[1:].split(":", 1)[0], secrets.token_urlsafe(48)
        status, result = await self.call("POST", "/_synapse/admin/v1/register", accepted=(200, 400), body={
            "nonce": nonce["nonce"], "username": username, "password": password, "admin": False,
            "mac": admin_register_mac(shared_secret, nonce["nonce"], username, password)})
        if status != 200:
            raise RegistrationError(
                f"Matrix refused to register {user} ({result.get('errcode')}) and {token_path} does not exist. "
                "If the account already exists, restore its token file; this script does not reset it.")
        if result.get("user_id") != user:
            raise RegistrationError(f"Matrix registered {result.get('user_id')} when asked for {user}")
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(json.dumps({"user_id": user, "access_token": result["access_token"]}) + "\n", encoding="utf-8")
        os.chmod(token_path, 0o600)
        return result["access_token"]

    async def pair_room(self, being: str, inside: str, outside: str, indexer: str, indexer_token: str) -> str:
        """Create or find the pair room and end with exactly the three members joined.

        An outside belongs to one room only, so a room it has already joined is its pair room.
        That makes a run that stopped after creating the room safe to repeat.
        """
        _, joined = await self.call("GET", CLIENT + "/joined_rooms", as_user=outside)
        if len(joined["joined_rooms"]) > 1:
            raise RegistrationError(f"{outside} has joined more than one room; nothing was changed")
        if joined["joined_rooms"]:
            room = joined["joined_rooms"][0]
        else:
            _, created = await self.call("POST", CLIENT + "/createRoom", as_user=outside, body={
                "name": "zaum-pair-" + being, "preset": "private_chat",
                "creation_content": {"m.federate": False}, "invite": [inside, indexer]})
            room = created["room_id"]
        target = CLIENT + "/rooms/" + quote(room, safe="")
        await self.call("POST", target + "/join", as_user=inside, body={})
        await self.call("POST", target + "/join", token=indexer_token, body={})
        await self.verify(room, inside, outside, indexer)
        return room

    async def verify(self, room: str, inside: str, outside: str, indexer: str) -> None:
        """The same membership rule `api.dialogue.Dialogue.check` enforces on every send."""
        _, rooms = await self.call("GET", CLIENT + "/joined_rooms", as_user=outside)
        _, members = await self.call("GET", CLIENT + "/rooms/" + quote(room, safe="") + "/joined_members", as_user=outside)
        if set(rooms["joined_rooms"]) != {room} or set(members["joined"]) != {inside, outside, indexer}:
            raise RegistrationError(f"Pair room {room} has members or rooms that differ from its registration")


async def register_pair(conn, matrix: Matrix, being: str, *, server: str, indexer: str, indexer_token: str,
                        issuer: str, trust_domain: str) -> dict[str, str]:
    inside, outside = f"@zaum-inside-{being}:{server}", f"@zaum-outside-{being}:{server}"
    row = await conn.fetchrow("SELECT inside, outside, room, indexer FROM api.beings WHERE being=$1", being)
    if row is not None:
        if (row["inside"], row["outside"], row["indexer"]) != (inside, outside, indexer):
            raise RegistrationError(f"{being} is registered with different Matrix identities; nothing was changed")
        await matrix.verify(row["room"], inside, outside, indexer)
        room, state = row["room"], "already registered"
    else:
        await matrix.service_account(inside)
        await matrix.service_account(outside)
        room = await matrix.pair_room(being, inside, outside, indexer, indexer_token)
        await conn.execute(
            "INSERT INTO api.beings (being,inside,outside,room,indexer,registered_by) VALUES ($1,$2,$3,$4,$5,$6)",
            being, inside, outside, room, indexer, ACTOR)
        state = "registered"
    subject = f"spiffe://{trust_domain}/outside/{being}"
    current = await conn.fetchrow(
        "SELECT issuer, subject FROM api.outside_identities WHERE being=$1 AND revoked_at IS NULL", being)
    if current is None:
        await conn.execute(
            "INSERT INTO api.outside_identities (issuer,subject,being,registered_by,reason) VALUES ($1,$2,$3,$4,$5)",
            issuer, subject, being, ACTOR, "First pair of a new installation")
        identity = "registered"
    elif (current["issuer"], current["subject"]) == (issuer, subject):
        identity = "already registered"
    else:
        # One active identity per being. Report the existing one; never replace it.
        identity = f"kept existing {current['issuer']} {current['subject']}"
    return {"being": being, "pair": state, "room": room, "outside_identity": identity}


async def register(data_dir: Path, beings: list[str], *, dsn: str, homeserver: str | None = None) -> list[dict[str, str]]:
    config = json.loads((data_dir / "zaum-api-config.json").read_text(encoding="utf-8"))
    installation = json.loads((data_dir / "installation.json").read_text(encoding="utf-8"))
    credentials = data_dir / "credentials"
    indexer = installation["memory"]["matrix_id"]
    server = indexer.split(":", 1)[1]
    identity = config["outside_identity"]
    async with httpx.AsyncClient(trust_env=False, timeout=config["dialogue"]["timeout_s"]) as http:
        matrix = Matrix(http, homeserver or config["homeserver"], (credentials / "as-token").read_text(encoding="utf-8").strip())
        conn = await asyncpg.connect(dsn)
        try:
            # One registration run at a time, so two starts cannot create two rooms for a pair.
            await conn.execute("SELECT pg_advisory_lock(hashtext('scripts.register_pairs'))")
            existing = {
                row["being"]
                for row in await conn.fetch(
                    "SELECT being FROM api.beings WHERE being = ANY($1::text[])", beings
                )
            }
            # On an upgraded host where every requested being is already registered, we never
            # need to register or read the indexer token (avoids failing on M_USER_IN_USE).
            token = ""
            if any(being not in existing for being in beings):
                token = await matrix.indexer_token(
                    indexer, (credentials / "synapse-reg-secret").read_text(encoding="utf-8").strip(),
                    credentials / "indexer-matrix-token.json")
            return [await register_pair(conn, matrix, being, server=server, indexer=indexer, indexer_token=token,
                                        issuer=identity["issuer"], trust_domain=identity["trust_domain"])
                    for being in beings]
        finally:
            await conn.close()


def _default_dsn() -> str:
    if dsn := os.environ.get("ZAUM_ADMIN_DSN"):
        return dsn
    host = os.environ.get("ZAUM_POSTGRES_HOST", "postgres")
    port = os.environ.get("ZAUM_POSTGRES_PORT", "5432")
    db = os.environ.get("ZAUM_DB_NAME", "zaum")
    user = os.environ.get("ZAUM_POSTGRES_ADMIN_USER", "postgres")
    return f"postgresql://{user}@{host}:{port}/{db}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--dsn", default=_default_dsn())
    parser.add_argument("beings", nargs="+", help="Beings to register, for example: prime face")
    args = parser.parse_args(argv)
    print(json.dumps(asyncio.run(register(args.data_dir, args.beings, dsn=args.dsn)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
