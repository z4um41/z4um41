"""Funded calls are priced and reserved before dispatch (issue #96), against a disposable local PostgreSQL.

The cluster lives in a temporary directory, listens only on a private Unix socket (TCP off), and is removed
afterwards. It gets the model API's real migrations (001 to 005) and roles; the API side connects as
zaum_model_api, as in production, so missing grants fail here. On a server older than 16 (homehost runs 16), 003's
16-only `WITH INHERIT FALSE, SET TRUE` role option is dropped. No production database, provider or network is
touched: the provider call is stubbed.
"""
import asyncio
import json
import shutil
import subprocess
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from apis.model import allowances as al

REPO = Path(__file__).resolve().parents[1]
INITDB, PG_CTL = shutil.which("initdb"), shutil.which("pg_ctl")
PAYLOAD = {"messages": [{"role": "user", "content": "x" * 3000}], "max_tokens": 1000}
ROUTE = "huggingface/openai/gpt-oss-120b"
FALLBACK = "huggingface/openai/gpt-oss-20b"
OWN = "gpuhost/qwen/qwen3.5-9b"


class FakeProfile:
    """Stands in for context_window.LocalChatWindow: counts 1 token per 4 bytes of messages, refuses options."""

    def __init__(self, route, window):
        self.route, self.window = route, window

    def measure(self, payload):
        if set(payload) - {"messages", "tools", "max_tokens", "temperature", "top_p"}:
            raise ValueError("payload contains options without a verified rendering rule")
        n = len(json.dumps(payload["messages"])) // 4
        return {"route": self.route, "input_tokens": n, "output_tokens": payload["max_tokens"],
                "window_tokens": self.window, "fits": n + payload["max_tokens"] <= self.window, "source": "fake"}


MIGRATIONS = ["001_models.sql", "002_analysis.sql", "003_doctor.sql", "004_call_text.sql", "005_allowances.sql",
              "006_request_allowances.sql", "007_owned_limits.sql", "008_allowance_controls.sql",
              "009_tool_admissions.sql", "010_tool_reconciliations.sql", "011_envelopes.sql",
              "012_service_subject.sql", "013_rehearsals.sql", "014_outside_registry.sql",
              "015_envelope_only_funding.sql"]


