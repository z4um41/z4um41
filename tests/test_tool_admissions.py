"""Specialty tool calls admitted under the side's standing allowance before they run (#96): per-kind limits, an operation
key that makes admission idempotent, one start per admission, and uncertain outcomes kept counted. Disposable
real-role PostgreSQL; no tool or provider is called."""
import asyncio
import json
from decimal import Decimal

from apis.model import allowances as al, tools
from tests.test_model_allowances import Database


class ToolAdmissionTest(Database):
    async def standing(self, limits, side="outside", budget="1"):
        aid = await self.allowance(budget, side=side)
        await self.owner.execute("UPDATE models.allowances SET tool_limits = $2::jsonb WHERE id = $1", aid,
                                 json.dumps(limits))
        return aid

    async def admit(self, operation, kind="web_search", longest_s=10, **kw):
        async with self.pool.acquire() as c:
            return await tools.admit(c, being="skywatch", side=kw.pop("side", "outside"), kind=kind,
                                     longest_s=longest_s, operation=operation, **kw)

    async def call(self, fn, admission, **kw):
        async with self.pool.acquire() as c:
            return await fn(c, being="skywatch", side="outside", admission_id=admission, **kw)

    async def test_a_kind_without_limits_is_refused(self):
        await self.standing({"read_page": {"calls_per_hour": 5, "seconds_per_hour": 60}})
        with self.assertRaisesRegex(al.Refused, "sets no limits for web_search"):
            await self.admit("w1-s1")
        with self.assertRaisesRegex(ValueError, "kind must be one of"):
            await self.admit("w1-s2", kind="launch_rocket")

    async def test_the_same_operation_returns_the_same_admission_and_a_changed_one_is_refused(self):
        await self.standing({"web_search": {"calls_per_hour": 5, "seconds_per_hour": 600}})
        first = await self.admit("w2-s1")
        again = await self.admit("w2-s1")
        self.assertEqual((again["admission"], again["replayed"]), (first["admission"], True))
        with self.assertRaisesRegex(al.Refused, "admitted for a different tool request"):
            await self.admit("w2-s1", longest_s=20)
        with self.assertRaisesRegex(al.Refused, "admitted for a different tool request"):
            await self.admit("w2-s1", kind="read_page")
        self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM models.tool_admissions"), 1)

    async def test_concurrent_retries_of_one_operation_make_one_admission(self):
        await self.standing({"web_search": {"calls_per_hour": 50, "seconds_per_hour": 6000}})
        got = await asyncio.gather(*[self.admit("w3-s1") for _ in range(5)])
        self.assertEqual(len({g["admission"] for g in got}), 1)
        self.assertEqual(sorted(g["replayed"] for g in got), [False, True, True, True, True])

    async def test_an_admission_authorizes_exactly_one_start(self):
        await self.standing({"web_search": {"calls_per_hour": 5, "seconds_per_hour": 600}})
        a = await self.admit("w4-s1")
        started = await self.call(tools.start, a["admission"])
        self.assertEqual(started["state"], "started")
        with self.assertRaisesRegex(al.Refused, "already started"):
            await self.call(tools.start, a["admission"])
        # A retry of the admission returns it, but it is spent: no second execution.
        self.assertEqual((await self.admit("w4-s1"))["state"], "started")
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "not a call of this side"):
                await tools.start(c, being="skywatch", side="inside", admission_id=a["admission"])

    async def test_limits_count_admitted_started_and_uncertain_calls(self):
        await self.standing({"web_search": {"calls_per_hour": 3, "seconds_per_hour": 25}})
        a = await self.admit("w5-s1", longest_s=10)
        b = await self.admit("w5-s2", longest_s=10)
        c = await self.admit("w5-s3", longest_s=10)
        self.assertEqual([a["seconds"], b["seconds"], c["seconds"]], [10.0, 10.0, 5.0])  # the last gets what's left
        with self.assertRaisesRegex(al.Refused, "used its 3 web_search calls"):
            await self.admit("w5-s4")
        await self.call(tools.start, a["admission"])
        await self.call(tools.finish, a["admission"], outcome="known")
        await self.call(tools.start, b["admission"])
        uncertain = await self.call(tools.finish, b["admission"], outcome="uncertain")
        self.assertEqual(uncertain["state"], "uncertain")
        async with self.pool.acquire() as conn:
            standing = await conn.fetchrow("SELECT * FROM models.allowances WHERE side = 'outside'")
            used = await tools.usage(conn, standing, "web_search", await conn.fetchval("SELECT clock_timestamp()"))
        self.assertEqual((used["used_calls"], used["outstanding_calls"]), (3, 1))  # b stays counted until reconciled

    async def test_a_repeated_settlement_returns_the_same_result(self):
        await self.standing({"web_search": {"calls_per_hour": 5, "seconds_per_hour": 600}})
        a = await self.admit("w10-s1")
        await self.call(tools.start, a["admission"])
        first = await self.call(tools.finish, a["admission"], outcome="known")
        again = await self.call(tools.finish, a["admission"], outcome="known")
        self.assertEqual((again["state"], again["replayed"]), ("finished", True))
        self.assertEqual(first["admission"], again["admission"])
        with self.assertRaisesRegex(al.Refused, "already settled as known"):
            await self.call(tools.finish, a["admission"], outcome="uncertain")
        b = await self.admit("w10-s2")
        with self.assertRaisesRegex(al.Refused, "is admitted; it can't be settled"):
            await self.call(tools.finish, b["admission"], outcome="known")  # never started

    async def test_start_rechecks_the_sides_owner_stop_after_admission(self):
        parent = await self.standing({"web_search": {"calls_per_hour": 9, "seconds_per_hour": 900}})
        stopped = await self.admit("w11-s1")
        await al.stop(self.owner, parent, "human", "hold")
        with self.assertRaisesRegex(al.Refused, "stopped by human"):
            await self.call(tools.start, stopped["admission"])
        # The receipt is still recoverable by replaying its operation.
        again = await self.admit("w11-s1")
        self.assertEqual((again["admission"], again["replayed"], again["state"]),
                         (stopped["admission"], True, "admitted"))

    async def test_a_stop_committed_first_wins_the_race_with_start(self):
        parent = await self.standing({"web_search": {"calls_per_hour": 9, "seconds_per_hour": 900}})
        a = await self.admit("w12-s1")
        import asyncpg
        holder = await asyncpg.connect(host=self.sock, user="zaum_models", database=self.db)
        try:
            tx = holder.transaction()
            await tx.start()
            await holder.execute("SELECT 1 FROM models.allowances WHERE id = $1 FOR UPDATE", parent)
            starting = asyncio.ensure_future(self.call(tools.start, a["admission"]))
            await asyncio.sleep(0.2)  # start now waits on the chain lock
            await holder.execute("UPDATE models.allowances SET state = 'stopped', stopped_by = 'human', "
                                 "stop_reason = 'race' WHERE id = $1", parent)
            await tx.commit()
            with self.assertRaisesRegex(al.Refused, "stopped by human: race"):
                await starting
        finally:
            await holder.close()

    async def test_a_settlement_replay_must_match_its_cost(self):
        await self.standing({"web_search": {"calls_per_hour": 5, "seconds_per_hour": 600, "usd_per_call": 0.01}})
        a = await self.admit("w13-s1")
        await self.call(tools.start, a["admission"])
        await self.call(tools.finish, a["admission"], outcome="known", usd=0.005)
        self.assertTrue((await self.call(tools.finish, a["admission"], outcome="known", usd=0.005))["replayed"])
        with self.assertRaisesRegex(al.Refused, "already settled as known at \\$0.005"):
            await self.call(tools.finish, a["admission"], outcome="known", usd=0.007)
        with self.assertRaisesRegex(al.Refused, "already settled"):
            await self.call(tools.finish, a["admission"], outcome="known")  # unknown cost is a different settlement
        b = await self.admit("w13-s2")
        await self.call(tools.start, b["admission"])
        await self.call(tools.finish, b["admission"], outcome="known")  # cost unknown: the bound stays spent
        self.assertTrue((await self.call(tools.finish, b["admission"], outcome="known"))["replayed"])
        with self.assertRaisesRegex(ValueError, "uncertain outcome has no cost"):
            await self.call(tools.finish, b["admission"], outcome="uncertain", usd=0.001)

    async def test_a_priced_kind_reserves_and_settles_usd(self):
        aid = await self.standing({"web_search": {"calls_per_hour": 5, "seconds_per_hour": 600, "usd_per_call": 0.005}})
        a = await self.admit("w6-s1")
        b = await self.admit("w6-s2")
        r = await self.row(aid)
        self.assertEqual(r["reserved_usd"], Decimal("0.010000"))
        await self.call(tools.start, a["admission"])
        await self.call(tools.finish, a["admission"], outcome="known", usd=0.004)
        await self.call(tools.start, b["admission"])
        await self.call(tools.finish, b["admission"], outcome="uncertain")
        r = await self.row(aid)
        self.assertEqual((r["reserved_usd"], r["settled_usd"], r["unknown_usd"]),
                         (0, Decimal("0.004000"), Decimal("0.005000")))

    async def test_an_admission_names_its_work_and_request_and_a_priced_kind_draws_on_the_envelope(self):
        parent = await self.standing({"web_search": {"calls_per_hour": 5, "seconds_per_hour": 600,
                                                     "usd_per_call": 0.5}}, budget="0")
        got = await self.admit("w7-s1", work_ref="work:7", request_ref="ask-1")
        self.assertEqual((got["allowance"], got["work_ref"], got["request_ref"]), (parent, "work:7", "ask-1"))
        row = await self.owner.fetchrow("SELECT work_ref, request_ref, envelope_id FROM models.tool_admissions "
                                        "WHERE id = $1", got["admission"])
        self.assertEqual((row["work_ref"], row["request_ref"]), ("work:7", "ask-1"))
        self.assertIsNotNone(row["envelope_id"])  # its $0.50 bound sits over a $0 allowance: the envelope funds it
        with self.assertRaisesRegex(al.Refused, "admitted for a different tool request"):
            await self.admit("w7-s1", work_ref="work:7", request_ref="ask-2")
        with self.assertRaisesRegex(ValueError, "names the work item"):
            await self.admit("w7-s2", request_ref="ask-1")
        await al.stop(self.owner, parent, "human", "hold")
        with self.assertRaisesRegex(al.Refused, "stopped by human"):
            await self.admit("w7-s3", work_ref="work:7", request_ref="ask-1")

    async def test_governing_shows_each_kinds_limits_and_use(self):
        aid = await self.standing({"web_search": {"calls_per_hour": 5, "seconds_per_hour": 600},
                                   "archive": {"calls_per_hour": 2, "seconds_per_hour": 60}})
        await self.admit("w8-s1")
        async with self.pool.acquire() as c:
            routes = (await al.governing(c, aid))["tool_routes"]
        self.assertEqual(sorted(routes), ["archive", "web_search"])
        self.assertEqual((routes["web_search"]["used_calls"], routes["web_search"]["remaining_calls"],
                          routes["archive"]["remaining_calls"]), (1, 4, 2))


