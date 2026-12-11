"""Committed crossings through the real funding roles; no host or provider calls."""
from decimal import Decimal
from pathlib import Path
import asyncio

import asyncpg

from api.funding_notice import set_amount
from api.problems import Failure
from apis.model import envelope
from tests.test_model_allowances import Database

ROOT = Path(__file__).resolve().parents[1]


class EnvelopeNoticeTest(Database):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        admin = await asyncpg.connect(host=self.sock, user='postgres', database=self.db)
        try:
            await admin.execute("""
                DO $$ BEGIN
                    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='zaum_api') THEN
                        CREATE ROLE zaum_api LOGIN;
                    END IF;
                END $$;
                GRANT zaum_model_api TO zaum_api;
            """)
            await admin.execute((ROOT/'api/db/008_envelope_spend_notice.sql').read_text())
        finally:
            await admin.close()
        self.api = await asyncpg.connect(host=self.sock, user='zaum_api', database=self.db)
        self.envelope_id = await self.owner.fetchval("SELECT id FROM models.envelopes WHERE state='open'")

    async def asyncTearDown(self):
        await self.api.close()
        await super().asyncTearDown()

    async def charge(self, usd):
        async with self.pool.acquire() as conn, conn.transaction():
            return await envelope.charge(conn, usd=Decimal(usd), attempt=True)

    async def notices(self):
        return await self.owner.fetch("SELECT * FROM models.envelope_notices ORDER BY notice_usd")

    async def test_cross_once_keep_funding_and_survive_connection_restart(self):
        before = await self.owner.fetchrow('SELECT * FROM models.envelopes')
        result = await set_amount(self.api, self.envelope_id, Decimal('5.00'))
        self.assertEqual(result['envelope']['notice_usd'], '5.000000')
        self.assertEqual(result['envelope']['spend_basis'], 'settled+reserved+unknown')
        await self.charge('4.75')
        self.assertEqual(await self.notices(), [])
        await self.charge('.25')
        rows = await self.notices()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['spend_usd'], Decimal('5'))
        await self.api.close()
        self.api = await asyncpg.connect(host=self.sock, user='zaum_api', database=self.db)
        await set_amount(self.api, self.envelope_id, Decimal('5'))
        await asyncio.gather(*(self.charge('.1') for _ in range(10)))
        self.assertEqual(len(await self.notices()), 1)
        after = await self.owner.fetchrow('SELECT * FROM models.envelopes')
        self.assertEqual(after['reserved_usd'], Decimal('6'))
        for key in ('max_usd', 'max_attempts', 'max_tool_executions', 'ends_at', 'state'):
            self.assertEqual(before[key], after[key])

    async def test_set_already_reached_and_change_amount_without_repeat(self):
        await self.charge('6')
        await set_amount(self.api, self.envelope_id, Decimal('5'))
        await set_amount(self.api, self.envelope_id, Decimal('6'))
        await set_amount(self.api, self.envelope_id, Decimal('5'))
        self.assertEqual([r['notice_usd'] for r in await self.notices()], [Decimal('5'), Decimal('6')])
        await self.charge('1')
        self.assertEqual(len(await self.notices()), 2)

    async def test_rollback_is_not_a_crossing_and_unknown_stays_spent(self):
        await set_amount(self.api, self.envelope_id, Decimal('5'))
        async with self.pool.acquire() as conn:
            with self.assertRaisesRegex(RuntimeError, 'rollback'):
                async with conn.transaction():
                    await envelope.charge(conn, usd=Decimal('5'))
                    raise RuntimeError('rollback')
            self.assertEqual(await self.notices(), [])
            async with conn.transaction():
                await envelope.charge(conn, usd=Decimal('5'))
                await envelope.close(conn, self.envelope_id, Decimal('5'), 'unknown', None)
        view = (await envelope.inspect(self.api))['envelope']
        self.assertEqual(Decimal(view['spend_usd']), Decimal('5'))
        self.assertEqual(len(await self.notices()), 1)

    async def test_model_role_cannot_set_notice_and_stopped_envelope_refuses_setting(self):
        async with self.pool.acquire() as conn:
            with self.assertRaises(asyncpg.InsufficientPrivilegeError):
                await conn.execute('UPDATE models.envelopes SET notice_usd=5')
        await envelope.stop(self.owner, operation='stop', actor='owner', surface='test', reason='done')
        with self.assertRaises(Failure):
            await set_amount(self.api, self.envelope_id, Decimal('5'))
        self.assertEqual(await self.notices(), [])

    async def test_crossing_emits_once_then_no_more_after_restart_or_spend(self):
        import io
        import json
        from contextlib import redirect_stderr
        from api.funding_notice import emit_one, PREFIX
        await set_amount(self.api, self.envelope_id, Decimal('5'))
        await self.charge('4')
        self.assertFalse(await emit_one(self.api))
        await self.charge('1')
        await self.api.close()
        self.api = await asyncpg.connect(host=self.sock, user='zaum_api', database=self.db)
        output = io.StringIO()
        with redirect_stderr(output):
            self.assertTrue(await emit_one(self.api))
            await self.charge('1')
            self.assertFalse(await emit_one(self.api))
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0][len(PREFIX):]), {
            'envelope_id': self.envelope_id, 'notice_usd': '5.000000', 'spend_usd': '5.000000'})

    async def test_interrupted_delivery_and_exporter_downtime_replay_one_logical_notice(self):
        from api.funding_notice import emit_one
        await set_amount(self.api, self.envelope_id, Decimal('5'))
        await self.charge('5')
        journal = []
        def interrupted(message):
            journal.append(message)
            raise ConnectionError('after stderr, before receipt')
        with self.assertRaises(ConnectionError):
            await emit_one(self.api, interrupted)
        # Restart the API connection while downstream consumer is down. The event is retained.
        await self.api.close()
        self.api = await asyncpg.connect(host=self.sock, user='zaum_api', database=self.db)
        self.assertTrue(await emit_one(self.api, journal.append))
        self.assertEqual(journal[0], journal[1])
        self.assertFalse(await emit_one(self.api, journal.append))

    async def test_stalled_delivery_does_not_lock_funding(self):
        import threading
        from api.funding_notice import emit_one
        await set_amount(self.api, self.envelope_id, Decimal('5'))
        await self.charge('5')
        started, release = threading.Event(), threading.Event()
        def stalled(message):
            started.set()
            if not release.wait(5):
                raise TimeoutError('test did not release writer')
        task = asyncio.create_task(emit_one(self.api, stalled))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 5))
            # The delivery transaction is open, but no envelope/event row is locked.
            await asyncio.wait_for(self.charge('1'), 1)
        finally:
            release.set()
            await task

    async def test_competing_emitters_send_one_line(self):
        from api.funding_notice import emit_one
        await set_amount(self.api, self.envelope_id, Decimal('5'))
        await self.charge('5')
        other = await asyncpg.connect(host=self.sock, user='zaum_api', database=self.db)
        sent = []
        try:
            results = await asyncio.gather(emit_one(self.api, sent.append), emit_one(other, sent.append))
            self.assertEqual(sum(results), 1)
            self.assertEqual(len(sent), 1)
        finally:
            await other.close()