@unittest.skipUnless(INITDB and PG_CTL, "PostgreSQL tools (initdb, pg_ctl) are not installed")
class Database(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="zaum-allowances-"))
        data, sock = cls.dir / "data", cls.dir / "sock"
        sock.mkdir()
        subprocess.run([INITDB, "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8"], check=True,
                       capture_output=True)
        subprocess.run([PG_CTL, "-D", str(data), "-l", str(cls.dir / "log"), "-w", "start", "-o",
                        f"-c listen_addresses='' -c unix_socket_directories='{sock}'"], check=True,
                       capture_output=True)
        cls.sock = str(sock)

    @classmethod
    def tearDownClass(cls):
        subprocess.run([PG_CTL, "-D", str(cls.dir / "data"), "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(cls.dir, ignore_errors=True)

    async def asyncSetUp(self):
        import asyncpg
        db = f"t{id(self)}"
        admin = await asyncpg.connect(host=self.sock, user="postgres", database="postgres")
        await admin.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_models') THEN "
                            "CREATE ROLE zaum_models LOGIN; CREATE ROLE zaum_model_api LOGIN; END IF; "
                            "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_memory_service') THEN "
                            "CREATE ROLE zaum_memory_service LOGIN; END IF; END $$")
        await admin.execute(f"CREATE DATABASE {db} OWNER zaum_models")
        await admin.close()
        owner = await asyncpg.connect(host=self.sock, user="zaum_models", database=db)
        await owner.execute("CREATE SCHEMA model_catalog; CREATE SCHEMA history; "
                            "CREATE TABLE model_catalog.model_pricing_compat (id bigint PRIMARY KEY, "
                            "inference_provider text, model_provider text, model text, serving_provider text, "
                            "input_cost_per_1m numeric, output_cost_per_1m numeric, context_length integer, "
                            "last_updated timestamptz, is_active boolean); GRANT USAGE ON SCHEMA model_catalog TO zaum_model_api; "
                            "GRANT SELECT ON model_catalog.model_pricing_compat TO zaum_model_api;")
        # Two serving providers at different prices: the quote must take the higher of each.
        await owner.execute("INSERT INTO model_catalog.model_pricing_compat VALUES "
                            "(1,'huggingface','openai','gpt-oss-120b','a',0.10,0.50,8000,'2026-11-14T00:00Z',true),"
                            "(2,'huggingface','openai','gpt-oss-120b','b',0.20,0.40,4000,'2026-11-14T01:00Z',true),"
                            "(3,'huggingface','x','unpriced','a',NULL,0.40,8000,'2026-11-14T01:00Z',true),"
                            "(4,'huggingface','openai','gpt-oss-20b','a',0.05,0.20,8000,'2026-11-14T01:00Z',true),"
                            "(5,'huggingface','x','tiny','a',0.001,0.001,10,'2026-11-14T01:00Z',true),"
                            "(6,'huggingface','x','unbounded','a',0.10,0.50,8000,'2026-11-14T01:00Z',true),"
                            "(7,'huggingface','x','unbounded','scaleway',0.10,0.50,NULL,'2026-11-14T01:00Z',true),"
                            "(8,'huggingface','openai','pinned-model','baseten',0.10,0.50,128072,"
                            "'2026-11-17T00:00Z',true)")
        for name in MIGRATIONS:
            sql = (REPO / "apis/model/db" / name).read_text()
            if name in ("003_doctor.sql", "014_outside_registry.sql"):  # applied as postgres, as their headers say
                su = await asyncpg.connect(host=self.sock, user="postgres", database=db)
                sql = sql.replace("ON DATABASE zaum_models", f"ON DATABASE {db}")  # each test has its own database
                if su.get_server_version().major < 16:  # homehost runs 16; the role-option clause is 16-only
                    sql = sql.replace(" WITH INHERIT FALSE, SET TRUE", "")
                await su.execute(sql)
                await su.close()
            else:
                await owner.execute(sql)
        # Every funded call needs an open installation envelope; these tests get a generous one, as fixture data.
        # tests/test_envelope.py opens its own tight envelopes.
        await owner.execute("INSERT INTO models.envelopes (max_usd, max_attempts, max_tool_executions, ends_at, "
                            "set_by, reason) VALUES (1000000, 1000000, 1000000, clock_timestamp() + interval '1 day', "
                            "'test', 'fixture')")
        self.owner = owner
        self.pool = await asyncpg.create_pool(host=self.sock, user="zaum_model_api", database=db,
                                              min_size=2, max_size=6)
        self.db = db

    async def asyncTearDown(self):
        await self.pool.close()
        await self.owner.close()

    async def allowance(self, budget, scope="standing", being="skywatch", side="inside", ref=None, parent=None,
                        owned=(100, 36_000)):
        """Set by the owner's tooling (zaum_models), not by the API. A standing allowance in these tests gets
        generous owned-route limits unless a test passes owned=None."""
        calls, seconds = owned if (owned and scope == "standing") else (None, None)
        return await self.owner.fetchval(
            "INSERT INTO models.allowances (being, side, scope, request_ref, parent_id, budget_usd, set_by, reason, "
            "expires_at, lifetime_s, task_sha256, owned_calls_per_hour, owned_seconds_per_hour) "
            "VALUES ($1,$2,$3,$4,$5,$6,'test','fixture', CASE WHEN $3 = 'request' "
            "THEN clock_timestamp() + interval '1 hour' END, CASE WHEN $3 = 'request' THEN 3600 END, "
            "CASE WHEN $3 = 'request' THEN 'fixture' END, $7, $8) RETURNING id",
            being, side, scope, ref, parent, Decimal(budget), calls, seconds)

    async def row(self, aid):
        return dict(await self.owner.fetchrow("SELECT * FROM models.allowances WHERE id = $1", aid))

    async def envelope(self, usd, attempts=1_000_000, tools=1_000_000):
        """Replaces the open envelope with one the test sizes: the only funding limit."""
        await self.owner.execute("UPDATE models.envelopes SET state = 'stopped', stop_operation = 'test-' || id, "
                                 "stopped_by = 'test', stop_surface = 'test', stop_reason = 'resized', "
                                 "stopped_at = clock_timestamp() WHERE state = 'open'")
        return await self.owner.fetchval(
            "INSERT INTO models.envelopes (max_usd, max_attempts, max_tool_executions, ends_at, set_by, reason) "
            "VALUES ($1, $2, $3, clock_timestamp() + interval '1 hour', 'test', 'sized') RETURNING id",
            Decimal(usd), attempts, tools)

    async def bound(self, payload=PAYLOAD, route=ROUTE):
        async with self.pool.acquire() as c:
            q = await al.quote(c, route, payload)
        return q, Decimal(q["bound_usd"])


class AllowancesTest(Database):
    async def test_mock_rehearsal_refuses_funded_limits_and_otherwise_points_at_mock_routes(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("mock_rehearsal", REPO / "tools/mock_rehearsal.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        psql = shutil.which("psql")
        if not psql:
            self.skipTest("psql is not installed")

        def run(direction):
            return subprocess.run([psql, "-X", "-q", "-h", self.sock, "-U", "postgres", "-d", self.db],
                                  input=tool.main([direction, "skywatch"]), text=True, capture_output=True)

        await self.owner.execute(
            "INSERT INTO models.pointers (being, side, kind, route, fallbacks, set_by, reason) VALUES "
            "('skywatch','inside','chat',$1,'{}','test','fixture'),('skywatch','outside','chat',$2,'{}','test','fixture')",
            ROUTE, FALLBACK)
        stop = ("UPDATE models.envelopes SET state = 'stopped', stop_operation = 'test' || id, stopped_by = 'test', "
                "stop_surface = 'test', stop_reason = 'test', stopped_at = clock_timestamp() WHERE state = 'open'")

        async def state():  # every row a refused `on` must leave untouched
            return [[tuple(r) for r in await self.owner.fetch(f"SELECT * FROM models.{t} ORDER BY id")]
                    for t in ("pointers", "allowances", "envelopes")]

        async def refused(message):
            before = await state()
            out = run("on")
            self.assertNotEqual(out.returncode, 0)
            self.assertIn(message, out.stderr)
            self.assertEqual(await state(), before)

        await refused("an envelope is open")  # the fixture's funded envelope
        await self.owner.execute(stop)
        await self.owner.execute(  # an open $0 envelope whose time has run out: never reused
            "INSERT INTO models.envelopes (max_usd, max_attempts, max_tool_executions, starts_at, ends_at, set_by, "
            "reason) VALUES (0, 400, 400, clock_timestamp() - interval '2 hours', clock_timestamp() - interval '1 hour', "
            "'test', 'expired')")
        await refused("an envelope is open")
        await self.owner.execute(stop)
        await self.owner.execute(  # a live $0 envelope with larger caps than the rehearsal asks for
            "INSERT INTO models.envelopes (max_usd, max_attempts, max_tool_executions, ends_at, set_by, reason) "
            "VALUES (0, 400, 400, clock_timestamp() + interval '1 hour', 'test', 'oversized')")
        await refused("an envelope is open")
        await self.owner.execute(stop)
        await self.allowance("5")  # skywatch inside, funded
        await refused("an open allowance of a rehearsal subject has money in it")
        self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM models.allowances"), 1)
        await self.owner.execute("UPDATE models.allowances SET budget_usd = 0")  # $0 but owned limits 100/36000
        await refused("has limits above this rehearsal's")
        await self.owner.execute("UPDATE models.allowances SET owned_calls_per_hour = 20, owned_seconds_per_hour = 900, "
                                 "tool_limits = '{\"embedding\": {\"calls_per_hour\": 900, \"seconds_per_hour\": 90000}}'")
        await refused("has limits above this rehearsal's")
        await self.owner.execute("UPDATE models.allowances SET tool_limits = '{}'")
        out = run("on")
        self.assertEqual(out.returncode, 0, out.stderr)
        routes = dict(await self.owner.fetch("SELECT side, route FROM models.current_pointers "
                                             "WHERE being = 'skywatch' AND kind = 'chat'"))
        self.assertEqual(routes, {"inside": "mock/openai/gpt-oss-120b", "outside": "mock/openai/gpt-oss-120b"})
        self.assertEqual(await self.owner.fetchval(
            "SELECT max_usd FROM models.envelopes WHERE state = 'open'"), 0)
        self.assertEqual(run("off").returncode, 0)
        routes = dict(await self.owner.fetch("SELECT side, route FROM models.current_pointers "
                                             "WHERE being = 'skywatch' AND kind = 'chat'"))
        self.assertEqual(routes, {"inside": ROUTE, "outside": FALLBACK})

    async def test_the_quote_takes_the_highest_price_rows_and_states_its_assumptions(self):
        q, b = await self.bound()
        self.assertEqual((q["input_price_per_1m"], q["output_price_per_1m"], q["price_rows"]), ("0.20", "0.50", [1, 2]))
        self.assertTrue(q["is_estimate"])
        # Largest context window among the serving rows (8000) at the higher price (0.50/1M), whatever is sent.
        self.assertEqual((q["total_tokens_ceiling"], b), (8000, Decimal("0.004")))
        self.assertLess(Decimal(q["estimate_usd"]), b)
        self.assertEqual(q["max_output_tokens"], 1000)
        self.assertTrue(any("input and output together" in a for a in q["assumptions"]))
        self.assertTrue(any("not the invoice" in a for a in q["assumptions"]))

    async def test_a_provider_pinned_route_quotes_only_that_provider_by_base_model(self):
        async with self.pool.acquire() as c:
            q = await al.quote(c, "huggingface/openai/pinned-model:baseten", PAYLOAD)
        self.assertEqual((q["pinned_provider"], q["price_rows"]), ("baseten", [8]))
        self.assertEqual((q["input_price_per_1m"], q["output_price_per_1m"], q["total_tokens_ceiling"]),
                         ("0.10", "0.50", 128072))
        self.assertTrue(any("no router provider fallback" in a for a in q["assumptions"]))

    async def test_a_provider_pin_without_an_exact_active_price_row_is_refused(self):
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "no complete price"):
                await al.quote(c, "huggingface/openai/pinned-model:near-ai", PAYLOAD)

    async def test_the_bound_is_the_context_ceiling_whatever_the_request_and_its_output_claim(self):
        _, plain = await self.bound()
        schema = {"type": "json_schema", "json_schema": {"name": "s", "schema": {"description": "y" * 100_000}}}
        q, huge = await self.bound({**PAYLOAD, "response_format": schema, "max_tokens": 10_000_000})
        self.assertEqual(huge, plain)  # nothing the caller sends can make an attempt cost more than the ceiling
        self.assertGreater(q["input_tokens_estimate"], 25_000)  # the estimate still shows the large request
        # A provider billing every token its window allows, all at the dearer price, still fits the bound.
        self.assertLessEqual(al.usage_cost({"prompt_tokens": 7000, "completion_tokens": 1000}, q), huge)
        self.assertLessEqual(al.usage_cost({"prompt_tokens": 0, "completion_tokens": 8000}, q), huge)

    async def test_a_route_with_any_unbounded_serving_row_is_refused(self):
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "no context length in the catalog for scaleway"):
                await al.quote(c, "huggingface/x/unbounded", PAYLOAD)

    async def test_non_text_input_unpriced_routes_and_missing_max_tokens_are_refused(self):
        image = {"messages": [{"role": "user", "content": [{"type": "text", "text": "look"},
                                                           {"type": "image_url", "image_url": {"url": "x"}}]}],
                 "max_tokens": 10}
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "non-text input"):
                await al.quote(c, ROUTE, image)
            with self.assertRaisesRegex(al.Refused, "no complete price"):
                await al.quote(c, "huggingface/x/unpriced", PAYLOAD)
            with self.assertRaisesRegex(al.Refused, "no complete price"):
                await al.quote(c, "huggingface/x/absent", PAYLOAD)
            with self.assertRaisesRegex(al.Refused, "max_tokens"):
                await al.quote(c, ROUTE, {"messages": PAYLOAD["messages"]})

    async def test_positive_costs_never_round_to_zero_and_small_calls_exhaust_the_envelope(self):
        small = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}
        q, b = await self.bound(small, "huggingface/x/tiny")
        self.assertEqual(b, Decimal("0.000001"))  # 10 tokens at 0.001/1M is far below a micro-dollar: rounded up
        aid = await self.allowance("0")  # a $0 allowance caps nothing
        await self.envelope("0")
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "installation envelope .* could cost up to"):
                await al.reserve(c, aid, q)
            await self.envelope("0.000003")
            for _ in range(3):
                await al.settle(c, await al.reserve(c, aid, q), Decimal("0.0000000001"))
            self.assertEqual((await self.row(aid))["settled_usd"], Decimal("0.000003"))
            with self.assertRaisesRegex(al.Refused, "installation envelope"):
                await al.reserve(c, aid, q)

    async def test_usage_cost_needs_valid_usage(self):
        q, _ = await self.bound()
        self.assertEqual(al.usage_cost({"prompt_tokens": 1000, "completion_tokens": 100}, q), Decimal("0.00025"))
        for bad in (None, {}, {"prompt_tokens": 10}, {"prompt_tokens": -1, "completion_tokens": 1},
                    {"prompt_tokens": 1.5, "completion_tokens": 1}, {"prompt_tokens": True, "completion_tokens": 1}):
            with self.subTest(usage=bad):
                self.assertIsNone(al.usage_cost(bad, q))

    async def test_reserve_then_settle_and_refuse_once_the_envelope_is_exhausted(self):
        q, b = await self.bound()
        aid = await self.allowance("0")
        await self.envelope(b * 2 + Decimal("0.000100"))
        async with self.pool.acquire() as c:
            rid = await al.reserve(c, aid, q)
            self.assertEqual((await self.row(aid))["reserved_usd"], b)  # recorded under the side, over its $0 budget
            await al.settle(c, rid, b / 2)
            r = await self.row(aid)
            self.assertEqual((r["reserved_usd"], r["settled_usd"]), (0, al.up(b / 2)))
            await al.settle(c, await al.reserve(c, aid, q), b)
            with self.assertRaisesRegex(al.Refused, "installation envelope .* could cost up to"):
                await al.reserve(c, aid, q)  # 1.5 bounds spent; the next bound doesn't fit in the rest

    async def test_concurrent_reservations_cannot_both_spend_the_same_remainder(self):
        q, b = await self.bound()
        aid = await self.allowance("0")
        await self.envelope(b * 3)  # room for exactly three

        async def one():
            async with self.pool.acquire() as c:
                try:
                    return await al.reserve(c, aid, q)
                except al.Refused:
                    return None
        got = await asyncio.gather(*[one() for _ in range(6)])
        self.assertEqual(sum(1 for g in got if g is not None), 3)
        self.assertEqual((await self.row(aid))["reserved_usd"], b * 3)

    async def test_a_failed_attempt_stays_counted_as_unknown(self):
        q, b = await self.bound()
        aid = await self.allowance("0.1")
        async with self.pool.acquire() as c:
            await al.unknown(c, await al.reserve(c, aid, q))
            r = await self.row(aid)
            self.assertEqual((r["reserved_usd"], r["unknown_usd"]), (0, b))
            await al.release(c, await al.reserve(c, aid, q))  # never dispatched: given back
            self.assertEqual((await self.row(aid))["unknown_usd"], b)
            rid = await al.reserve(c, aid, q)
            await al.settle(c, rid, Decimal("0.0001"))
            with self.assertRaisesRegex(ValueError, "already"):
                await al.settle(c, rid, Decimal("0.0001"))

    async def test_an_owner_stop_refuses_without_any_call_and_survives_a_new_connection(self):
        aid = await self.allowance("1")
        await al.stop(self.owner, aid, "the human", "runaway audit")  # owner tooling, as zaum_models
        async with self.pool.acquire() as c:  # a restart is a new connection; the stop is durable
            with self.assertRaisesRegex(al.Refused, "stopped by the human: runaway audit"):
                await al.reserve(c, aid, (await self.bound())[0])
            with self.assertRaisesRegex(al.Refused, "stopped by the human"):
                await al.begin_owned(c, aid, OWN, 30)

    async def test_spend_survives_restart_and_repeated_wakes(self):
        q, b = await self.bound()
        aid = await self.allowance("0")
        await self.envelope(b * Decimal("2.5"))
        async with self.pool.acquire() as c:
            await al.settle(c, await al.reserve(c, aid, q), b * Decimal("0.9"))
        await self.pool.close()
        import asyncpg
        self.pool = await asyncpg.create_pool(host=self.sock, user="zaum_model_api", database=self.db,
                                              min_size=1, max_size=2)  # "restart"
        async with self.pool.acquire() as c:
            await al.settle(c, await al.reserve(c, aid, q), b * Decimal("0.9"))
            with self.assertRaisesRegex(al.Refused, "installation envelope"):
                await al.reserve(c, aid, q)

    async def test_resolve_names_the_sides_standing_allowance_and_never_a_default(self):
        standing = await self.allowance("1")
        outside = await self.allowance("1", side="outside")
        await self.allowance("0.1", scope="request", side="outside", ref="work:42", parent=outside)  # a legacy row
        async with self.pool.acquire() as c:
            self.assertEqual(await al.resolve(c, "skywatch", "inside"), standing)
            self.assertEqual(await al.resolve(c, "skywatch", "outside"), outside)
            with self.assertRaisesRegex(al.Refused, "roevweight's inside has no standing allowance"):
                await al.resolve(c, "roevweight", "inside")

    def test_attribution_names_work_and_request_and_refuses_an_incomplete_pair(self):
        self.assertEqual(al.attribution("outside", "work:7", "ask-1"), {"work_ref": "work:7", "request_ref": "ask-1"})
        self.assertEqual(al.attribution("inside", None, None), {"work_ref": None, "request_ref": None})
        self.assertEqual(al.attribution("outside", "maintenance:spool:1", None),
                         {"work_ref": "maintenance:spool:1", "request_ref": None})
        for side, work, request, why in (("inside", "work:7", "ask-1", "only an outside"),
                                         ("outside", None, "ask-1", "names the work item"),
                                         ("outside", "work 7", None, "work_ref must be"),
                                         ("outside", "work:7", "x" * 201, "request_ref must be"),
                                         ("outside", 7, None, "work_ref must be")):
            with self.subTest(side=side, work=work, request=request), self.assertRaisesRegex(ValueError, why):
                al.attribution(side, work, request)

    async def test_an_allowance_budget_never_caps_spending_and_its_owner_stop_still_holds(self):
        q, b = await self.bound()
        standing = await self.allowance(b / 2)  # less than one bound
        legacy = await self.allowance(b / 2, scope="request", ref="work:1", parent=standing)
        async with self.pool.acquire() as c:
            for aid in (standing, standing, legacy):
                await al.settle(c, await al.reserve(c, aid, q), b)
            self.assertEqual((await self.row(standing))["settled_usd"], b * 3)  # 6x its budget, recorded
            governing = await al.governing(c, standing)
            self.assertEqual(governing["funding_limit"], "the open installation envelope only")
            self.assertEqual(governing["chain"][0]["recorded_usd"], str(b * 3))
            self.assertNotIn("effective_remaining_usd", governing)
            await al.stop(self.owner, standing, "human", "test stop")
            with self.assertRaisesRegex(al.Refused, "stopped by human"):
                await al.reserve(c, legacy, q)  # an owner stop on the side covers every row under it
            with self.assertRaisesRegex(al.Refused, "stopped by human"):
                await al.reserve(c, standing, q)

    async def test_a_request_allowance_must_draw_on_its_own_sides_standing_one(self):
        foreign = await self.allowance("1", being="roevweight")
        req = await self.allowance("1", scope="request", ref="work:9", parent=foreign)
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "not its side's standing one"):
                await al.reserve(c, req, (await self.bound())[0])

    async def owned_row(self, aid, *, started_ago_min, reserved, finished_ago_min=None):
        await self.owner.execute(
            "INSERT INTO models.owned_calls (allowance_id, route, started_at, reserved_seconds, finished_at, seconds) "
            "VALUES ($1, $2, clock_timestamp() - make_interval(mins => $3), $4, "
            "CASE WHEN $5::int IS NULL THEN NULL ELSE clock_timestamp() - make_interval(mins => $5::int) END, "
            "CASE WHEN $5::int IS NULL THEN NULL ELSE ($3 - $5::int) * 60 END)",
            aid, OWN, started_ago_min, Decimal(reserved), finished_ago_min)

    async def test_owned_routes_need_owner_set_limits_and_stop_at_them(self):
        unset = await self.allowance("1", being="unset", owned=None)
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "sets no limits for ЗАУМ's own machines"):
                await al.begin_owned(c, unset, OWN, 30)
            aid = await self.allowance("1", owned=(2, 3600))
            first = await al.begin_owned(c, aid, OWN, 30)
            await al.finish_owned(c, first["id"])
            await al.begin_owned(c, aid, OWN, 30)  # in flight: counts at once
            with self.assertRaisesRegex(al.Refused, "used its 2 owned-route calls this hour"):
                await al.begin_owned(c, aid, OWN, 30)
            with self.assertRaisesRegex(ValueError, "already finished"):
                await al.finish_owned(c, first["id"])

    async def test_each_owned_call_reserves_at_most_the_seconds_left(self):
        aid = await self.allowance("1", owned=(100, 10))
        async with self.pool.acquire() as c:
            self.assertEqual((await al.begin_owned(c, aid, OWN, 6))["seconds"], 6.0)
            self.assertEqual((await al.begin_owned(c, aid, OWN, 6))["seconds"], 4.0)  # only 4 left, reserved now
            with self.assertRaisesRegex(al.Refused, "used 10.000 of its 10 owned-route seconds"):
                await al.begin_owned(c, aid, OWN, 6)

    async def test_simultaneous_admissions_share_the_seconds(self):
        aid = await self.allowance("1", owned=(100, 10))

        async def one():
            async with self.pool.acquire() as c:
                try:
                    return (await al.begin_owned(c, aid, OWN, 4))["seconds"]
                except al.Refused:
                    return None
        got = await asyncio.gather(*[one() for _ in range(5)])
        self.assertEqual(sorted(g for g in got if g is not None), [2.0, 4.0, 4.0])
        self.assertEqual(got.count(None), 2)

    async def test_a_call_that_started_before_the_hour_still_counts_its_recent_seconds(self):
        aid = await self.allowance("1", owned=(100, 60))
        await self.owned_row(aid, started_ago_min=61, reserved=3600, finished_ago_min=1)  # ~59 min inside the hour
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "owned-route seconds this hour"):
                await al.begin_owned(c, aid, OWN, 30)

    async def test_an_unfinished_call_keeps_its_reservation_however_old(self):
        aid = await self.allowance("1", owned=(100, 60))
        await self.owned_row(aid, started_ago_min=600, reserved=59.5)  # process lost ten hours ago
        async with self.pool.acquire() as c:
            with self.assertRaisesRegex(al.Refused, "used 59.500 of its 60"):
                await al.begin_owned(c, aid, OWN, 30)
            usage = (await al.governing(c, aid))["owned_routes"]
        self.assertEqual((usage["outstanding_calls"], usage["outstanding_reserved_seconds"], usage["remaining_seconds"]),
                         (1, "59.500", "0.500"))

    async def test_a_request_allowance_is_bounded_by_its_standing_owned_limits_and_stops(self):
        parent = await self.allowance("1", side="outside", owned=(100, 60))
        req = await self.allowance("1", scope="request", side="outside", ref="skywatch-w20-s1", parent=parent)
        async with self.pool.acquire() as c:
            self.assertEqual((await al.begin_owned(c, req, OWN, 45))["seconds"], 45.0)
            self.assertEqual((await al.begin_owned(c, req, OWN, 45))["seconds"], 15.0)
            await al.stop(self.owner, parent, "human", "hold")
            with self.assertRaisesRegex(al.Refused, "stopped by human"):
                await al.begin_owned(c, req, OWN, 45)


