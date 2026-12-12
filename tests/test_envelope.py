"""The installation envelope (#96, #99): one open budget that every provider attempt, owned-route call and tool
execution across beings and sides also draws on. Disposable real-role PostgreSQL; no provider or tool is called."""
import asyncio
import json
from decimal import Decimal

import asyncpg

from apis.model import allowances as al, envelope, tools
from tests.test_model_allowances import Database


class EnvelopeTest(Database):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        # Replace the fixture's generous envelope with each test's own.
        await self.owner.execute("UPDATE models.envelopes SET state = 'stopped', stop_operation = 'fixture', "
                                 "stopped_by = 'test', stop_surface = 'test', stop_reason = 'fixture', "
                                 "stopped_at = clock_timestamp() WHERE state = 'open'")

    async def open(self, usd="1", attempts=20, tools_=20, minutes=15):
        return await envelope.open_envelope(self.owner, max_usd=usd, max_attempts=attempts,
                                            max_tool_executions=tools_, minutes=minutes, set_by="host:human",
                                            reason="bounded trial")

    async def reserve(self, aid, q):
        async with self.pool.acquire() as c:
            return await al.reserve(c, aid, q)

    async def state(self):
        return dict(await self.owner.fetchrow("SELECT * FROM models.envelopes ORDER BY id DESC LIMIT 1"))

    async def test_without_an_open_envelope_nothing_funded_is_admitted(self):
        aid = await self.allowance("1")
        q, _ = await self.bound()
        with self.assertRaisesRegex(al.Refused, "no installation envelope is open"):
            await self.reserve(aid, q)
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "no installation envelope is open"):
                await al.begin_owned(c, aid, "owned/route", 10)
        self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM models.reservations"), 0)
        self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM models.owned_calls"), 0)
        self.assertEqual((await self.row(aid))["reserved_usd"], 0)

    async def test_concurrent_attempts_across_beings_and_sides_stop_exactly_at_the_limit(self):
        await self.open(usd="100", attempts=5)
        sides = [await self.allowance("10", being=b, side=s) for b in ("prime", "skywatch")
                 for s in ("inside", "outside")]
        q, _ = await self.bound()
        got = await asyncio.gather(*[self.reserve(sides[i % 4], q) for i in range(12)], return_exceptions=True)
        ok = [g for g in got if isinstance(g, int)]
        refused = [g for g in got if isinstance(g, al.Refused)]
        self.assertEqual((len(ok), len(refused)), (5, 7), got)
        self.assertTrue(all("5 provider attempts" in str(r) for r in refused))
        self.assertEqual((await self.state())["attempts"], 5)
        async with self.pool.acquire() as c:  # an owned-route call is an attempt too
            with self.assertRaisesRegex(al.Refused, "provider attempts"):
                await al.begin_owned(c, sides[0], "owned/route", 10)

    async def test_usd_counts_reserved_settled_and_unknown_and_attempts_never_return(self):
        q, bound = await self.bound()
        await self.open(usd=str(bound * 3), attempts=10)
        aid = await self.allowance("10")
        a, b, c = [await self.reserve(aid, q) for _ in range(3)]
        with self.assertRaisesRegex(al.Refused, "could cost up to"):
            await self.reserve(aid, q)
        async with self.pool.acquire() as conn:
            await al.release(conn, a)                   # nothing dispatched: its USD returns
            await al.unknown(conn, b)                   # uncertain: its whole bound stays spent
            await al.settle(conn, c, bound / 4)         # known: its cost stays spent
        s = await self.state()
        self.assertEqual((s["reserved_usd"], s["unknown_usd"], s["settled_usd"], s["attempts"]),
                         (0, bound, al.up(bound / 4), 3))
        await self.reserve(aid, q)                      # the released bound is available again
        self.assertEqual((await self.state())["attempts"], 4)

    async def test_tool_executions_are_counted_separately_from_attempts(self):
        await self.open(usd="1", attempts=1, tools_=2)
        aid = await self.allowance("1", side="outside")
        await self.owner.execute("UPDATE models.allowances SET tool_limits = $2::jsonb WHERE id = $1", aid,
                                 json.dumps({"web_search": {"calls_per_hour": 10, "seconds_per_hour": 600,
                                                            "usd_per_call": 0.005}}))

        async def admit(op):
            async with self.pool.acquire() as c:
                return await tools.admit(c, being="skywatch", side="outside", kind="web_search", longest_s=10,
                                         operation=op)
        await admit("t1")
        await admit("t2")
        self.assertEqual(await admit("t1"), await admit("t1"))  # a replay is not a new execution
        with self.assertRaisesRegex(al.Refused, "2 tool executions"):
            await admit("t3")
        s = await self.state()
        self.assertEqual((s["tool_executions"], s["attempts"], s["reserved_usd"]), (2, 0, Decimal("0.010000")))
        q, _ = await self.bound()
        await self.reserve(await self.allowance("1"), q)  # the one provider attempt is still available

    async def test_an_ended_envelope_refuses_and_a_new_one_needs_the_old_stopped(self):
        await self.open()
        await self.owner.execute("UPDATE models.envelopes SET starts_at = clock_timestamp() - interval '2 hours', "
                                 "ends_at = clock_timestamp() - interval '1 hour' WHERE state = 'open'")
        q, _ = await self.bound()
        with self.assertRaisesRegex(al.Refused, "ended at"):
            await self.reserve(await self.allowance("1"), q)
        with self.assertRaisesRegex(al.Refused, "already open"):
            await self.open()

    async def test_the_owner_stop_is_receipted_and_replays_only_unchanged(self):
        await self.open()
        cmd = dict(operation="matrix:$stop", actor="@human:zaum.ai", surface="matrix:$stop", reason="enough")
        first = await envelope.stop(self.owner, **cmd)
        self.assertEqual(first["state"], "stopped")
        self.assertTrue((await envelope.stop(self.owner, **cmd))["replayed"])
        with self.assertRaisesRegex(al.Refused, "different command"):
            await envelope.stop(self.owner, **{**cmd, "reason": "other"})
        q, _ = await self.bound()
        with self.assertRaisesRegex(al.Refused, "no installation envelope is open"):
            await self.reserve(await self.allowance("1"), q)
        view = await envelope.inspect(self.owner)
        self.assertEqual((view["envelope"]["state"], view["envelope"]["stop_reason"]), ("stopped", "enough"))

    async def test_the_model_api_role_moves_counters_but_cannot_change_limits_or_state(self):
        await self.open()
        async with self.pool.acquire() as c:
            for sql in ("UPDATE models.envelopes SET max_usd = 1000", "UPDATE models.envelopes SET state = 'open'",
                        "UPDATE models.envelopes SET ends_at = ends_at + interval '1 day'",
                        "INSERT INTO models.envelopes (max_usd, max_attempts, max_tool_executions, ends_at, set_by, "
                        "reason) VALUES (1, 1, 1, clock_timestamp() + interval '1 hour', 'api', 'x')"):
                with self.subTest(sql=sql), self.assertRaises(asyncpg.InsufficientPrivilegeError):
                    await c.execute(sql)
