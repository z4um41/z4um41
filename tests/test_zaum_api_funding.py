"""Real API + disposable PostgreSQL; provider and homeserver only are synthetic."""
from tests.being_registry_fixture import StaticRegistry
from decimal import Decimal
from pathlib import Path
import asyncpg
import httpx

from tests import test_model_allowances as ledger
from tests.test_zaum_api import application, AUTH


class ApiFundingTest(ledger.Database):
    setUp = ledger.FundedAttemptsTest.setUp
    fake_call = ledger.FundedAttemptsTest.fake_call
    patched = ledger.FundedAttemptsTest.patched
    pointer = ledger.FundedAttemptsTest.pointer

    async def test_accounting_no_fallback_owner_stop_and_old_privileges(self):
        admin = await asyncpg.connect(host=self.sock, user='postgres', database=self.db)
        migration = Path('api/db/001_service_role.sql').read_text()
        if await admin.fetchval("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='zaum_api')"):
            migration = migration.replace('CREATE ROLE zaum_api LOGIN;', '')
        await admin.execute(migration)
        await admin.close()
        pool = await asyncpg.create_pool(host=self.sock, user='zaum_api', database=self.db, min_size=1, max_size=2)
        app = application(matrix=lambda r: httpx.Response(200, json={'user_id': '@skywatch:example.test'}))
        app.state.origin = 'http://api'
        app.state.auth.insides = StaticRegistry({'@skywatch:example.test': 'skywatch'})
        app.state.pool, app.state.http = pool, None
        app.state.provider_keys, app.state.provider_timeout_s, app.state.fit_profiles = {}, 600, self.profiles
        await self.allowance('0')
        await self.pointer(ledger.ROUTE, [ledger.FALLBACK])
        self.outcomes = {ledger.ROUTE: {'prompt_tokens': 1000, 'completion_tokens': 100}, ledger.FALLBACK: {}}
        body = {**ledger.PAYLOAD, 'kind': 'chat', 'work_ref': 'work:21'}
        a, b = self.patched()
        try:
            with a, b:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=('100.90.80.70', 1234)),
                                             base_url='http://api') as c:
                    quote = await c.post('/v1/model-calls/quote', headers=AUTH, json=body)
                    self.assertEqual(quote.status_code, 200, quote.text)
                    self.assertEqual([q['route'] for q in quote.json()['quotes']], [ledger.ROUTE])
                    result = await c.post('/v1/model-calls', headers=AUTH, json=body)
                    self.assertEqual(result.status_code, 200, result.text)
                    call_id = result.json()['call_id']
                    row = await self.owner.fetchrow('SELECT * FROM models.calls WHERE id=$1', call_id)
                    self.assertEqual((row['being'], row['side'], row['work_ref']), ('skywatch', 'inside', 'work:21'))
                    reservation = await self.owner.fetchrow('SELECT * FROM models.reservations WHERE call_id=$1', call_id)
                    self.assertEqual(reservation['state'], 'settled')
                    self.assertEqual(reservation['usage_cost_usd'], Decimal('0.00025'))
                    self.outcomes[ledger.ROUTE] = 503
                    failed = await c.post('/v1/model-calls', headers=AUTH, json=body)
                    self.assertEqual(failed.status_code, 502, failed.text)
                    self.assertEqual(self.sent, [ledger.ROUTE, ledger.ROUTE])
                    self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM models.reservations WHERE state='unknown'"), 1)
                    stop_body = {'operation': 'test-stop', 'reason': 'test owner stop'}
                    denied = await c.post('/v1/funding/stop', headers=AUTH, json=stop_body)
                    self.assertEqual(denied.status_code, 403)
                    stopped = await c.post('/v1/funding/stop', json=stop_body)
                    self.assertEqual(stopped.status_code, 200, stopped.text)
                    replay = await c.post('/v1/funding/stop', json=stop_body)
                    self.assertTrue(replay.json()['envelope']['replayed'])
                    changed = await c.post('/v1/funding/stop', json={**stop_body, 'reason': 'changed'})
                    self.assertEqual(changed.status_code, 409)
                    refused = await c.post('/v1/model-calls', headers=AUTH, json=body)
                    self.assertEqual(refused.status_code, 402, refused.text)
                    self.assertEqual(len(self.sent), 2)
                    opened = await c.post('/v1/funding/envelopes', json={'max_usd': '1.00', 'max_attempts': 3,
                        'max_tool_executions': 2, 'minutes': 5, 'reason': 'new fixture'})
                    self.assertEqual(opened.status_code, 201, opened.text)
                    self.assertEqual(opened.json()['envelope']['set_by'], 'owner@example.test')
                    duplicate = await c.post('/v1/funding/envelopes', json={'max_usd': '1.00', 'max_attempts': 3,
                        'max_tool_executions': 2, 'minutes': 5, 'reason': 'new fixture'})
                    self.assertEqual(duplicate.status_code, 409)
                    async with self.pool.acquire() as old:
                        with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                            await old.execute("UPDATE models.envelopes SET state='stopped'")
        finally:
            await pool.close()
            await app.state.auth.matrix.aclose()
            await app.state.auth.tail.aclose()

    async def test_outside_uses_same_envelope_and_its_own_ledger_side(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from api.auth import Principal
        admin = await asyncpg.connect(host=self.sock, user='postgres', database=self.db)
        migration = Path('api/db/001_service_role.sql').read_text()
        if await admin.fetchval("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='zaum_api')"):
            migration = migration.replace('CREATE ROLE zaum_api LOGIN;', '')
        await admin.execute(migration)
        await admin.close()
        pool = await asyncpg.create_pool(host=self.sock, user='zaum_api', database=self.db, min_size=1, max_size=2)
        app = application()
        app.state.origin = 'http://api'
        app.state.auth.outside = SimpleNamespace(authenticate=AsyncMock(return_value=
            Principal('outside', 'spiffe://fixture/outside/skywatch', 'skywatch', 'spiffe://fixture')))
        app.state.pool, app.state.http = pool, None
        app.state.provider_keys, app.state.provider_timeout_s, app.state.fit_profiles = {}, 600, self.profiles
        aid = await self.allowance('0', side='outside')
        await self.pointer(ledger.ROUTE, [ledger.FALLBACK], side='outside')
        envelope_id = await self.owner.fetchval("SELECT id FROM models.envelopes WHERE state='open'")
        self.outcomes = {ledger.ROUTE: {'prompt_tokens': 1000, 'completion_tokens': 100}, ledger.FALLBACK: {}}
        a, b = self.patched()
        try:
            with a, b:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=('127.0.0.1', 1234)), base_url='http://api') as c:
                    response = await c.post('/v1/model-calls', headers={'Authorization': 'SPIFFE fixture'},
                        json={**ledger.PAYLOAD, 'kind': 'chat', 'work_ref': 'outside:turn-1', 'request_ref': 'ask:1'})
                    self.assertEqual(response.status_code, 200, response.text)
                    call = await self.owner.fetchrow('SELECT * FROM models.calls WHERE id=$1', response.json()['call_id'])
                    self.assertEqual((call['being'], call['side'], call['work_ref'], call['request_ref']),
                                     ('skywatch', 'outside', 'outside:turn-1', 'ask:1'))
                    receipt = await self.owner.fetchrow('SELECT * FROM models.reservations WHERE call_id=$1', call['id'])
                    self.assertEqual((receipt['envelope_id'], receipt['allowance_id'], receipt['state']), (envelope_id, aid, 'settled'))
                    self.assertEqual(self.sent, [ledger.ROUTE])
        finally:
            await pool.close()