class FundedAttemptsTest(Database):
    """The /chat attempt loop and handlers against the same database, with the provider stubbed."""

    def setUp(self):
        self.sent, self.timeouts = [], []
        self.outcomes = {}
        self.caller = ("skywatch", "inside")
        self.profiles = {r: FakeProfile(r, 100_000) for r in (ROUTE, FALLBACK, OWN, "huggingface/x/unpriced")}

    async def fake_call(self, http, keys, route, payload, timeout_s):
        from apis.model.providers import Answer, ProviderError
        self.sent.append(route)
        self.timeouts.append(timeout_s)
        out = self.outcomes[route]
        if isinstance(out, int):
            raise ProviderError(f"provider said {out}", status=out)
        return Answer(route=route, body={"id": "r1", "usage": out,
                                         "choices": [{"message": {"role": "assistant", "content": "ok"},
                                                      "finish_reason": "stop"}]}, latency_ms=1)

    def patched(self):
        from apis.model import app
        return mock.patch.multiple(app, call=self.fake_call), \
            mock.patch.object(app.providers, "chat_hosts", lambda: {"gpuhost": {}})

    def state(self):
        return SimpleNamespace(pool=self.pool, http=None, provider_keys={}, provider_timeout_s=600,
                               fit_profiles=self.profiles, callers=SimpleNamespace(verify=lambda *a: self.caller))

    async def attempts(self, aid, routes):
        from apis.model import app
        a, b = self.patched()
        with a, b:
            return await app._funded_attempts(self.state(), aid, routes, dict(PAYLOAD))

    async def handler(self, name, body):
        """Calls the authenticated handler itself, with the signature check stubbed to skywatch's inside."""
        from apis.model import app
        raw = json.dumps(body).encode()

        class Request:
            url = SimpleNamespace(path=f"/{name.replace('_', '/')}", query="")
            method, headers = "POST", {}
            client = SimpleNamespace(host="127.0.0.1")
            app = SimpleNamespace(state=self.state())

            async def body(self):
                return raw
        a, b = self.patched()
        with a, b:
            response = await getattr(app, name)(Request())
        return response.status_code, json.loads(response.body)

    async def pointer(self, route, fallbacks=(), side="inside"):
        await self.owner.execute("INSERT INTO models.pointers (being, side, route, fallbacks, set_by, reason) "
                                 "VALUES ('skywatch', $3, $1, $2, 'test', 'fixture')", route, list(fallbacks), side)

    async def reservations(self, aid):
        return [dict(r) for r in await self.owner.fetch(
            "SELECT state, bound_usd, usage_cost_usd FROM models.reservations WHERE allowance_id = $1 ORDER BY id",
            aid)]

    async def test_a_success_settles_at_measured_usage(self):
        aid = await self.allowance("1")
        self.outcomes = {ROUTE: {"prompt_tokens": 1000, "completion_tokens": 100}}
        attempts, answer, rids, cost = await self.attempts(aid, [ROUTE])
        self.assertEqual(self.sent, [ROUTE])
        self.assertEqual(cost, Decimal("0.00025"))  # 1000 x 0.20/1M + 100 x 0.50/1M, the quoted prices
        self.assertEqual([(x["state"], x["usage_cost_usd"]) for x in await self.reservations(aid)],
                         [("settled", cost)])

    async def test_missing_usage_stays_counted_as_unknown_not_free(self):
        _, b = await self.bound()
        aid = await self.allowance("1")
        self.outcomes = {ROUTE: {}}
        attempts, answer, rids, cost = await self.attempts(aid, [ROUTE])
        self.assertIsNotNone(answer)
        self.assertIsNone(cost)
        self.assertIn("missing or invalid", attempts[-1]["usage"])
        r = await self.row(aid)
        self.assertEqual((r["settled_usd"], r["unknown_usd"]), (0, b))

    async def test_a_server_error_stays_counted_and_a_refusal_is_released(self):
        aid = await self.allowance("1")
        self.outcomes = {ROUTE: 503, FALLBACK: 402}
        attempts, answer, rids, cost = await self.attempts(aid, [ROUTE, FALLBACK])
        self.assertIsNone(answer)
        self.assertEqual(self.sent, [ROUTE, FALLBACK])
        self.assertEqual([x["state"] for x in await self.reservations(aid)], ["unknown", "released"])
        r = await self.row(aid)
        self.assertGreater(r["unknown_usd"], 0)
        self.assertEqual((r["reserved_usd"], r["settled_usd"]), (0, 0))

    async def test_a_refusing_envelope_sends_nothing_and_each_fallback_needs_its_own_quote(self):
        aid = await self.allowance("1000")  # a large allowance does not lift the envelope
        await self.envelope("0.000001")
        attempts, answer, rids, cost = await self.attempts(aid, [ROUTE, "huggingface/x/unpriced"])
        self.assertEqual(self.sent, [])
        self.assertEqual([("installation envelope" in a["refused"], a["quote"] is not None) for a in attempts],
                         [(True, True), (False, False)])
        self.assertIn("no complete price", attempts[1]["refused"])
        self.assertEqual(await self.reservations(aid), [])

    async def test_an_owned_route_reserves_nothing_but_an_owner_stop_still_refuses_it(self):
        aid = await self.allowance("0.000001")
        self.outcomes = {OWN: {"prompt_tokens": 10, "completion_tokens": 1}}
        attempts, answer, rids, cost = await self.attempts(aid, [OWN])
        self.assertEqual((self.sent, rids, cost), ([OWN], [], None))
        row = await self.owner.fetchrow("SELECT route, finished_at IS NOT NULL AS done FROM models.owned_calls")
        self.assertEqual((row["route"], row["done"]), (OWN, True))
        self.assertEqual(await self.reservations(aid), [])
        await self.owner.execute("UPDATE models.allowances SET state = 'stopped', stopped_by = 'human', "
                                 "stop_reason = 'hold' WHERE id = $1", aid)
        self.sent.clear()
        attempts, answer, rids, cost = await self.attempts(aid, [ROUTE, OWN])
        self.assertEqual(self.sent, [])
        self.assertIsNone(answer)
        self.assertTrue(all("stopped by human" in a["refused"] for a in attempts))

    async def test_an_owned_dispatch_waits_no_longer_than_its_reservation(self):
        aid = await self.allowance("1", owned=(100, 1))
        self.outcomes = {OWN: {"prompt_tokens": 1, "completion_tokens": 1}, ROUTE: {"prompt_tokens": 1,
                                                                                    "completion_tokens": 1}}
        await self.attempts(aid, [OWN])
        await self.attempts(aid, [ROUTE])
        self.assertEqual(self.timeouts, [1.0, 600])  # the owned call: its 1 s reservation; a paid one: the usual wait

    async def test_quote_shows_the_owned_route_limits(self):
        await self.pointer(ROUTE)
        await self.allowance("1", owned=(5, 120))
        status, body = await self.handler("quote", dict(PAYLOAD))
        owned = body["allowance"]["owned_routes"]
        self.assertEqual((owned["calls_per_hour"], owned["seconds_per_hour"], owned["remaining_calls"],
                          owned["remaining_seconds"]), (5, 120, 5, "120.000"))

    async def test_chat_handler_honours_an_owner_stop_on_paid_and_owned_routes(self):
        await self.pointer(ROUTE, [OWN])
        aid = await self.allowance("1")
        await self.owner.execute("UPDATE models.allowances SET state = 'stopped', stopped_by = 'human', "
                                 "stop_reason = 'hold' WHERE id = $1", aid)
        self.outcomes = {ROUTE: {"prompt_tokens": 1, "completion_tokens": 1}, OWN: {"prompt_tokens": 1,
                                                                                    "completion_tokens": 1}}
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual((status, body.get("refused"), self.sent), (402, "allowance", []))
        call = await self.owner.fetchrow("SELECT ok, cost_usd FROM models.calls WHERE id = $1", body["call_id"])
        self.assertEqual((call["ok"], call["cost_usd"]), (False, None))

    async def test_chat_handler_records_missing_usage_as_unknown_cost(self):
        await self.pointer(ROUTE)
        await self.allowance("1")
        self.outcomes = {ROUTE: {}}
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual((status, body["cost_usd"]), (200, None))
        rows = await self.owner.fetch("SELECT state FROM models.reservations")
        self.assertEqual([r["state"] for r in rows], ["unknown"])

    async def test_chat_handler_without_any_allowance_refuses_before_dispatch(self):
        await self.pointer(ROUTE)
        self.outcomes = {ROUTE: {"prompt_tokens": 1, "completion_tokens": 1}}
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual((status, body["refused"], self.sent), (402, "allowance", []))

    async def test_quote_handler_validates_attribution(self):
        await self.pointer(ROUTE)
        await self.allowance("1")
        status, body = await self.handler("quote", {**PAYLOAD, "allowance": 7})
        self.assertEqual(status, 400)  # an allowance id is no longer a field of a call
        status, body = await self.handler("quote", {**PAYLOAD, "work_ref": "work:1", "request_ref": "ask-1"})
        self.assertEqual((status, body["error"]), (400, "only an outside names the inside request that caused its work"))
        status, body = await self.handler("quote", dict(PAYLOAD))
        self.assertEqual(status, 200)
        self.assertEqual(self.sent, [])

    async def test_quote_handler_reports_the_envelope_and_the_sides_stop(self):
        await self.pointer(ROUTE)
        standing = await self.allowance("0")
        env = await self.envelope("2.5", attempts=9, tools=4)
        status, body = await self.handler("quote", dict(PAYLOAD))
        self.assertEqual(status, 200)
        a = body["allowance"]
        self.assertEqual((a["state"], a["funding_limit"]), ("open", "the open installation envelope only"))
        self.assertEqual((a["envelope"]["id"], a["envelope"]["left_usd"], a["envelope"]["left_attempts"],
                          a["envelope"]["left_tool_executions"]), (env, "2.500000", 9, 4))
        await self.owner.execute("UPDATE models.allowances SET state = 'stopped', "
                                 "stopped_by = 'human', stop_reason = 'hold' WHERE id = $1", standing)
        status, body = await self.handler("quote", dict(PAYLOAD))
        a = body["allowance"]
        self.assertEqual(a["state"], "stopped")
        self.assertEqual(a["stop"], {"id": standing, "stopped_by": "human", "stop_reason": "hold",
                                     "stop_control_id": None})
        self.outcomes = {ROUTE: {"prompt_tokens": 1, "completion_tokens": 1}}
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual((status, self.sent), (402, []))  # and reserve still refuses under lock

    async def test_an_outside_call_for_an_inside_request_is_recorded_against_it_not_capped_by_it(self):
        outside_standing = await self.allowance("0", side="outside")
        await self.pointer(ROUTE, side="outside")
        self.caller = ("skywatch", "outside")
        self.outcomes = {ROUTE: {"prompt_tokens": 1000, "completion_tokens": 100}}
        status, body = await self.handler("chat", {**PAYLOAD, "work_ref": "work:12", "request_ref": "ask-abc"})
        self.assertEqual((status, self.sent), (200, [ROUTE]))
        self.assertEqual((await self.row(outside_standing))["settled_usd"], Decimal("0.00025"))
        call = await self.owner.fetchrow("SELECT being, side, work_ref, request_ref FROM models.calls WHERE id = $1",
                                         body["call_id"])
        self.assertEqual(tuple(call), ("skywatch", "outside", "work:12", "ask-abc"))
        for bad in ({"request_ref": "ask-abc"}, {"work_ref": "work 12"}, {"allowance": 1, "request_ref": "ask-abc"}):
            with self.subTest(**{k: str(v) for k, v in bad.items()}):
                status, body = await self.handler("chat", {**PAYLOAD, **bad})
                self.assertEqual(status, 400)
        self.assertEqual(self.sent, [ROUTE])
        self.assertFalse(hasattr(__import__("apis.model.app", fromlist=["app"]), "request_allowance"))

    async def test_a_legacy_request_allowances_expiry_limits_nothing_but_its_sides_stop_still_does(self):
        parent = await self.allowance("0", side="outside")
        req = await self.allowance("0", scope="request", side="outside", ref="skywatch-w14-s1", parent=parent)
        q, _ = await self.bound()
        await self.owner.execute("UPDATE models.allowances SET expires_at = clock_timestamp() - interval '1 s' "
                                 "WHERE id = $1", req)
        async with self.pool.acquire() as c:
            await al.settle(c, await al.reserve(c, req, q), Decimal("0.0001"))  # expired and $0: limits nothing
            await al.begin_owned(c, req, OWN, 5)
            await al.stop(self.owner, parent, "human", "hold")
            with self.assertRaisesRegex(al.Refused, "stopped by human"):
                await al.reserve(c, req, q)

    async def test_a_route_without_a_profile_is_refused_before_any_reservation_and_the_fallback_is_measured(self):
        aid = await self.allowance("1")
        del self.profiles[ROUTE]
        self.outcomes = {FALLBACK: {"prompt_tokens": 10, "completion_tokens": 1}}
        attempts, answer, rids, cost = await self.attempts(aid, [ROUTE, FALLBACK])
        self.assertEqual(self.sent, [FALLBACK])
        self.assertEqual((attempts[0]["unfit"], attempts[0]["fit"]), ("no_profile", None))
        self.assertIn("no verified accounting profile", attempts[0]["error"])
        self.assertIsNone(attempts[0]["quote"])  # refused before it was even quoted
        self.assertEqual(attempts[1]["fit"]["route"], FALLBACK)
        self.assertEqual(len(await self.reservations(aid)), 1)

    async def test_each_route_is_measured_against_its_own_window(self):
        aid = await self.allowance("1")
        self.profiles[ROUTE] = FakeProfile(ROUTE, 1500)  # 750 input + 1000 output doesn't fit
        self.profiles[OWN] = FakeProfile(OWN, 1500)
        self.outcomes = {FALLBACK: {"prompt_tokens": 10, "completion_tokens": 1}}
        attempts, answer, rids, cost = await self.attempts(aid, [ROUTE, OWN, FALLBACK])
        self.assertEqual(self.sent, [FALLBACK])
        self.assertTrue(all(a["unfit"] == "overflow" and "exceed its 1500-token window" in a["error"]
                            for a in attempts[:2]))
        self.assertEqual([(a["fit"]["window_tokens"], a["fit"]["fits"]) for a in attempts[:2]], [(1500, False)] * 2)
        self.assertEqual(answer.route, FALLBACK)

    async def test_an_unrenderable_payload_is_refused_on_every_route(self):
        aid = await self.allowance("1")
        from apis.model import app
        a, b = self.patched()
        with a, b:
            attempts, answer, rids, cost = await app._funded_attempts(
                self.state(), aid, [ROUTE, OWN], {**PAYLOAD, "response_format": {"type": "json_object"}})
        self.assertEqual((self.sent, answer, rids), ([], None, []))
        self.assertTrue(all(x["unfit"] == "unrenderable" and "can't measure this request" in x["error"]
                            for x in attempts))

    async def test_quote_handler_reports_each_routes_fit(self):
        await self.pointer(ROUTE, [FALLBACK])
        await self.allowance("1")
        del self.profiles[FALLBACK]
        status, body = await self.handler("quote", dict(PAYLOAD))
        self.assertEqual(status, 200)
        primary, fallback = body["quotes"]
        self.assertEqual((primary["fit"]["route"], primary["fit"]["fits"]), (ROUTE, True))
        self.assertEqual(fallback["unfit"], "no_profile")
        self.profiles[ROUTE] = FakeProfile(ROUTE, 10)
        status, body = await self.handler("quote", dict(PAYLOAD))
        self.assertEqual((body["quotes"][0]["unfit"], body["quotes"][0]["fit"]["window_tokens"]), ("overflow", 10))

    async def test_an_unfit_request_is_not_a_budget_refusal(self):
        await self.pointer(ROUTE, ["huggingface/x/unpriced"])
        await self.allowance("1")
        self.profiles[ROUTE] = FakeProfile(ROUTE, 10)
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual((status, body.get("unfit"), "refused" in body, self.sent), (422, True, False, []))
        primary, fallback = body["attempts"]
        self.assertEqual((primary["unfit"], primary["fit"]["window_tokens"]), ("overflow", 10))
        self.assertIn("no complete price", fallback["refused"])  # each attempt keeps its own cause
        self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM models.reservations"), 0)

    async def test_a_budget_refusal_on_every_route_is_still_402(self):
        await self.pointer(ROUTE, [FALLBACK])
        aid = await self.allowance("1")
        await self.owner.execute("UPDATE models.allowances SET state = 'stopped', stopped_by = 'human', "
                                 "stop_reason = 'hold' WHERE id = $1", aid)
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual((status, body["refused"]), (402, "allowance"))


