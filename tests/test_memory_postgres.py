"""Real memory migration, indexing and pgvector queries on a disposable socket-only cluster.

Requires local PostgreSQL tools and pgvector. Matrix authority and embedding values
are deterministic fakes; the storage role, schema, index, SQL and HTTP path are real.
"""
from tests.being_registry_fixture import StaticRegistry
import asyncio
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import asyncpg
import httpx
from starlette.applications import Starlette
from starlette.routing import Route

from apis.memory.app import EmbeddingOperationPending, Memory, dialogue_index, dialogue_search, search
from apis.model import allowances as model_allowances, tools as tool_ledger
from apis.model.allowances import Refused
from tests.test_model_allowances import Database, REPO

ROOM, PRIVATE = '!own:example', '!private:example'


def event(key, text, sender='@human:example', thread=None):
    content = {'body': text}
    if thread is not None:
        content['m.relates_to'] = {'rel_type': 'm.thread', 'event_id': thread,
                                  'm.in_reply_to': {'event_id': '$parent'}}
    return {'event_id': key, 'type': 'm.room.message', 'sender': sender,
            'origin_server_ts': 1794000000000, 'content': content}


def embedding(first=1, second=0):
    return [first, second] + [0] * 1022


class MemoryPostgres(Database):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        try:
            subprocess.run([shutil.which('psql'), '-X', '-v', 'ON_ERROR_STOP=1', '-h', cls.sock,
                            '-U', 'postgres', '-d', 'postgres', '-f', str(REPO/'apis/memory/db/001_memory.sql')],
                           check=True, capture_output=True)
            subprocess.run([shutil.which('psql'), '-X', '-v', 'ON_ERROR_STOP=1', '-h', cls.sock,
                            '-U', 'postgres', '-d', 'zaum_memory', '-f',
                            str(REPO/'apis/memory/db/002_embedding_operations.sql')], check=True, capture_output=True)
            psql = [shutil.which('psql'), '-X', '-v', 'ON_ERROR_STOP=1', '-h', cls.sock, '-U', 'postgres']
            subprocess.run(psql + ['-d', 'postgres', '-c',
                                   "CREATE ROLE prime NOLOGIN; CREATE ROLE prime_outside NOLOGIN; "
                                   "CREATE ROLE prime_reader NOLOGIN"], check=True, capture_output=True)
            subprocess.run(psql + ['-d', 'postgres', '-c', 'CREATE DATABASE prime OWNER prime'],
                           check=True, capture_output=True)
            subprocess.run(psql + ['-d', 'prime', '-c',
                                   "CREATE SCHEMA being AUTHORIZATION prime; SET ROLE prime; "
                                   "CREATE TABLE being.migrations (name text PRIMARY KEY); "
                                   "CREATE TABLE being.dialogue (id bigint PRIMARY KEY, session_id bigint, "
                                   "speaker text NOT NULL, body text NOT NULL, created_at timestamptz NOT NULL); "
                                   "ALTER TABLE being.dialogue ENABLE ROW LEVEL SECURITY; "
                                   "CREATE POLICY read_all ON being.dialogue FOR SELECT "
                                   "TO prime, prime_outside USING (true); RESET ROLE"],
                           check=True, capture_output=True)
            subprocess.run(psql + ['-d', 'prime', '-f',
                                   str(REPO/'beings/prime/db/015_memory_dialogue_reader.sql')],
                           check=True, capture_output=True)
        except BaseException:
            super().tearDownClass()
            raise

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.model_api_pool = self.pool
        admin = await asyncpg.connect(host=self.sock, user='postgres', database='postgres')
        await admin.execute("ALTER ROLE zaum_memory NOINHERIT")
        await admin.execute(f"GRANT CONNECT ON DATABASE {self.db} TO zaum_memory")
        await admin.execute("GRANT zaum_memory_service TO zaum_memory")
        await admin.close()
        async def ledger_role(conn):
            await conn.execute('SET ROLE zaum_memory_service')
        self.ledger_pool = await asyncpg.create_pool(host=self.sock, user='zaum_memory', database=self.db,
                                                     min_size=1, max_size=2, init=ledger_role)
        for being, side in (('prime', 'inside'), ('prime', 'outside'), ('memory-indexer', 'service')):
            aid = await self.allowance('10', being=being, side=side, owned=None)
            await self.owner.execute("UPDATE models.allowances SET tool_limits = $2::jsonb WHERE id = $1", aid,
                                     json.dumps({'embedding': {'calls_per_hour': 100, 'seconds_per_hour': 100000}}))
        self.pool = await asyncpg.create_pool(host=self.sock, user='zaum_memory', database='zaum_memory',
                                             min_size=1, max_size=2)
        source_admin = await asyncpg.connect(host=self.sock, user='postgres', database='prime')
        await source_admin.execute("CREATE TABLE IF NOT EXISTS being.archive (id bigint PRIMARY KEY, body text NOT NULL); "
                                   "TRUNCATE being.dialogue; INSERT INTO being.dialogue VALUES "
                                   "(1,NULL,'inside','Earlier receiver outage, with no data for an hour.',"
                                   "'2026-11-17T20:00:00Z'), "
                                   "(2,NULL,'outside','Latest observation is stale.','2026-11-17T21:00:00Z'), "
                                   "(3,7,'inside','Legacy session content is a separate thread.','2026-11-17T22:00:00Z')")
        await source_admin.close()
        async def source_role(conn):
            await conn.execute('SET ROLE prime_memory_reader')
        self.dialogue_pool = await asyncpg.create_pool(host=self.sock, user='zaum_memory', database='prime',
                                                       min_size=1, max_size=2, init=source_role)
        await self.pool.execute('TRUNCATE memory.chunks, memory.searches, memory.embedding_operation_chunks, '
                                'memory.embedding_operations RESTART IDENTITY')
        self.beings = self.dir/'beings'
        (self.beings/'prime').mkdir(parents=True, exist_ok=True)
        self.grants = self.beings/'prime'/'memory-access.json'
        self.grants.write_text(json.dumps({
            'inside': {'matrix_id': '@inside:example', 'rooms': [ROOM, PRIVATE]},
            'outside': {'matrix_id': '@outside:example', 'rooms': [ROOM]}}))
        self.side = 'outside'
        self.memory = object.__new__(Memory)
        self.memory.beings, self.memory.pool, self.memory.ledger_pool = self.beings, self.pool, self.ledger_pool
        self.memory.known_beings = {'prime', 'e2e_inside'}
        self.memory.dialogue_databases = {'prime': 'prime'}
        self.memory.dialogue_pools = {'prime': self.dialogue_pool}
        self.memory.dialogue_pool_lock = asyncio.Lock()
        self.memory.cfg = {'search_count_most': 10, 'search_count': 3, 'query_instruction': 'query:',
                           'chunk_chars': 80, 'embed_batch': 2, 'embedding_model': 'fixture-vector',
                           'embeddings_url': 'http://embedding.test/v1/embeddings',
                           'embedding_limits': {'timeout_s': 1}}
        self.auth_being = 'prime'
        self.memory.callers = SimpleNamespace(verify=lambda *args: (self.auth_being, self.side))
        self.memory.rooms_of = AsyncMock(return_value={ROOM: 'Own', PRIVATE: 'Private'})
        async def embed(texts):
            return [embedding(0, 1) if text == 'far' else embedding() for text in texts]
        self.memory.embed = AsyncMock(side_effect=embed)
        app = Starlette(routes=[Route('/search', search, methods=['POST']),
                                Route('/dialogue/index', dialogue_index, methods=['POST']),
                                Route('/dialogue/search', dialogue_search, methods=['POST'])])
        app.state.memory = self.memory
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://memory.test')

    async def asyncTearDown(self):
        await self.http.aclose()
        await self.dialogue_pool.close()
        await self.pool.close()
        await self.ledger_pool.close()
        await self.model_api_pool.close()
        await self.owner.close()

    async def test_notebook_notes_and_summaries_index_normally_but_remain_private(self):
        note = event('$note', 'Violet herons nest in the copper observatory.', '@inside:example')
        note['content']['zaum.notebook'] = {'kind':'note','work_id':7}
        summary = event('$summary', 'The purple bird has an observatory nest.', '@inside:example')
        summary['content']['zaum.notebook'] = {'kind':'summary','covers':['$note']}
        self.assertEqual(await self.memory.store(PRIVATE,[note,summary]),2)
        self.side='inside'
        result=await self.http.post('/search',json={'query':'bird nest','scope':{'room_id':PRIVATE},'operation':'notebook:inside'})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual({m['event_id'] for m in result.json()['found']},{'$note','$summary'})
        self.side='outside'
        result=await self.http.post('/search',json={'query':'bird nest','operation':'notebook:outside'})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['found'],[])
        aid = await self.allowance('10', being='e2e_inside', side='inside', owned=None)
        await self.owner.execute("UPDATE models.allowances SET tool_limits=$2::jsonb WHERE id=$1", aid,
            json.dumps({'embedding': {'calls_per_hour': 100, 'seconds_per_hour': 100000}}))
        self.auth_being='e2e_inside';self.side='inside'
        (self.beings/'e2e_inside').mkdir(exist_ok=True)
        (self.beings/'e2e_inside'/'memory-access.json').write_text(json.dumps({'inside':{'matrix_id':'@e2e_inside:example','rooms':[ROOM]}}))
        result=await self.http.post('/search',json={'query':'bird nest','operation':'notebook:other'})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['found'],[])

    async def test_real_cosine_ranking_excludes_ungranted_room_and_records_side(self):
        self.assertEqual(await self.pool.fetchval('SELECT current_user'), 'zaum_memory')
        self.assertFalse(await self.pool.fetchval('SELECT rolsuper FROM pg_roles WHERE rolname=current_user'))
        await self.memory.store(ROOM, [event('$near', 'near'), event('$far', 'far')])
        await self.memory.store(PRIVATE, [event('$private', 'secret')])
        response = await self.http.post('/search', json={'query': 'nearest', 'operation': 'search:nearest'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([r['event_id'] for r in data['found']], ['$near', '$far'])
        self.assertEqual([r['similarity'] for r in data['found']], [1.0, 0.0])
        self.assertEqual(data['indexed'], 2)
        self.assertEqual(data['found'][0]['embedded_by'], 'fixture-vector')
        row = await self.pool.fetchrow('SELECT * FROM memory.searches')
        self.assertEqual((row['being'], row['side'], row['rooms']), ('prime', 'outside', [ROOM]))
        self.assertEqual(row['returned'], [1, 2])

    async def test_signed_dialogue_memory_indexes_and_searches_only_its_own_store(self):
        self.assertEqual(await self.dialogue_pool.fetchval('SELECT current_user'), 'prime_memory_reader')
        self.assertFalse(await self.dialogue_pool.fetchval(
            "SELECT has_table_privilege(current_user, 'being.archive', 'SELECT')"))
        indexed = await self.http.post('/dialogue/index', json={})
        self.assertEqual(indexed.status_code, 200, indexed.text)
        self.assertEqual(indexed.json(), {'as': 'prime:outside', 'source': 'own-dialogue', 'stored_chunks': 2})
        embed_calls = self.memory.embed.await_count
        replay = await self.http.post('/dialogue/index', json={})
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()['stored_chunks'], 0)
        self.assertEqual(self.memory.embed.await_count, embed_calls)
        forged = await self.http.post('/dialogue/index', json={'messages': [
            {'event_id': '$dialogue-3', 'speaker': 'inside', 'sent_at': '2026-11-17T23:00:00Z',
             'body': 'Fabricated high ranking message.'}]})
        self.assertEqual(forged.status_code, 400)
        self.assertEqual(self.memory.embed.await_count, embed_calls)

        response = await self.http.post('/dialogue/search', json={
            'operation': 'search:own-dialogue', 'query': 'receiver outage', 'count': 2,
            'exclude_event_ids': ['$dialogue-2']})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['as'], 'prime:outside')
        self.assertEqual(data['source'], 'own-dialogue')
        self.assertEqual([row['event_id'] for row in data['found']], ['$dialogue-1'])
        self.assertEqual(data['found'][0]['sender'], 'prime:inside')
        search_embeds = self.memory.embed.await_count
        replayed = await self.http.post('/dialogue/search', json={
            'operation': 'search:own-dialogue', 'query': 'receiver outage', 'count': 2,
            'exclude_event_ids': ['$dialogue-2']})
        self.assertEqual(replayed.status_code, 200)
        self.assertEqual(replayed.json(), data)
        self.assertEqual(self.memory.embed.await_count, search_embeds)
        changed_query = await self.http.post('/dialogue/search', json={
            'operation': 'search:own-dialogue', 'query': 'different query', 'count': 2,
            'exclude_event_ids': ['$dialogue-2']})
        self.assertEqual(changed_query.status_code, 409)
        self.assertEqual(self.memory.embed.await_count, search_embeds)

        # The signed principal selects the namespace. Neither endpoint accepts a caller-selected being or room.
        forged = await self.http.post('/dialogue/search', json={
            'operation': 'search:forged', 'query': 'receiver', 'count': 2, 'being': 'prime'})
        self.assertEqual(forged.status_code, 400)
        matrix_source = await self.http.post('/search', json={
            'operation': 'search:matrix-boundary', 'query': 'receiver',
            'scope': {'room_id': 'being-dialogue:prime'}})
        self.assertEqual(matrix_source.status_code, 400)

        self.auth_being = 'e2e_inside'
        isolated = await self.http.post('/dialogue/search', json={
            'operation': 'search:e2e-own-dialogue', 'query': 'receiver outage', 'count': 2})
        self.assertEqual(isolated.status_code, 400)
        self.assertIn('no authoritative dialogue database', isolated.json()['error'])
        unconfigured_source = await self.http.post('/dialogue/index', json={})
        self.assertEqual(unconfigured_source.status_code, 400)
        row = await self.pool.fetchrow('SELECT * FROM memory.searches')
        self.assertEqual((row['being'], row['side'], row['rooms']),
                         ('prime', 'outside', ['being-dialogue:prime']))
        self.assertEqual(row['returned'], [1])

    async def test_uncertain_own_dialogue_embedding_is_not_automatically_repeated(self):
        source_admin = await asyncpg.connect(host=self.sock, user='postgres', database='prime')
        await source_admin.execute("INSERT INTO being.dialogue VALUES (9,NULL,'inside',"
                                   "'An older but important aircraft report.','2026-11-17T19:00:00Z')")
        await source_admin.close()
        self.memory.embed = AsyncMock(side_effect=RuntimeError('fixture embedding timeout'))
        first = await self.http.post('/dialogue/index', json={})
        self.assertEqual(first.status_code, 503)
        self.assertEqual(first.json()['embedding'], 'uncertain')
        self.assertEqual(self.memory.embed.await_count, 1)
        self.memory.embed = AsyncMock(return_value=[embedding()])
        retry = await self.http.post('/dialogue/index', json={})
        self.assertEqual(retry.status_code, 503)
        self.assertEqual(retry.json()['embedding'], 'uncertain')
        self.memory.embed.assert_not_awaited()

    async def test_dialogue_index_pages_more_than_one_hundred_authoritative_rows(self):
        source_admin = await asyncpg.connect(host=self.sock, user='postgres', database='prime')
        try:
            await source_admin.executemany(
                "INSERT INTO being.dialogue (id, session_id, speaker, body, created_at) VALUES ($1,NULL,'inside',$2,$3)",
                [(i, f'Fixture message {i}', datetime(2026, 11, 17, 19, tzinfo=timezone.utc))
                 for i in range(10, 111)])
        finally:
            await source_admin.close()
        self.memory.cfg['embed_batch'] = 100
        response = await self.http.post('/dialogue/index', json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['stored_chunks'], 103)
        self.assertEqual(await self.pool.fetchval("SELECT count(*) FROM memory.chunks "
                                                  "WHERE room_id='being-dialogue:prime'"), 103)

    async def test_search_retry_replays_saved_result_and_rejects_changed_input(self):
        await self.memory.store(ROOM, [event('$saved', 'saved result')])
        request = {'query': 'nearest', 'operation': 'search:durable-replay'}
        first = await self.http.post('/search', json=request)
        self.assertEqual(first.status_code, 200)
        embeds = self.memory.embed.await_count
        second = await self.http.post('/search', json=request)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json(), first.json())
        self.assertEqual(self.memory.embed.await_count, embeds)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM memory.searches'), 1)
        changed = await self.http.post('/search', json={**request, 'query': 'different'})
        self.assertEqual(changed.status_code, 409)
        self.assertEqual(self.memory.embed.await_count, embeds)
        self.memory.cfg['embedding_model'] = 'changed-fixture-model'
        changed_model = await self.http.post('/search', json=request)
        self.assertEqual(changed_model.status_code, 409)
        self.assertEqual(self.memory.embed.await_count, embeds)

    async def test_expired_search_allowance_refuses_before_embedding(self):
        await self.owner.execute("UPDATE models.allowances SET expires_at = clock_timestamp() - interval '1 second' "
                                 "WHERE being = 'prime' AND side = 'outside' AND scope = 'standing'")
        response = await self.http.post('/search', json={'query': 'nearest', 'operation': 'search:no-allowance'})
        self.assertEqual(response.status_code, 402)
        self.assertEqual(self.memory.embed.await_count, 0)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM memory.embedding_operations'), 0)

    async def test_stopped_allowance_between_admit_and_start_is_refused_and_can_retry(self):
        original_start = tool_ledger.start
        stopped = {}

        async def stop_before_start(conn, *, being, side, admission_id):
            status = await tool_ledger.status(conn, being=being, side=side, admission_id=admission_id)
            stopped['allowance'] = status['allowance']
            receipt = await model_allowances.control_stop(
                self.owner, status['allowance'], operation='test:stop-before-start', actor='owner',
                surface='test', why='exercise pre-dispatch refusal')
            stopped['receipt'] = receipt['id']
            return await original_start(conn, being=being, side=side, admission_id=admission_id)

        request = {'query': 'nearest', 'operation': 'search:stop-before-start'}
        with patch.object(tool_ledger, 'start', side_effect=stop_before_start):
            refused = await self.http.post('/search', json=request)
        self.assertEqual(refused.status_code, 402)
        self.assertEqual(self.memory.embed.await_count, 0)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM memory.embedding_operations'), 0)
        self.assertEqual(await self.owner.fetchval("SELECT state FROM models.tool_admissions WHERE being = 'prime' "
                                                   "AND operation LIKE 'memory:v1:%'"), 'admitted')

        await model_allowances.control_reopen(
            self.owner, stopped['allowance'], stopped['receipt'], operation='test:reopen-after-start-refusal',
            actor='owner', surface='test', why='exercise retry after explicit reopen')
        retried = await self.http.post('/search', json=request)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(self.memory.embed.await_count, 1)

    async def test_indexer_requires_its_own_installation_allowance(self):
        await self.owner.execute("DELETE FROM models.allowances WHERE being = 'memory-indexer' AND side = 'service'")
        with self.assertRaises(Refused):
            await self.memory.store(ROOM, [event('$unfunded-index', 'no embedding without service allowance')])
        self.assertEqual(self.memory.embed.await_count, 0)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM memory.embedding_operations'), 0)

    async def test_thread_null_sender_filters_and_revocation_use_real_sql(self):
        await self.memory.store(ROOM, [event('$plain', 'plain'), event('$thread', 'thread', thread='$root'),
                                       event('$other', 'other', sender='@peer:example', thread='$root')])
        for index, (scope, expected) in enumerate([({'room_id': ROOM, 'thread': None}, '$plain'),
                                                   ({'room_id': ROOM, 'thread': '$root', 'sender': '@human:example'}, '$thread')]):
            response = await self.http.post('/search', json={'query': 'find', 'scope': scope,
                                                              'operation': f'search:scope:{index}'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual([r['event_id'] for r in response.json()['found']], [expected])
            self.assertEqual(response.json()['indexed'], 1)
        calls = self.memory.embed.await_count
        self.grants.write_text('{}')
        self.assertEqual((await self.http.post('/search', json={'query': 'find', 'operation': 'search:revoked'})).status_code, 403)
        self.assertEqual(self.memory.embed.await_count, calls)
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM memory.searches'), 2)

    async def test_indexing_replay_preserves_chunks_and_raw_provenance(self):
        original = event('$long', 'A long observation. ' * 12, thread='$root')
        count = await self.memory.store(ROOM, [original])
        self.assertGreater(count, 1)
        self.assertEqual(await self.memory.store(ROOM, [original]), 0)
        rows = await self.pool.fetch('SELECT * FROM memory.chunks ORDER BY chunk_no')
        self.assertEqual([r['chunk_no'] for r in rows], list(range(count)))
        self.assertTrue(all(r['of_chunks'] == count and r['thread'] == '$root' and
                            r['reply_to'] == '$parent' and r['event_id'] == '$long' for r in rows))

    async def test_second_index_pass_embeds_only_chunks_for_new_events(self):
        old, new = event('$old', 'old observation'), event('$new', 'new observation')
        self.assertEqual(await self.memory.store(ROOM, [old]), 1)
        self.memory.embed.reset_mock()
        self.assertEqual(await self.memory.store(ROOM, [old, new]), 1)
        self.memory.embed.assert_awaited_once_with(['new observation'])

    async def test_chunk_rebatching_cannot_retry_an_uncertain_chunk_under_a_new_key(self):
        original = event('$rebatch', 'Long observation with details. ' * 15)
        async def fail_later(texts):
            if self.memory.embed.await_count == 2:
                raise RuntimeError('embedding interrupted')
            return [embedding() for _ in texts]
        self.memory.embed = AsyncMock(side_effect=fail_later)
        with self.assertRaises(EmbeddingOperationPending):
            await self.memory.store(ROOM, [original])
        self.memory.embed = AsyncMock(side_effect=lambda texts: [embedding() for _ in texts])
        self.memory.cfg['embed_batch'] = 3  # deliberately changes the exact set the next pass would batch
        with self.assertRaisesRegex(EmbeddingOperationPending, 'held by uncertain operation'):
            await self.memory.store(ROOM, [original, event('$neighbor', 'neighbor')])
        self.memory.embed.assert_not_awaited()

    async def test_saved_result_settles_after_lost_ledger_ack_without_reembedding(self):
        original_finish = tool_ledger.finish
        lose_once = True

        async def finish_then_lose_ack(conn, **kwargs):
            nonlocal lose_once
            result = await original_finish(conn, **kwargs)
            if lose_once and kwargs['outcome'] == 'known':
                lose_once = False
                raise ConnectionError('ledger acknowledgement lost after commit')
            return result

        self.memory.embed = AsyncMock(return_value=[embedding()])
        with patch.object(tool_ledger, 'finish', side_effect=finish_then_lose_ack):
            with self.assertRaisesRegex(ConnectionError, 'acknowledgement lost'):
                await self.memory.store(ROOM, [event('$settle', 'settle me')])
            self.assertEqual(await self.pool.fetchval("SELECT state FROM memory.embedding_operations "
                                                      "WHERE state = 'stored'"), 'stored')
            await self.memory.settle_stored_embeddings()
        self.assertEqual(self.memory.embed.await_count, 1)
        self.assertEqual(await self.pool.fetchval("SELECT state FROM memory.embedding_operations "
                                                  "WHERE operation LIKE 'memory:v1:%'"), 'finished')

    async def test_saved_result_conflicting_with_owner_lost_reconciliation_stays_visible(self):
        original_finish = tool_ledger.finish
        reconcile_once = True

        async def reconcile_lost_before_finish(conn, *, being, side, admission_id, outcome, usd=None):
            nonlocal reconcile_once
            if reconcile_once:
                reconcile_once = False
                await tool_ledger.reconcile(
                    self.owner, being=being, side=side, admission_id=admission_id, resolution='lost',
                    operation='test:reconcile-lost-result', actor='owner', surface='test',
                    reason='exercise contradictory owner disposition')
            return await original_finish(conn, being=being, side=side, admission_id=admission_id,
                                         outcome=outcome, usd=usd)

        self.memory.embed = AsyncMock(return_value=[embedding()])
        with patch.object(tool_ledger, 'finish', side_effect=reconcile_lost_before_finish):
            with self.assertRaisesRegex(EmbeddingOperationPending, 'conflicts with owner reconciliation'):
                await self.memory.store(ROOM, [event('$lost-reconcile', 'saved source')])
            self.assertEqual(await self.pool.fetchval("SELECT state FROM memory.embedding_operations "
                                                      "WHERE state = 'stored'"), 'stored')
            with self.assertRaisesRegex(EmbeddingOperationPending, 'conflicts with owner reconciliation'):
                await self.memory.settle_stored_embeddings()
        self.assertEqual(self.memory.embed.await_count, 1)

    async def test_short_embedding_batch_cannot_claim_missing_chunks_were_stored(self):
        self.memory.embed = AsyncMock(return_value=[embedding()])
        with self.assertRaisesRegex(EmbeddingOperationPending, 'uncertain outcome'):
            await self.memory.store(ROOM, [event('$one', 'one'), event('$two', 'two')])
        self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM memory.chunks'), 0)

    async def test_uncertain_embedding_batch_is_not_dispatched_again_automatically(self):
        original = event('$partial', 'Long observation with details. ' * 15)
        async def fail_later(texts):
            if self.memory.embed.await_count == 2:
                raise RuntimeError('embedding interrupted')
            return [embedding() for _ in texts]
        self.memory.embed = AsyncMock(side_effect=fail_later)
        with self.assertRaisesRegex(EmbeddingOperationPending, 'uncertain outcome'):
            await self.memory.store(ROOM, [original])
        calls_after_uncertain = self.memory.embed.await_count
        partial = await self.pool.fetchval('SELECT count(*) FROM memory.chunks')
        self.assertEqual(partial, 2)
        self.memory.embed = AsyncMock(side_effect=lambda texts: [embedding() for _ in texts])
        with self.assertRaisesRegex(EmbeddingOperationPending, 'needs inspection'):
            await self.memory.store(ROOM, [original])
        self.assertEqual(self.memory.embed.await_count, 0)
        self.assertGreater(calls_after_uncertain, 0)
        rows = await self.pool.fetch('SELECT chunk_no, of_chunks FROM memory.chunks ORDER BY chunk_no')
        self.assertLess(len(rows), rows[0]['of_chunks'])
        self.assertEqual(await self.pool.fetchval("SELECT count(*) FROM memory.embedding_operations WHERE state = 'uncertain'"), 1)

    async def test_embedding_indices_cannot_misattribute_texts(self):
        self.memory.embed = Memory.embed.__get__(self.memory)
        self.memory.cfg['embedding_limits'] = {'max_texts': 8, 'max_input_bytes': 10000,
            'max_response_bytes': 100000, 'timeout_s': 1}
        response = None
        self.memory.embedder = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response))
        self.addAsyncCleanup(self.memory.embedder.aclose)
        for index, indices in enumerate(([0, 0], [1, 2], [0])):
            response = httpx.Response(200, json={
                'data': [{'index': i, 'embedding': embedding()} for i in indices]})
            with self.assertRaisesRegex(EmbeddingOperationPending, 'uncertain outcome'):
                await self.memory.store(ROOM, [event(f'$first-{index}', 'first'), event(f'$second-{index}', 'second')])
            self.assertEqual(await self.pool.fetchval('SELECT count(*) FROM memory.chunks'), 0)
        response = httpx.Response(200, json={'data': [
            {'index': 1, 'embedding': embedding(0, 1)}, {'index': 0, 'embedding': embedding()}]})
        self.assertEqual(await self.memory.store(ROOM, [event('$valid-first', 'first'),
                                                        event('$valid-second', 'second')]), 2)
        rows = await self.pool.fetch("SELECT event_id, embedding::text FROM memory.chunks ORDER BY id")
        self.assertEqual(rows[0]['event_id'], '$valid-first')
        self.assertTrue(rows[0]['embedding'].startswith('[1,0,'))
        self.assertEqual(rows[1]['event_id'], '$valid-second')
        self.assertTrue(rows[1]['embedding'].startswith('[0,1,'))

    async def test_zaum_broker_real_ledger_replay_and_conflict(self):
        from tests.test_zaum_api import application, AUTH
        from inside.memory_tool import SEARCH_MEMORY
        from inside.extensions import definition_sha256
        from contextlib import asynccontextmanager
        self.memory.close = AsyncMock()
        class Grants:
            @asynccontextmanager
            async def acquire(inner):
                yield inner
            @asynccontextmanager
            async def transaction(inner, **kwargs):
                yield
            async def fetch(inner, *args):
                return [{'tool': 'search_memory', 'definition_sha256': definition_sha256(SEARCH_MEMORY)}]
            async def fetchval(inner, *args):
                return 7
        app = application(matrix=lambda r: httpx.Response(200, json={'user_id': '@inside:example'}))
        app.state.auth.insides = StaticRegistry({'@inside:example': 'prime'})
        app.state.reads = SimpleNamespace(configuration=lambda p: {'matrix_id': p.subject},
            pool=AsyncMock(return_value=Grants()), memory=AsyncMock(return_value=self.memory))
        app.state.reads.context_resources = AsyncMock(return_value=({'matrix_id':'@inside:example'},Grants(),None,None))
        body = {'query': 'nearest', 'count': 1, 'scope': {'room_id': ROOM},
                'operation': 'broker-test', 'work_ref': 'work:7'}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as api:
            # A pre-cutover saved memory result must replay through the broker.
            first = await api.post('/v1/memory/search', headers=AUTH, json=body)
            self.assertEqual(first.status_code, 200, first.text)
            again = await api.post('/v1/tools/search_memory/calls', headers=AUTH, json=body)
            self.assertEqual(again.json(), first.json())
            self.memory.embed.assert_awaited_once()
            conflict = await api.post('/v1/tools/search_memory/calls', headers=AUTH, json={**body, 'query': 'changed'})
            self.assertEqual(conflict.status_code, 409)
            changed_work = await api.post('/v1/tools/search_memory/calls', headers=AUTH,
                                          json={**body, 'work_ref': 'work:8'})
            self.assertEqual(changed_work.status_code, 409)
            rows = await self.owner.fetch("SELECT * FROM models.tool_admissions WHERE work_ref='work:7'")
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0]['being'], rows[0]['side'], rows[0]['kind'], rows[0]['state']),
                             ('prime', 'inside', 'embedding', 'finished'))
            self.assertIsNotNone(rows[0]['envelope_id'])
            self.assertIsNone(rows[0]['reservation_id'])
            from apis.model import envelope
            await envelope.stop(self.owner, operation='stop-test', actor='test', surface='test', reason='fixture')
            stopped = await api.post('/v1/tools/search_memory/calls', headers=AUTH,
                                     json={**body, 'operation': 'stopped-envelope'})
            self.assertEqual(stopped.status_code, 402)
            self.assertEqual(stopped.json()['type'], 'urn:zaum:problem:funding-refused')
            self.memory.embed.assert_awaited_once()

    async def test_pair_import_moves_embeddings_once_and_search_returns_matrix_id(self):
        import importlib.util
        from unittest.mock import patch
        from apis.memory.app import vector
        spec = importlib.util.spec_from_file_location('pair_importer', REPO / 'deploy/matrix-pair/import_history.py')
        importer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(importer)
        old = await self.pool.fetchval("INSERT INTO memory.chunks "
            "(room_id,event_id,chunk_no,of_chunks,sender,sent_at,text,model,embedding) "
            "VALUES ('being-dialogue:prime','$being-dialogue:prime:1',0,1,'prime:outside',"
            "'2026-11-01T00:00:00Z','pair memory','fixture-vector',$1::vector) RETURNING id", vector(embedding()))
        pair = {'room': ROOM, 'inside': '@inside:example', 'outside': '@outside:example', 'indexer': '@memory:example'}
        rows = [dict(id=1,seq=1,speaker='outside',body='pair memory',created_at='2026-11-01T00:00:00Z')]
        mapping = {'$dialogue-1': '$mapped'}
        def sql(db, statement):
            return subprocess.run(['psql', '-XAt', '-v', 'ON_ERROR_STOP=1', '-h', self.sock,
                '-U', 'postgres', '-d', db, '-c', statement], check=True, capture_output=True, text=True).stdout
        with patch.object(importer, 'sql', sql):
            for _ in range(2):
                importer.migrate_memory(self.dir, pair, mapping, rows, 80)
        # A fresh index pass sees the new event ID, so does not embed a second copy.
        assert await self.memory.store(ROOM, [event('$mapped', 'pair memory', '@outside:example')]) == 0
        self.memory.embed.assert_not_awaited()
        assert await self.pool.fetchval('SELECT count(*) FROM memory.chunks') == 1
        assert await self.pool.fetchval('SELECT id FROM memory.chunks') == old
        assert await self.pool.fetchval('SELECT event_id FROM memory.chunks') == '$mapped'
        result = await self.http.post('/search', json={'query': 'pair memory', 'count': 3,
            'operation': 'pair-import-search', 'scope': {'room_id': ROOM}})
        assert result.status_code == 200, result.text
        assert [row['event_id'] for row in result.json()['found']] == ['$mapped']
        assert result.json()['found'][0]['sender'] == pair['outside']
        assert result.json()['found'][0]['room_id'] == ROOM
