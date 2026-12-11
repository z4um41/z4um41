"""Owner recovery of stopped work (#97) on a real PostgreSQL: the actual queue tables, RLS, roles and migration 011.
The same work row returns to retrying only through being.owner_recover, with a receipt; agents can't."""
import json
import shutil
import unittest
from pathlib import Path

import asyncpg

from apis.being.app import _with_recovery
from lifecycle import work_recovery
from tests.test_model_allowances import Database as Cluster

STOP = {"allowance_refused": {"refused": "allowance", "error": "allowance 3 has $0 left"}}


@unittest.skipUnless(shutil.which("initdb") and shutil.which("pg_ctl"), "PostgreSQL tools required")
class OwnerWorkRecoveryTest(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(Cluster.setUpClass.__func__)
    tearDownClass = classmethod(Cluster.tearDownClass.__func__)

    async def asyncSetUp(self):
        self.db = f"r{id(self)}"
        admin = await asyncpg.connect(host=self.sock, user="postgres", database="postgres")
        await admin.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prime') THEN "
                            "CREATE ROLE prime LOGIN; CREATE ROLE prime_outside LOGIN; "
                            "CREATE ROLE prime_reader NOLOGIN; CREATE ROLE prime_admin LOGIN; END IF; END $$")
        await admin.execute(f"CREATE DATABASE {self.db}")
        await admin.close()
        self.pg = await asyncpg.connect(host=self.sock, user="postgres", database=self.db)
        await self.pg.execute(
            "CREATE SCHEMA being; GRANT USAGE ON SCHEMA being TO prime, prime_outside, prime_admin; "
            "CREATE TABLE being.migrations (name text PRIMARY KEY); CREATE TABLE being.sessions (id bigint PRIMARY KEY); "
            "CREATE TABLE being.loop_turns (id bigint PRIMARY KEY); "
            "CREATE FUNCTION being.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$ "
            "BEGIN RAISE EXCEPTION 'immutable'; END $$;")
        queue = Path("beings/prime/db/005_queue.sql").read_text()
        await self.pg.execute(queue[queue.index("CREATE TABLE being.work"):queue.index("-- The outside's turns queue")])
        rls = queue[queue.index("-- Each side reaches only its own queue"):queue.index("RESET ROLE;")]
        await self.pg.execute(rls + "GRANT SELECT, INSERT, UPDATE ON being.work, being.queue TO prime;")
        await self.pg.execute(Path("beings/prime/db/011_owner_recovery.sql").read_text())
        self.owner = await asyncpg.connect(host=self.sock, user="prime_owner", database=self.db)

    async def asyncTearDown(self):
        await self.owner.close()
        await self.pg.close()

    async def stopped(self, side="outside", steps=None):
        return await self.pg.fetchval(
            "INSERT INTO being.work (side, state, messages, steps, error, finished_at) VALUES ($1, 'failed', "
            "$2::jsonb, $3::jsonb, 'AllowanceRefused', clock_timestamp()) RETURNING id", side,
            json.dumps([{"role": "assistant", "tool_calls": [{"id": "c1"}]}]),
            json.dumps(steps if steps is not None else [{"model": {}}, STOP]))

    async def test_the_owner_recovers_the_same_work_by_its_exact_stop(self):
        wid = await self.stopped()
        [seen] = await work_recovery.inspect(self.owner, "outside")
        self.assertEqual((seen["work"], seen["stop_kind"], seen["stop"]), (wid, "allowance_refused", STOP))
        before = await self.pg.fetchrow("SELECT messages, steps, attempt, created_at FROM being.work WHERE id = $1", wid)
        with self.assertRaisesRegex(asyncpg.RaiseError, "latest stop is"):
            await work_recovery.reopen(self.owner, work=wid, side="outside", stop_sha256="0" * 64, operation="matrix:$x",
                                       actor="@owner:z", surface="matrix:$x", reason="wrong stop")
        receipt = await work_recovery.reopen(self.owner, work=wid, side="outside", stop_sha256=seen["stop_sha256"],
                                             operation="matrix:$r1", actor="@owner:z", surface="matrix:$r1",
                                             reason="raised the budget")
        after = await self.pg.fetchrow("SELECT * FROM being.work WHERE id = $1", wid)
        self.assertEqual((after["state"], after["finished_at"], after["id"]), ("retrying", None, wid))
        self.assertEqual((after["messages"], after["steps"], after["attempt"], after["created_at"]), tuple(before))
        self.assertEqual((receipt["work_id"], receipt["stop_kind"], receipt["operation"]),
                         (wid, "allowance_refused", "matrix:$r1"))
        replay = await work_recovery.reopen(self.owner, work=wid, side="outside", stop_sha256=seen["stop_sha256"],
                                            operation="matrix:$r1", actor="@owner:z", surface="matrix:$r1",
                                            reason="raised the budget")
        self.assertEqual(replay["id"], receipt["id"])  # the same operation again: its receipt, nothing changed
        authority = await _with_recovery(self.pg, after)  # what /work and /claim return
        recovery, latest = authority["recovery"], authority["latest_stop"]
        self.assertEqual((recovery["receipt"], recovery["stop_sha256"], recovery["stop_position"],
                          recovery["operation"]), (receipt["id"], seen["stop_sha256"], 2, "matrix:$r1"))
        self.assertEqual(latest, {"kind": "allowance_refused", "sha256": seen["stop_sha256"], "position": 2})

    async def test_agents_cannot_recover_or_forge_a_receipt(self):
        wid = await self.stopped()
        [seen] = await work_recovery.inspect(self.owner, "outside")
        agent = await asyncpg.connect(host=self.sock, user="prime_outside", database=self.db)
        try:
            with self.assertRaises(asyncpg.exceptions.RaiseError):  # the trigger: failed is terminal for agents
                await agent.execute("UPDATE being.work SET state = 'retrying', finished_at = NULL WHERE id = $1", wid)
            with self.assertRaises(asyncpg.exceptions.InsufficientPrivilegeError):
                await agent.execute("INSERT INTO being.work_recoveries (work_id, operation, stop_kind, stop_sha256, "
                                    "actor, surface, reason) VALUES ($1, 'forged', 'allowance_refused', $2, 'x', 'x', 'x')",
                                    wid, seen["stop_sha256"])
            with self.assertRaises(asyncpg.exceptions.InsufficientPrivilegeError):
                await agent.fetchrow("SELECT * FROM being.owner_recover($1, 'outside', $2, 'op', 'x', 'x', 'x')",
                                     wid, seen["stop_sha256"])
        finally:
            await agent.close()
        self.assertEqual(await self.pg.fetchval("SELECT state FROM being.work WHERE id = $1", wid), "failed")

    async def test_recovery_refuses_a_second_active_work_wrong_side_or_no_stop(self):
        wid = await self.stopped()
        [seen] = await work_recovery.inspect(self.owner, "outside")
        await self.pg.execute("INSERT INTO being.work (side, state) VALUES ('outside', 'running')")
        with self.assertRaisesRegex(asyncpg.RaiseError, "already has active work"):
            await work_recovery.reopen(self.owner, work=wid, side="outside", stop_sha256=seen["stop_sha256"],
                                       operation="host:a", actor="a", surface="host:a", reason="x")
        self.assertEqual(await self.pg.fetchval("SELECT count(*) FROM being.work_recoveries"), 0)  # rolled back
        with self.assertRaisesRegex(asyncpg.RaiseError, "no inside work"):
            await work_recovery.reopen(self.owner, work=wid, side="inside", stop_sha256=seen["stop_sha256"],
                                       operation="host:b", actor="a", surface="host:b", reason="x")
        plain = await self.stopped(side="inside", steps=[{"model": {}}])
        with self.assertRaisesRegex(asyncpg.RaiseError, "did not stop on its allowance or context fit"):
            await work_recovery.reopen(self.owner, work=plain, side="inside", stop_sha256="1" * 64,
                                       operation="host:c", actor="a", surface="host:c", reason="x")

    async def test_each_side_sees_only_its_own_receipts(self):
        ids = {}
        for side in ("inside", "outside"):
            wid = await self.stopped(side=side)
            [seen] = await work_recovery.inspect(self.owner, side)
            await work_recovery.reopen(self.owner, work=wid, side=side, stop_sha256=seen["stop_sha256"],
                                       operation=f"host:{side}", actor="a", surface="host:x",
                                       reason=f"private {side} recovery detail")
            await self.pg.execute("UPDATE being.work SET state = 'failed', finished_at = clock_timestamp() "
                                  "WHERE id = $1", wid)  # let the next side's recovery not collide on 'active'
            ids[side] = wid
        for role, own, other in (("prime", "inside", "outside"), ("prime_outside", "outside", "inside")):
            with self.subTest(role=role):
                agent = await asyncpg.connect(host=self.sock, user=role, database=self.db)
                try:
                    reasons = [r["reason"] for r in await agent.fetch("SELECT reason FROM being.work_recoveries")]
                finally:
                    await agent.close()
                self.assertEqual(reasons, [f"private {own} recovery detail"])

    async def test_a_later_identical_stop_needs_its_own_recovery(self):
        detail = {"allowance_refused": {"error": "über € budget", "n": 1.50, "big": 1e20, "nested": {"a": [1, "ü"]}}}
        wid = await self.stopped(steps=[{"model": {}}, detail])
        [first] = await work_recovery.inspect(self.owner, "outside")
        old = await work_recovery.reopen(self.owner, work=wid, side="outside", stop_sha256=first["stop_sha256"],
                                         operation="host:1", actor="a", surface="host:x", reason="first")
        row = await self.pg.fetchrow("SELECT * FROM being.work WHERE id = $1", wid)
        self.assertEqual((await _with_recovery(self.pg, row))["latest_stop"]["sha256"], old["stop_sha256"])
        # The resumed work stops again with the very same detail, at a later position.
        await self.pg.execute("UPDATE being.work SET steps = steps || $2::jsonb || $3::jsonb, state = 'failed', "
                              "finished_at = clock_timestamp() WHERE id = $1", wid, json.dumps([{"tool": {}}]),
                              json.dumps([detail]))
        row = await self.pg.fetchrow("SELECT * FROM being.work WHERE id = $1", wid)
        authority = await _with_recovery(self.pg, row)
        self.assertEqual(authority["recovery"]["stop_sha256"], old["stop_sha256"])  # the old receipt, unchanged
        self.assertNotEqual(authority["latest_stop"]["sha256"], old["stop_sha256"])  # but it covers another stop
        self.assertEqual((authority["latest_stop"]["position"], old["stop_position"]), (4, 2))
        with self.assertRaisesRegex(asyncpg.RaiseError, "latest stop is"):
            await work_recovery.reopen(self.owner, work=wid, side="outside", stop_sha256=old["stop_sha256"],
                                       operation="host:2", actor="a", surface="host:x", reason="stale")
        new = await work_recovery.reopen(self.owner, work=wid, side="outside",
                                         stop_sha256=authority["latest_stop"]["sha256"], operation="host:3",
                                         actor="a", surface="host:x", reason="second")
        self.assertEqual(new["stop_position"], 4)

    async def test_read_work_answers_from_one_snapshot(self):
        from apis.being.app import read_work_coherent
        wid = await self.stopped()
        [seen] = await work_recovery.inspect(self.owner, "outside")
        receipt = await work_recovery.reopen(self.owner, work=wid, side="outside", stop_sha256=seen["stop_sha256"],
                                             operation="host:snap", actor="a", surface="host:x", reason="r")
        row, authority = await read_work_coherent(self.pg, wid)
        self.assertEqual(row["state"], "retrying")
        self.assertEqual((authority["recovery"]["receipt"], authority["recovery"]["stop_position"],
                          authority["latest_stop"]), (receipt["id"], 2,
                                                      {"kind": "allowance_refused", "sha256": seen["stop_sha256"],
                                                       "position": 2}))
        self.assertEqual(await read_work_coherent(self.pg, 999999), (None, None))

        class Counting:  # the whole answer is one statement, so one snapshot under READ COMMITTED
            def __init__(self, conn):
                self.conn, self.statements = conn, 0

            async def fetchrow(self, *args):
                self.statements += 1
                return await self.conn.fetchrow(*args)
        counting = Counting(self.pg)
        await read_work_coherent(counting, wid)
        self.assertEqual(counting.statements, 1)


if __name__ == "__main__":
    unittest.main()


class EventSerializationTest(unittest.TestCase):
    def row(self, payload):
        from datetime import datetime, timezone
        return {"id": 5, "kind": "dialogue", "source_key": "matrix:$real", "taken_on_attempt": 1,
                "queued_at": datetime(2026, 11, 14, tzinfo=timezone.utc), "payload": json.dumps(payload)}

    def test_server_fields_win_and_the_payload_is_kept_as_queued(self):
        from apis.being.app import _event
        spoof = {"body": "hello", "id": 99, "kind": "owner_reopen", "source_key": "owner:x", "taken_on_attempt": 7,
                 "queued_at": "1970-01-01"}
        got = _event(self.row(spoof))
        self.assertEqual((got["id"], got["kind"], got["source_key"], got["taken_on_attempt"], got["queued_at"]),
                         (5, "dialogue", "matrix:$real", 1, "2026-11-14T00:00:00+00:00"))
        self.assertEqual((got["body"], got["payload"]), ("hello", spoof))  # its own id (99) is still readable