if __name__ == "__main__":
    unittest.main()


SCRIPT_ROUTE = "script/openai/gpt-oss-120b"


class ScriptedRehearsalTest(FundedAttemptsTest):
    """scripted-mock-tools: a script/ route answers from the open rehearsal's script, in order, at no cost, and
    any call the script does not cover ends the rehearsal. No provider is called."""

    def setUp(self):
        super().setUp()
        self.profiles[SCRIPT_ROUTE] = FakeProfile(SCRIPT_ROUTE, 100_000)

    async def open_rehearsal(self, script):
        from rehearsal import script as scripts
        scripts.validate(script)
        return await self.owner.fetchval(
            "INSERT INTO models.rehearsals (being, script, script_sha256, opened_by) VALUES ($1, $2::jsonb, $3, "
            "'test') RETURNING id", script["being"], scripts.canonical(script).decode(), scripts.sha256(script))

    async def rehearsal(self, rid):
        r = await self.owner.fetchrow("SELECT state, end_reason FROM models.rehearsals WHERE id = $1", rid)
        steps = await self.owner.fetch("SELECT side, step, answer IS NOT NULL AS answered, failure "
                                       "FROM models.rehearsal_steps WHERE rehearsal_id = $1 ORDER BY id", rid)
        return r["state"], r["end_reason"], [tuple(s) for s in steps]

    SCRIPT = {"being": "skywatch", "about": "test",
              "sides": {"inside": [{"expect": {"contains": ["xxxx"], "last_role": "user"},
                                    "calls": [{"name": "read_store", "arguments": {"sql": "SELECT 1"}}]},
                                   {"say": "nothing new in the sky"}],
                        "outside": [{"say": "sky_now shows two planes"}]}}

    async def test_scripted_answers_flow_through_chat_in_order_at_no_cost(self):
        await self.pointer(SCRIPT_ROUTE)
        await self.pointer(SCRIPT_ROUTE, side="outside")
        await self.allowance("0")
        await self.allowance("0", side="outside")
        rid = await self.open_rehearsal(self.SCRIPT)
        from rehearsal import script as scripts
        tag = scripts.sha256(self.SCRIPT)[:12]
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual((status, body["finish_reason"], body["cost_usd"]), (200, "tool_calls", 0.0))
        call = body["message"]["tool_calls"][0]
        self.assertEqual((call["id"], call["function"]["name"], json.loads(call["function"]["arguments"])),
                         (f"rehearsal-{tag}-inside-0-0", "read_store", {"sql": "SELECT 1"}))
        self.assertTrue(body["message"]["content"].startswith(f"[rehearsal script {tag} inside step 0]"))
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual((status, body["message"]["content"]),
                         (200, f"[rehearsal script {tag} inside step 1] nothing new in the sky"))
        self.assertEqual((await self.rehearsal(rid))[0], "open")  # the outside's step is still to come
        self.caller = ("skywatch", "outside")
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual(status, 200)
        self.assertEqual(await self.rehearsal(rid), ("completed", "every scripted step was answered",
                                                     [("inside", 0, True, None), ("inside", 1, True, None),
                                                      ("outside", 0, True, None)]))
        self.assertEqual(self.sent, [])  # no provider was called
        self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM models.reservations"), 0)
        costs = await self.owner.fetch("SELECT route, ok, cost_usd FROM models.calls ORDER BY id")
        self.assertEqual([tuple(c) for c in costs], [(SCRIPT_ROUTE, True, 0)] * 3)
        status, body = await self.handler("chat", dict(PAYLOAD))  # the rehearsal is over: no answer
        self.assertEqual(status, 502)
        self.assertIn("no open rehearsal", body["attempts"][0]["error"])

    async def test_a_repeated_run_gets_identical_answers(self):
        await self.pointer(SCRIPT_ROUTE)
        await self.allowance("0")
        script = {"being": "skywatch", "sides": {"inside": [
            {"calls": [{"name": "read_store", "arguments": {"sql": "SELECT 1"}}]}, {"say": "done"}]}}
        runs = []
        for _ in range(2):
            rid = await self.open_rehearsal(script)
            runs.append([(await self.handler("chat", dict(PAYLOAD)))[1] for _ in range(2)])
            self.assertEqual((await self.rehearsal(rid))[0], "completed")
        strip = lambda b: {k: b[k] for k in ("message", "finish_reason", "usage", "route", "cost_usd")}
        self.assertEqual([strip(b) for b in runs[0]], [strip(b) for b in runs[1]])
        rows = await self.owner.fetch("SELECT rehearsal_id, answer FROM models.rehearsal_steps ORDER BY id")
        self.assertEqual(len({r["rehearsal_id"] for r in rows}), 2)  # each run keeps its own record
        self.assertEqual([r["answer"] for r in rows[:2]], [r["answer"] for r in rows[2:]])

    async def test_a_call_beyond_the_script_fails_and_ends_the_rehearsal(self):
        await self.pointer(SCRIPT_ROUTE)
        await self.allowance("0")
        rid = await self.open_rehearsal({"being": "skywatch", "sides": {"inside": [{"say": "one"}],
                                                                        "outside": [{"say": "two"}]}})
        self.assertEqual((await self.handler("chat", dict(PAYLOAD)))[0], 200)
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual(status, 502)
        self.assertIn("the script has 1 inside steps and this call would be step 1", body["attempts"][0]["error"])
        state, reason, steps = await self.rehearsal(rid)
        self.assertEqual((state, steps[-1][:3]), ("failed", ("inside", 1, False)))
        self.assertIn("inside step 1", reason)

    async def test_a_request_that_misses_the_steps_expectations_fails(self):
        await self.pointer(SCRIPT_ROUTE)
        await self.allowance("0")
        rid = await self.open_rehearsal({"being": "skywatch", "sides": {"inside": [
            {"expect": {"contains": ["the receiver is down"], "offers": ["read_store"]}, "say": "noted"}]}})
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual(status, 502)
        self.assertIn("the request lacks 'the receiver is down'", body["attempts"][0]["error"])
        self.assertEqual((await self.rehearsal(rid))[0], "failed")

    async def test_without_an_open_rehearsal_a_script_route_answers_nothing(self):
        await self.pointer(SCRIPT_ROUTE)
        await self.allowance("0")
        status, body = await self.handler("chat", dict(PAYLOAD))
        self.assertEqual(status, 502)
        self.assertIn("skywatch has no open rehearsal", body["attempts"][0]["error"])
        self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM models.rehearsal_steps"), 0)

    async def test_the_quote_for_a_script_route_is_zero(self):
        await self.pointer(SCRIPT_ROUTE)
        await self.allowance("0")
        status, body = await self.handler("quote", dict(PAYLOAD))
        self.assertEqual((status, body["quotes"][0]["bound_usd"]), (200, "0"))

    async def test_steps_are_append_only_for_the_api(self):
        await self.pointer(SCRIPT_ROUTE)
        await self.allowance("0")
        await self.open_rehearsal({"being": "skywatch", "sides": {"inside": [{"say": "one"}, {"say": "two"}]}})
        await self.handler("chat", dict(PAYLOAD))
        import asyncpg
        async with self.pool.acquire() as c:
            with self.assertRaises(asyncpg.PostgresError):
                await c.execute("UPDATE models.rehearsal_steps SET failure = 'x'")
            with self.assertRaises(asyncpg.PostgresError):
                await c.execute("UPDATE models.rehearsals SET script = '{}'::jsonb")

    async def test_the_owner_tool_opens_a_scripted_rehearsal_and_off_stops_it(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("mock_rehearsal", REPO / "tools/mock_rehearsal.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        psql = shutil.which("psql")
        if not psql:
            self.skipTest("psql is not installed")
        path = Path(self.dir) / "script.json"
        path.write_text(json.dumps(self.SCRIPT))

        def run(*args):
            return subprocess.run([psql, "-X", "-q", "-h", self.sock, "-U", "postgres", "-d", self.db],
                                  input=tool.main(list(args)), text=True, capture_output=True)
        await self.owner.execute("UPDATE models.envelopes SET state = 'stopped', stop_operation = 'test' || id, "
                                 "stopped_by = 'test', stop_surface = 'test', stop_reason = 'test', "
                                 "stopped_at = clock_timestamp() WHERE state = 'open'")
        await self.pointer(ROUTE)
        await self.pointer(FALLBACK, side="outside")
        out = run("on", "skywatch", "--script", str(path))
        self.assertEqual(out.returncode, 0, out.stderr)
        routes = dict(await self.owner.fetch("SELECT side, route FROM models.current_pointers WHERE being = 'skywatch'"))
        self.assertEqual(routes, {"inside": SCRIPT_ROUTE, "outside": SCRIPT_ROUTE})  # gpt-oss-20b: first mirrored
        from rehearsal import script as scripts
        self.assertEqual(await self.owner.fetchval("SELECT script_sha256 FROM models.rehearsals WHERE state = 'open'"),
                         scripts.sha256(self.SCRIPT))
        self.assertEqual(run("off", "skywatch").returncode, 0)
        routes = dict(await self.owner.fetch("SELECT side, route FROM models.current_pointers WHERE being = 'skywatch'"))
        self.assertEqual(routes, {"inside": ROUTE, "outside": FALLBACK})
        self.assertEqual(await self.owner.fetchval("SELECT state FROM models.rehearsals"), "stopped")


class ScriptValidation(unittest.TestCase):
    def test_a_tool_without_a_fixture_or_a_bad_step_is_refused_before_the_rehearsal(self):
        from rehearsal import script as scripts
        cases = {
            "has no inside fixture": {"being": "b", "sides": {"inside": [
                {"calls": [{"name": "send_email", "arguments": {}}]}]}},
            "has no outside fixture": {"being": "b", "sides": {"outside": [
                {"calls": [{"name": "read_store", "arguments": {}}]}]}},
            "exactly one of say or calls": {"being": "b", "sides": {"inside": [{"say": "a", "calls": []}]}},
            "expect takes": {"being": "b", "sides": {"inside": [{"say": "a", "expect": {"maybe": 1}}]}},
            "sides must be": {"being": "b", "sides": {"middle": [{"say": "a"}]}},
        }
        for message, script in cases.items():
            with self.subTest(message), self.assertRaises(scripts.ScriptError) as e:
                scripts.validate(script)
            self.assertIn(message, str(e.exception))

    def test_the_hash_does_not_depend_on_key_order(self):
        from rehearsal import script as scripts
        self.assertEqual(scripts.sha256({"being": "b", "sides": {"inside": [{"say": "a"}]}}),
                         scripts.sha256({"sides": {"inside": [{"say": "a"}]}, "being": "b"}))


class OutsideTokenTest(ScriptedRehearsalTest):
    """internal-dialogue 3.3: an outside's token, with a fresh proof, calls the model API as its being's outside;
    without a model grant, or on a route no token may call, it is refused."""

    def setUp(self):
        super().setUp()
        import tempfile
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from identity import tokens as t
        self.t = t
        self.broker, self.session = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
        self.tmp = Path(tempfile.mkdtemp())
        self.headers = {}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # The token service reads this test's own database; the outside is registered as the owner's tool does.
        db = await self.owner.fetchval("SELECT current_database()")
        (self.tmp / "tokens.json").write_text(json.dumps({
            "host": "homehost", "deny_list": str(self.tmp / "deny.jsonl"),
            "registry_dsn": f"postgresql://zaum_token_service@/{db}?host={self.sock}",
            "broker_keys": {"homehost-1": {"host": "homehost", "jwk": self.t.jwk(self.broker.public_key())}}}))
        self.tokens = self.t.load_config(self.tmp / "tokens.json")
        self.oid = await self.owner.fetchval(
            "INSERT INTO models.outsides (being, name, host, unit, unix_user, registered_by, reason) "
            "VALUES ('skywatch', 'skywatch-planes', 'homehost', 'u.service', 'u', 'test', 'test') RETURNING id")

    def state(self):
        s = super().state()
        s.tokens = self.tokens
        return s

    async def mint(self, grants):
        """Grants them in the registry, then issues a token carrying them, as the broker would."""
        import time
        held = []
        for g in grants:
            gid = await self.owner.fetchval(
                "INSERT INTO models.outside_grants (outside_id, service, operations, granted_by, reason) "
                "VALUES ($1, $2, $3, 'test', 'test') RETURNING id", self.oid, g["service"], g["operations"])
            held.append({**g, "grant_id": gid})
        return self.t.issue(self.broker, kid="homehost-1", host="homehost", now=int(time.time()),
                            session_jwk=self.t.jwk(self.session.public_key()),
                            vouched={"outside_id": self.oid, "being": "skywatch", "unit": "u.service",
                                     "unix_user": "u", "grants": held})

    async def token_handler(self, name, path, method, body, token):
        import time
        from apis.model import app
        raw = json.dumps(body).encode()
        proof = self.t.proof(self.session, method=method, url=f"http://testserver{path}", token=token,
                             now=int(time.time()))

        class Request:
            url = SimpleNamespace(path=path, query="", scheme="http", netloc="testserver")
            headers = {"authorization": f"DPoP {token}", "dpop": proof}
            client = SimpleNamespace(host="127.0.0.1")
            app = SimpleNamespace(state=self.state())

            async def body(self):
                return raw
        Request.method = method
        a, b = self.patched()
        with a, b:
            response = await getattr(app, name)(Request())
        return response.status_code, json.loads(response.body)

    async def test_a_token_chats_as_the_outside(self):
        await self.pointer(SCRIPT_ROUTE, side="outside")
        await self.allowance("0", side="outside")
        await self.open_rehearsal({"being": "skywatch", "sides": {"outside": [{"say": "two planes"}]}})
        token = await self.mint([{"service": "model", "operations": ["chat"], "data": {}, "expires_at": None}])
        status, body = await self.token_handler("chat", "/chat", "POST", dict(PAYLOAD), token)
        self.assertEqual(status, 200, body)
        self.assertEqual(await self.owner.fetchval("SELECT side FROM models.calls ORDER BY id DESC LIMIT 1"), "outside")

    async def test_no_grant_or_an_owner_route_is_refused(self):
        token = await self.mint([{"service": "being", "operations": ["dialogue.send"], "data": {}, "expires_at": None}])
        status, body = await self.token_handler("chat", "/chat", "POST", dict(PAYLOAD), token)
        self.assertEqual(status, 401)
        self.assertIn("no grant for model/chat", body["error"])
        token = await self.mint([{"service": "model", "operations": ["chat"], "data": {}, "expires_at": None}])
        status, body = await self.token_handler("read_pointers", "/pointers", "GET", {}, token)
        self.assertEqual(status, 401)
        self.assertIn("cannot be called with an outside token", body["error"])

    async def test_a_malformed_token_is_a_401_not_a_server_error(self):
        status, body = await self.token_handler("chat", "/chat", "POST", dict(PAYLOAD), "W10.W10.eA")
        self.assertEqual(status, 401)
        self.assertIn("malformed JWS", body["error"])

    async def test_a_grant_revoked_after_issue_stops_the_next_call(self):
        await self.pointer(SCRIPT_ROUTE, side="outside")
        await self.allowance("0", side="outside")
        await self.open_rehearsal({"being": "skywatch", "sides": {"outside": [{"say": "one"}, {"say": "two"}]}})
        token = await self.mint([{"service": "model", "operations": ["chat"], "data": {}, "expires_at": None}])
        status, body = await self.token_handler("chat", "/chat", "POST", dict(PAYLOAD), token)
        self.assertEqual(status, 200, body)
        await self.owner.execute("UPDATE models.outside_grants SET revoked_by = 'test', revoked_at = clock_timestamp(), "
                                 "revoked_reason = 'test' WHERE outside_id = $1", self.oid)
        status, body = await self.token_handler("chat", "/chat", "POST", dict(PAYLOAD), token)
        self.assertEqual(status, 401)
        self.assertIn("grant for model/chat was revoked in the registry", body["error"])
