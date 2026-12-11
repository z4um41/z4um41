"""Inside tool grants bound to exact proposals (#97) on real PostgreSQL: migration 011 then 012, real roles.
Proposals authorize nothing; only the owner grants an exact proposal; grants expire and revoke; outsides get none."""
import shutil
import unittest
from pathlib import Path

import asyncpg

from lifecycle import tool_grants as tg
from tests.test_model_allowances import Database as Cluster
from tests import test_owner_work_recovery as recovery

DEF = "d" * 64


@unittest.skipUnless(shutil.which("initdb") and shutil.which("pg_ctl"), "PostgreSQL tools required")
class ToolGrantsTest(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(Cluster.setUpClass.__func__)
    tearDownClass = classmethod(Cluster.tearDownClass.__func__)

    async def asyncSetUp(self):
        await recovery.OwnerWorkRecoveryTest.asyncSetUp(self)
        await self.pg.execute(Path("beings/prime/db/012_tool_grants.sql").read_text())
        self.inside = await asyncpg.connect(host=self.sock, user="prime", database=self.db)

    async def asyncTearDown(self):
        await self.inside.close()
        await recovery.OwnerWorkRecoveryTest.asyncTearDown(self)

    async def propose(self, conn=None, expires_in_s=3600, tool="search_matrix", purpose="read history"):
        return await tg.propose(conn or self.inside, installation="zaum", tool=tool, definition_sha256=DEF,
                                purpose=purpose, expires_in_s=expires_in_s, proposed_by="@prime:z")

    async def test_a_proposal_alone_authorizes_nothing_and_its_id_binds_every_field(self):
        pid = await self.propose()
        self.assertEqual(await self.propose(), pid)  # the same exact proposal again
        self.assertNotEqual(await self.propose(purpose="read more history"), pid)
        self.assertNotEqual(await self.propose(expires_in_s=None), pid)
        self.assertEqual(await tg.active(self.inside, installation="zaum", being="prime"), [])  # nothing is usable from a proposal

    async def test_only_the_owner_grants_an_exact_proposal(self):
        pid = await self.propose()
        with self.assertRaises(asyncpg.exceptions.InsufficientPrivilegeError):
            await self.inside.fetchrow("SELECT * FROM being.owner_grant('zaum', $1, 'op', 'x', 'x', 'x')", pid)
        with self.assertRaises(asyncpg.exceptions.InsufficientPrivilegeError):
            await self.inside.execute("INSERT INTO being.tool_grants (proposal_id, tool, definition_sha256, operation, "
                                      "granted_by, surface, reason) VALUES ($1, 't', $2, 'forged', 'x', 'x', 'x')",
                                      pid, DEF)
        with self.assertRaisesRegex(asyncpg.RaiseError, "there is no proposal"):
            await tg.grant(self.owner, installation="zaum", proposal="e" * 64, operation="matrix:$g0", actor="@owner:z",
                           surface="matrix:$g0", reason="x")
        granted = await tg.grant(self.owner, installation="zaum", proposal=pid, operation="matrix:$g1", actor="@owner:z",
                                 surface="matrix:$g1", reason="baseline")
        replay = await tg.grant(self.owner, installation="zaum", proposal=pid, operation="matrix:$g1", actor="@owner:z",
                                surface="matrix:$g1", reason="baseline")
        self.assertEqual(replay["id"], granted["id"])
        [active] = await tg.active(self.inside, installation="zaum", being="prime")
        self.assertEqual((active["tool"], active["definition_sha256"], active["grant_id"]),
                         ("search_matrix", DEF, granted["id"]))

    async def test_outside_tools_and_outside_roles_are_refused(self):
        with self.assertRaisesRegex(asyncpg.RaiseError, "only inside tools"):
            await self.owner.fetchval("SELECT being.propose_tool('zaum', 'outside', 'sky_now', $1, 'x', 60, false, "
                                      "'@owner:z')", DEF)
        outside = await asyncpg.connect(host=self.sock, user="prime_outside", database=self.db)
        try:
            with self.assertRaises(asyncpg.exceptions.InsufficientPrivilegeError):
                await outside.fetch("SELECT * FROM being.tool_grants")
            with self.assertRaises(asyncpg.exceptions.InsufficientPrivilegeError):
                await outside.fetchval("SELECT being.propose_tool('zaum', 'inside', 't', $1, 'x', 60, false, 'o')", DEF)
        finally:
            await outside.close()

    async def test_revocation_and_expiry_end_a_grant(self):
        pid = await self.propose()
        g = await tg.grant(self.owner, installation="zaum", proposal=pid, operation="host:a:1", actor="a", surface="host:a", reason="x")
        r = await tg.revoke(self.owner, grant_id=g["id"], operation="host:a:2", actor="a", surface="host:a",
                            reason="no longer needed")
        self.assertIsNotNone(r["revoked_at"])
        self.assertEqual((await tg.revoke(self.owner, grant_id=g["id"], operation="host:a:2", actor="a",
                                          surface="host:a", reason="no longer needed"))["id"], g["id"])
        with self.assertRaisesRegex(asyncpg.RaiseError, "already revoked"):
            await tg.revoke(self.owner, grant_id=g["id"], operation="host:a:3", actor="a", surface="host:a",
                            reason="again")
        with self.assertRaisesRegex(asyncpg.RaiseError, "immutable except for one revocation"):
            await self.pg.execute("UPDATE being.tool_grants SET reason = 'edited'")
        self.assertEqual(await tg.active(self.inside, installation="zaum", being="prime"), [])
        short = await self.propose(expires_in_s=1, purpose="briefly")
        s = await tg.grant(self.owner, installation="zaum", proposal=short, operation="host:a:4", actor="a", surface="host:a", reason="x")
        self.assertEqual([a["grant_id"] for a in await tg.active(self.inside, installation="zaum", being="prime")], [s["id"]])
        await self.pg.execute("ALTER TABLE being.tool_grants DISABLE TRIGGER tool_grant_change; "
                              "UPDATE being.tool_grants SET expires_at = clock_timestamp() - interval '1 s' "
                              "WHERE id = $1; ALTER TABLE being.tool_grants ENABLE TRIGGER tool_grant_change"
                              .replace("$1", str(s["id"])))
        self.assertEqual(await tg.active(self.inside, installation="zaum", being="prime"), [])  # expired: no longer usable
        forever = await self.propose(expires_in_s=None, purpose="baseline")
        f = await tg.grant(self.owner, installation="zaum", proposal=forever, operation="host:a:5", actor="a", surface="host:a", reason="x")
        self.assertIsNone(f["expires_at"])  # only because the proposal asked for no expiry, explicitly

    async def test_a_grant_carries_the_runtimes_exact_definition_digest(self):
        from inside.extensions import definition_sha256
        definition = {"type": "function", "function": {"name": "search_matrix", "description": "Search ü history.",
                                                       "parameters": {"type": "object", "properties": {}}}}
        digest = definition_sha256(definition)
        pid = await tg.propose(self.inside, installation="zaum", tool="search_matrix", definition_sha256=digest,
                               purpose="read history", expires_in_s=3600, proposed_by="@prime:z")
        await tg.grant(self.owner, installation="zaum", proposal=pid, operation="host:d:1", actor="a", surface="host:a", reason="x")
        [active] = await tg.active(self.inside, installation="zaum", being="prime")
        self.assertEqual(active["definition_sha256"], digest)
        changed = {**definition, "function": {**definition["function"], "description": "Search all history."}}
        self.assertNotEqual(definition_sha256(changed), active["definition_sha256"])  # a changed tool isn't granted

    async def test_a_proposal_for_another_installation_is_never_usable_here(self):
        foreign = await tg.propose(self.inside, installation="somebody-elses-zaum", tool="search_matrix",
                                   definition_sha256=DEF, purpose="x", expires_in_s=60, proposed_by="@prime:z")
        with self.assertRaisesRegex(asyncpg.RaiseError, "is for installation somebody-elses-zaum, not zaum"):
            await tg.grant(self.owner, installation="zaum", proposal=foreign, operation="matrix:$g",
                           actor="@owner:z", surface="matrix:$g", reason="looks fine")
        # Even a grant row written behind the functions' back for a foreign proposal is not active here.
        await self.pg.execute("INSERT INTO being.tool_grants (proposal_id, tool, definition_sha256, operation, granted_by, "
                              "surface, reason) VALUES ($1, 'search_matrix', $2, 'smuggled', 'x', 'x', 'x')", foreign, DEF)
        self.assertEqual(await tg.active(self.inside, installation="zaum", being="prime"), [])

    async def test_concurrent_retries_of_one_grant_operation_return_one_receipt(self):
        import asyncio
        pid = await self.propose()
        other = await self.propose(purpose="something else")
        conns = [await asyncpg.connect(host=self.sock, user="prime_owner", database=self.db) for _ in range(4)]
        try:
            got = await asyncio.gather(*[tg.grant(c, installation="zaum", proposal=pid, operation="matrix:$same",
                                                  actor="@owner:z", surface="matrix:$same", reason="x") for c in conns])
        finally:
            for c in conns:
                await c.close()
        self.assertEqual(len({g["id"] for g in got}), 1)
        self.assertEqual(len({g["expires_at"] for g in got}), 1)  # a replay never extends expiry
        self.assertEqual(await self.pg.fetchval("SELECT count(*) FROM being.tool_grants"), 1)
        with self.assertRaisesRegex(asyncpg.RaiseError, "already used for another grant"):
            await tg.grant(self.owner, installation="zaum", proposal=other, operation="matrix:$same",
                           actor="@owner:z", surface="matrix:$same", reason="x")


if __name__ == "__main__":
    unittest.main()