class ToolHandlerTest(Database):
    async def handler(self, name, body, caller=("skywatch", "outside")):
        from types import SimpleNamespace
        from apis.model import app
        raw = json.dumps(body).encode()
        state = SimpleNamespace(pool=self.pool, callers=SimpleNamespace(verify=lambda *a: caller))

        class Request:
            url = SimpleNamespace(path=f"/tools/{name}", query="")
            method, headers = "POST", {}
            app = SimpleNamespace(state=state)

            async def body(self):
                return raw
        response = await getattr(app, f"{name}_tool")(Request())
        return response.status_code, json.loads(response.body)

    async def test_admit_start_finish_through_the_handlers(self):
        aid = await self.allowance("1", side="outside")
        await self.owner.execute("UPDATE models.allowances SET tool_limits = $2::jsonb WHERE id = $1", aid,
                                 json.dumps({"read_page": {"calls_per_hour": 2, "seconds_per_hour": 120}}))
        status, admitted = await self.handler("admit", {"kind": "read_page", "longest_s": 30, "operation": "w9-s1"})
        self.assertEqual((status, admitted["seconds"]), (200, 30.0))
        self.assertEqual((await self.handler("start", {"admission": admitted["admission"]}))[0], 200)
        status, body = await self.handler("start", {"admission": admitted["admission"]})
        self.assertEqual((status, body["refused"]), (402, "allowance"))  # one execution only
        status, body = await self.handler("finish", {"admission": admitted["admission"], "outcome": "known"})
        self.assertEqual((status, body["state"]), (200, "finished"))
        status, body = await self.handler("admit", {"kind": "web_search", "longest_s": 5, "operation": "w9-s2"})
        self.assertEqual((status, body["refused"]), (402, "allowance"))  # no web_search limits set
        status, _ = await self.handler("admit", {"kind": "read_page", "longest_s": 5, "operation": "w9-s3",
                                                 "allowance": "7"})
        self.assertEqual(status, 400)


