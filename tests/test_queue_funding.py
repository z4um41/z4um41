"""Real PostgreSQL claim/trigger checks, no production DB or inference.

Uses the queue migration's real tables and triggers with minimal prerequisite
relations. This tests claiming, not HTTP authentication or full installation RLS.
"""
import json
import asyncio
import shutil
from pathlib import Path
import unittest

import asyncpg

from apis.being.app import _claim, OutsideWorkConflict
from tests.test_model_allowances import Database as Cluster


@unittest.skipUnless(shutil.which("initdb") and shutil.which("pg_ctl"), "PostgreSQL tools required")
class QueueFundingTest(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(Cluster.setUpClass.__func__)
    tearDownClass = classmethod(Cluster.tearDownClass.__func__)

    async def asyncSetUp(self):
        self.conn = await asyncpg.connect(host=self.sock, user='postgres', database='postgres')
        await self.conn.execute('DROP SCHEMA IF EXISTS being CASCADE; CREATE SCHEMA being; '
                                'CREATE TABLE being.sessions(id bigint PRIMARY KEY); '
                                'CREATE TABLE being.loop_turns(id bigint PRIMARY KEY); '
                                "CREATE FUNCTION being.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$ "
                                "BEGIN RAISE EXCEPTION 'immutable'; END $$;")
        migration = Path('beings/prime/db/005_queue.sql').read_text()
        tables = migration[migration.index('CREATE TABLE being.work'):migration.index('-- The outside\'s turns queue')]
        await self.conn.execute(tables)

    async def asyncTearDown(self):
        await self.conn.close()

    async def enqueue(self, key, side='outside', kind='dialogue'):
        return await self.conn.fetchval(
            'INSERT INTO being.queue(side, source_key, kind, payload) VALUES($1,$2,$3,$4::jsonb) RETURNING id',
            side, key, kind, json.dumps({'funding': {'request_ref': key}}))

    async def claim(self, owner='worker', side='outside', conn=None):
        connection = conn or self.conn
        async with connection.transaction():
            return await _claim(connection, side, owner, 60)

    async def test_retry_and_restart_keep_request_separate_from_later_requests_and_world_wakes(self):
        first = await self.enqueue('first')
        second = await self.enqueue('second')
        work, events = await self.claim()
        self.assertEqual([e['id'] for e in events], [first])
        world = await self.enqueue('world', kind='world')
        await self.conn.execute("UPDATE being.work SET messages = '[{\"role\":\"assistant\"}]', "
                                "state='retrying', next_try_at=clock_timestamp() WHERE id=$1", work['id'])
        resumed, events = await self.claim('restarted')
        self.assertEqual(resumed['id'], work['id'])
        self.assertEqual(resumed['attempt'], 2)
        self.assertEqual(json.loads(resumed['messages']), [{'role': 'assistant'}])
        self.assertEqual([(e['id'], e['taken_on_attempt']) for e in events], [(first, 1)])
        await self.conn.execute("UPDATE being.work SET state='ended', finished_at=clock_timestamp() WHERE id=$1", work['id'])
        next_work, events = await self.claim()
        self.assertNotEqual(next_work['id'], work['id'])
        self.assertEqual([e['id'] for e in events], [second])
        self.assertIsNone(await self.conn.fetchval('SELECT work_id FROM being.queue WHERE id=$1', world))

    async def test_other_worker_cannot_claim_leased_work_and_inside_still_batches(self):
        await self.enqueue('outside-a')
        work, _ = await self.claim('one')
        other = await asyncpg.connect(host=self.sock, user='postgres', database='postgres')
        try:
            got, held = await self.claim('two', conn=other)
            self.assertIsNone(got)
            self.assertEqual(held['id'], work['id'])
        finally:
            await other.close()
        a = await self.enqueue('inside-a', side='inside')
        b = await self.enqueue('inside-b', side='inside')
        inside, events = await self.claim(side='inside')
        self.assertEqual([e['id'] for e in events], [a, b])
        c = await self.enqueue('inside-c', side='inside')
        resumed, events = await self.claim(side='inside')
        self.assertEqual(resumed['id'], inside['id'])
        self.assertEqual([e['id'] for e in events], [a, b, c])
        self.assertEqual([e['taken_on_attempt'] for e in events], [1, 1, 2])

    async def test_mixed_legacy_work_refuses_without_lease_or_queue_changes(self):
        first = await self.enqueue('first')
        work, _ = await self.claim()
        second = await self.enqueue('legacy-second')
        await self.conn.execute('UPDATE being.queue SET work_id=$1, taken_on_attempt=1 WHERE id=$2', work['id'], second)
        before = await self.conn.fetchrow('SELECT * FROM being.work WHERE id=$1', work['id'])
        events = await self.conn.fetch('SELECT * FROM being.queue ORDER BY id')
        with self.assertRaises(OutsideWorkConflict):
            await self.claim()
        self.assertEqual(await self.conn.fetchrow('SELECT * FROM being.work WHERE id=$1', work['id']), before)
        self.assertEqual(await self.conn.fetch('SELECT * FROM being.queue ORDER BY id'), events)

    async def test_unsupported_head_refuses_without_skipping_or_creating_work(self):
        first = await self.enqueue('legacy', kind='inside')
        await self.enqueue('new')
        with self.assertRaisesRegex(OutsideWorkConflict, 'unsupported kind inside'):
            await self.claim()
        self.assertEqual(await self.conn.fetchval('SELECT count(*) FROM being.work'), 0)
        self.assertEqual(await self.conn.fetchval('SELECT count(*) FROM being.queue WHERE work_id IS NULL'), 2)

    async def test_empty_legacy_work_refuses_before_attempt_changes(self):
        wid = await self.conn.fetchval("INSERT INTO being.work(side,state,owner,lease_until) VALUES "
                                      "('outside','running','worker',clock_timestamp()) RETURNING id")
        before = await self.conn.fetchrow('SELECT * FROM being.work WHERE id=$1', wid)
        with self.assertRaises(OutsideWorkConflict):
            await self.claim()
        self.assertEqual(await self.conn.fetchrow('SELECT * FROM being.work WHERE id=$1', wid), before)

    async def test_claim_handler_returns_visible_conflict_for_legacy_head(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from apis.being import app as api
        await self.enqueue('legacy', kind='inside')
        request = SimpleNamespace(method='POST', headers={}, url=SimpleNamespace(path='/work/claim', query=''),
            body=AsyncMock(return_value=b'{"owner":"worker","wait":0}'), is_disconnected=AsyncMock(return_value=False),
            app=SimpleNamespace(state=SimpleNamespace(
                config=SimpleNamespace(verifier=SimpleNamespace(verify=lambda *args: 'outside'),
                                       runtime={'api_max_wait_s': 1, 'work_lease_s': 60}),
                dialogue=SimpleNamespace(changed=asyncio.Condition(), version=0))))
        async def run(request, side, operation):
            self.assertEqual(side, 'outside')
            async with self.conn.transaction():
                return await operation(self.conn)
        with patch.object(api, '_run', run):
            response = await api.claim_work(request)
        self.assertEqual(response.status_code, 409)
        self.assertIn('owner reconciliation required', json.loads(response.body)['error'])
        self.assertEqual(await self.conn.fetchval('SELECT count(*) FROM being.work'), 0)

    async def test_concurrent_claimants_have_one_holder_and_takeover_preserves_event(self):
        first = await self.enqueue('first')
        await self.enqueue('later')
        other = await asyncpg.connect(host=self.sock, user='postgres', database='postgres')
        try:
            results = await asyncio.gather(self.claim('one'), self.claim('two', conn=other))
            claimed = [(work, events) for work, events in results if work is not None]
            self.assertEqual(len(claimed), 1)
            work, events = claimed[0]
            self.assertEqual([e['id'] for e in events], [first])
            await self.conn.execute("UPDATE being.work SET lease_until=clock_timestamp()-interval '1 second' WHERE id=$1",
                                    work['id'])
            resumed, events = await self.claim('takeover')
            self.assertEqual((resumed['id'], resumed['attempt'], resumed['owner']), (work['id'], 2, 'takeover'))
            self.assertEqual([e['id'] for e in events], [first])
            self.assertEqual(await self.conn.fetchval('SELECT count(*) FROM being.queue WHERE work_id IS NULL'), 1)
        finally:
            await other.close()
