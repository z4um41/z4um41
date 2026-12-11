"""The memory indexer's own funding subject and the memory service's database role (#96). Disposable real-role
PostgreSQL; no embedding provider is called."""
import json

import asyncpg

from apis.model import allowances as al, tools
from tests.test_model_allowances import Database

EMBEDDING = {"embedding": {"calls_per_hour": 10, "seconds_per_hour": 600, "usd_per_call": 0.001}}


class ServiceSubjectTest(Database):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.service = await asyncpg.connect(host=self.sock, user="zaum_memory_service", database=self.db)

    async def asyncTearDown(self):
        await self.service.close()
        await super().asyncTearDown()

    async def indexer(self, limits=EMBEDDING):
        aid = await self.allowance("1", being="memory-indexer", side="service", owned=None)
        await self.owner.execute("UPDATE models.allowances SET tool_limits = $2::jsonb WHERE id = $1", aid,
                                 json.dumps(limits))
        return aid

    async def test_the_indexer_pays_from_its_own_allowance_through_the_service_role(self):
        aid = await self.indexer()
        got = await tools.admit(self.service, being="memory-indexer", side="service", kind="embedding",
                                longest_s=30, operation="index:batch-1")
        self.assertEqual(got["kind"], "embedding")
        await tools.start(self.service, being="memory-indexer", side="service", admission_id=got["admission"])
        await tools.finish(self.service, being="memory-indexer", side="service", admission_id=got["admission"],
                           outcome="known", usd=0.0005)
        row = await self.row(aid)
        self.assertEqual((row["reserved_usd"], str(row["settled_usd"])), (0, "0.000500"))
        envelope = await self.owner.fetchrow("SELECT tool_executions, settled_usd FROM models.envelopes "
                                             "WHERE state = 'open'")
        self.assertEqual((envelope["tool_executions"], str(envelope["settled_usd"])), (1, "0.000500"))

    async def test_a_search_is_charged_to_the_verified_callers_side(self):
        aid = await self.allowance("1", side="inside")
        await self.owner.execute("UPDATE models.allowances SET tool_limits = $2::jsonb WHERE id = $1", aid,
                                 json.dumps(EMBEDDING))
        got = await tools.admit(self.service, being="skywatch", side="inside", kind="embedding", longest_s=30,
                                operation="search:work-7:call-2")
        self.assertEqual((await self.row(aid))["reserved_usd"], al.up(__import__("decimal").Decimal("0.001")))
        self.assertTrue(got["admission"])

    async def test_the_service_side_belongs_only_to_the_indexer_and_only_for_embeddings(self):
        with self.assertRaises(asyncpg.CheckViolationError):
            await self.allowance("1", being="skywatch", side="service", owned=None)
        with self.assertRaises(asyncpg.CheckViolationError):
            await self.allowance("1", being="memory-indexer", side="service", scope="request", ref="x",
                                 parent=await self.indexer())
        await self.owner.execute("UPDATE models.allowances SET tool_limits = $1::jsonb WHERE being = "
                                 "'memory-indexer'", json.dumps({**EMBEDDING, "web_search": EMBEDDING["embedding"]}))
        with self.assertRaises(asyncpg.CheckViolationError):
            await tools.admit(self.service, being="memory-indexer", side="service", kind="web_search",
                              longest_s=30, operation="index:not-embedding")

    async def test_the_memory_login_reaches_the_ledger_only_through_set_role(self):
        admin = await asyncpg.connect(host=self.sock, user="postgres", database=self.db)
        await admin.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_memory') THEN "
                            "CREATE ROLE zaum_memory LOGIN NOINHERIT; END IF; END $$; "
                            "GRANT zaum_memory_service TO zaum_memory")
        await admin.close()
        await self.indexer()
        memory = await asyncpg.connect(host=self.sock, user="zaum_memory", database=self.db)
        try:
            with self.assertRaises(asyncpg.InsufficientPrivilegeError):  # not inherited
                await memory.fetchval("SELECT count(*) FROM models.allowances")
            await memory.execute("SET ROLE zaum_memory_service")
            got = await tools.admit(memory, being="memory-indexer", side="service", kind="embedding", longest_s=30,
                                    operation="index:via-login")
            self.assertTrue(got["admission"])
        finally:
            await memory.close()

    async def test_the_service_role_cannot_set_budgets_envelopes_or_lifecycle(self):
        aid = await self.indexer()
        for sql, args in (("UPDATE models.allowances SET budget_usd = 100 WHERE id = $1", (aid,)),
                          ("UPDATE models.allowances SET tool_limits = '{}'::jsonb WHERE id = $1", (aid,)),
                          ("UPDATE models.allowances SET state = 'open' WHERE id = $1", (aid,)),
                          ("INSERT INTO models.allowances (being, side, scope, budget_usd, set_by, reason) "
                           "VALUES ('memory-indexer', 'service', 'standing', 1, 'me', 'me')", ()),
                          ("UPDATE models.envelopes SET max_usd = 100", ()),
                          ("UPDATE models.envelopes SET state = 'stopped'", ()),
                          ("INSERT INTO models.allowance_controls (allowance_id) VALUES ($1)", (aid,))):
            with self.subTest(sql=sql), self.assertRaises(asyncpg.InsufficientPrivilegeError):
                await self.service.execute(sql, *args)