class ReconcileTest(Database):
    async def uncertain(self, operation="w20-s1", seconds_per_hour=60):
        aid = await self.allowance("1", side="outside")
        await self.owner.execute("UPDATE models.allowances SET tool_limits = $2::jsonb WHERE id = $1", aid,
                                 json.dumps({"web_search": {"calls_per_hour": 9, "seconds_per_hour": seconds_per_hour}}))
        async with self.pool.acquire() as c:
            a = await tools.admit(c, being="skywatch", side="outside", kind="web_search", longest_s=50,
                                  operation=operation)
            await tools.start(c, being="skywatch", side="outside", admission_id=a["admission"])
            await tools.finish(c, being="skywatch", side="outside", admission_id=a["admission"], outcome="uncertain")
        return aid, a["admission"]

    async def test_the_owner_reconciles_an_uncertain_call_and_frees_it(self):
        aid, adm = await self.uncertain(seconds_per_hour=50)
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "used 50.000 of its 50 web_search seconds"):
                await tools.admit(c, being="skywatch", side="outside", kind="web_search", longest_s=50,
                                  operation="w20-s2")
        [seen] = await tools.inspect(self.owner, being="skywatch", side="outside")
        self.assertEqual((seen["admission"], seen["state"]), (adm, "uncertain"))
        receipt = await tools.reconcile(self.owner, being="skywatch", side="outside", admission_id=adm,
                                        resolution="lost", operation="matrix:$c1", actor="@owner:z",
                                        surface="matrix:$c1", reason="the search engine log shows no request")
        self.assertEqual((receipt["resolution"], receipt["replayed"]), ("lost", False))
        again = await tools.reconcile(self.owner, being="skywatch", side="outside", admission_id=adm,
                                      resolution="lost", operation="matrix:$c1", actor="@owner:z",
                                      surface="matrix:$c1", reason="the search engine log shows no request")
        self.assertTrue(again["replayed"])
        self.assertEqual(await tools.inspect(self.owner, being="skywatch", side="outside"), [])
        row = await self.owner.fetchrow("SELECT state, seconds FROM models.tool_admissions WHERE id = $1", adm)
        self.assertEqual((row["state"], row["seconds"]), ("reconciled", Decimal("50.000")))
        with self.assertRaisesRegex(al.Refused, "is reconciled; it has a known outcome already"):
            await tools.reconcile(self.owner, being="skywatch", side="outside", admission_id=adm, resolution="known",
                                  operation="matrix:$c2", actor="@owner:z", surface="matrix:$c2", reason="again")

    async def test_only_owner_tooling_reconciles_and_only_uncertain_calls(self):
        aid, adm = await self.uncertain()
        import asyncpg
        async with self.pool.acquire() as c:  # the API role
            with self.assertRaises(asyncpg.exceptions.InsufficientPrivilegeError):
                await tools.reconcile(c, being="skywatch", side="outside", admission_id=adm, resolution="lost",
                                      operation="forged", actor="x", surface="x", reason="x")
            open_one = await tools.admit(c, being="skywatch", side="outside", kind="web_search", longest_s=5,
                                         operation="w21-s1")
        with self.assertRaisesRegex(al.Refused, "never started; it can only be reconciled as lost"):
            await tools.reconcile(self.owner, being="skywatch", side="outside", admission_id=open_one["admission"],
                                  resolution="known", operation="host:x:1", actor="a", surface="host:x", reason="x")
        cancelled = await tools.reconcile(self.owner, being="skywatch", side="outside",
                                          admission_id=open_one["admission"], resolution="lost", operation="host:x:3",
                                          actor="a", surface="host:x", reason="never ran; cancelling its reservation")
        self.assertEqual(cancelled["resolution"], "lost")
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "already started|is reconciled"):
                await tools.start(c, being="skywatch", side="outside", admission_id=open_one["admission"])
        with self.assertRaisesRegex(ValueError, "lost call has no cost"):
            await tools.reconcile(self.owner, being="skywatch", side="outside", admission_id=adm, resolution="lost",
                                  operation="host:x:2", actor="a", surface="host:x", reason="x", usd=0.01)

    async def test_a_started_call_whose_acknowledgement_was_lost_can_be_reconciled(self):
        aid = await self.allowance("1", side="outside")
        await self.owner.execute("UPDATE models.allowances SET tool_limits = $2::jsonb WHERE id = $1", aid,
                                 json.dumps({"web_search": {"calls_per_hour": 9, "seconds_per_hour": 600,
                                                            "usd_per_call": 0.01}}))
        async with self.pool.acquire() as c:
            a = await tools.admit(c, being="skywatch", side="outside", kind="web_search", longest_s=30,
                                  operation="w22-s1")
            await tools.start(c, being="skywatch", side="outside", admission_id=a["admission"])  # reply then lost
        got = await tools.reconcile(self.owner, being="skywatch", side="outside", admission_id=a["admission"],
                                    resolution="known", usd=0.004, operation="matrix:$k", actor="@owner:z",
                                    surface="matrix:$k", reason="the engine log shows it answered")
        self.assertEqual((got["resolution"], got["usd"]), ("known", Decimal("0.004000")))
        r = await self.row(aid)
        self.assertEqual((r["reserved_usd"], r["settled_usd"]), (0, Decimal("0.004000")))
        async with self.pool.acquire() as c:  # what the runtime reads: the owner's decision, from the server
            seen = await tools.status(c, being="skywatch", side="outside", admission_id=a["admission"])
        self.assertEqual((seen["state"], seen["reconciliation"]["resolution"], seen["reconciliation"]["operation"]),
                         ("reconciled", "known", "matrix:$k"))

    async def test_a_long_wait_before_reconciliation_counts_only_the_reservation(self):
        aid, adm = await self.uncertain(seconds_per_hour=60)
        await self.owner.execute("UPDATE models.tool_admissions SET admitted_at = admitted_at - interval '2 hours', "
                                 "started_at = started_at - interval '2 hours' WHERE id = $1", adm)
        await tools.reconcile(self.owner, being="skywatch", side="outside", admission_id=adm, resolution="lost",
                              operation="host:w:1", actor="a", surface="host:x", reason="checked two hours later")
        async with self.pool.acquire() as c:
            routes = (await al.governing(c, aid))["tool_routes"]
        self.assertEqual((routes["web_search"]["used_seconds"], routes["web_search"]["remaining_seconds"]),
                         ("50.000", "10.000"))

    async def test_a_settlement_after_reconciliation_is_answered_by_it(self):
        aid = await self.allowance("1", side="outside")
        await self.owner.execute("UPDATE models.allowances SET tool_limits = $2::jsonb WHERE id = $1", aid,
                                 json.dumps({"web_search": {"calls_per_hour": 9, "seconds_per_hour": 600}}))
        async with self.pool.acquire() as c:
            a = await tools.admit(c, being="skywatch", side="outside", kind="web_search", longest_s=30,
                                  operation="w23-s1")
            await tools.start(c, being="skywatch", side="outside", admission_id=a["admission"])
        await tools.reconcile(self.owner, being="skywatch", side="outside", admission_id=a["admission"],
                              resolution="lost", operation="host:r:1", actor="a", surface="host:x", reason="checked")
        async with self.pool.acquire() as c:  # the runtime had saved a known outcome and crashed before finishing
            for outcome in ("known", "uncertain"):
                got = await tools.finish(c, being="skywatch", side="outside", admission_id=a["admission"],
                                         outcome=outcome)
                self.assertEqual((got["state"], got["replayed"]), ("reconciled", True))

    async def test_a_changed_reconciliation_under_one_operation_is_refused(self):
        aid, adm = await self.uncertain()
        args = dict(being="skywatch", side="outside", admission_id=adm, operation="review:same", actor="a",
                    surface="host:x", reason="checked")
        await tools.reconcile(self.owner, resolution="lost", **args)
        self.assertTrue((await tools.reconcile(self.owner, resolution="lost", **args))["replayed"])
        for changed in ({"resolution": "known"}, {"reason": "checked again"}, {"actor": "b"}):
            with self.subTest(changed=str(changed)):
                with self.assertRaisesRegex(al.Refused, "already used for a different reconciliation"):
                    await tools.reconcile(self.owner, **{"resolution": "lost", **args, **changed})
