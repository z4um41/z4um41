"""Apply the actual cross-database migration and check context reads under zaum_api."""
import asyncio
import json
import shutil
from pathlib import Path

import asyncpg
import pytest
from rehearsal.cluster import Cluster
from api.context_store import ContextStore
from api.problems import Failure

REPO = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not all(shutil.which(x) for x in ('initdb', 'pg_ctl', 'psql')),
                                reason='PostgreSQL tools required')


@pytest.fixture(scope='module')
def cluster():
    cluster = Cluster()
    try:
        cluster.models()
        cluster.being('prime')
        for path in sorted((REPO / 'beings/prime/db').glob('*.sql')):
            text = path.read_text().replace('prime', 'e2e_inside')
            if cluster.server_version() < 16:
                text = text.replace(' WITH INHERIT FALSE, SET TRUE', '')
            birth = path.name.startswith('000')
            cluster.psql(text, database='postgres' if birth else 'e2e_inside', single=not birth)
        memory = (REPO / 'apis/memory/db/001_memory.sql').read_text().replace(
            'CREATE ROLE zaum_memory LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;', '')
        cluster.psql(memory, single=False)
        cluster.psql((REPO / 'apis/memory/db/002_embedding_operations.sql').read_text(), database='zaum_memory')
        cluster.psql((REPO / 'api/db/001_service_role.sql').read_text(), database='zaum_models')
        cluster.psql((REPO / 'api/db/002_context_memory.sql').read_text(), single=False)
        cluster.psql((REPO / 'api/db/003_brokered_tools.sql').read_text(), single=False)
        cluster.psql((REPO / 'api/db/004_status.sql').read_text(), single=False)
        for migration in ('005_outside_identity','006_being_registry','007_conversation_birth','009_shared_inside_store','010_child_processes'):
            cluster.psql((REPO/'api/db'/f'{migration}.sql').read_text(), database='zaum_models')
        for being in ('prime', 'e2e_inside'):
            cluster.psql("INSERT INTO being.work (side,state) VALUES ('inside','running'),('outside','running'); "
                "INSERT INTO being.queue (side,source_key,kind,payload,work_id,taken_on_attempt) VALUES "
                "('inside','matrix:$one','matrix','{\"room_id\":\"!own:example\",\"event_id\":\"$one\",\"body\":\"wake\"}',1,1), "
                "('outside','private','matrix','{}',2,1);", database=being)
        yield cluster
    finally:
        cluster.stop()


def test_migration_limits_work_and_summary_access(cluster):
    assert cluster.psql("SELECT name FROM models.migrations WHERE name='002_context_memory'",
                        database='zaum_models').strip() == '002_context_memory'
    async def check():
        pool = await asyncpg.create_pool(cluster.dsn('zaum_api', 'prime'), min_size=1, max_size=2)
        try:
            store = ContextStore(pool)
            events = await store.work(1, ['matrix:$one'])
            assert events[0]['body'] == 'wake'
            for work_id, sources in ((2, ['private']), (1, ['private']), (1, ['matrix:$one', 'matrix:$one'])):
                with pytest.raises(Failure):
                    await store.work(work_id, sources)
            result = await asyncio.to_thread(store.add_summary, 'fixture:summary', 1, ['$one'], 'summary')
            assert result['stored']
            assert (await asyncio.to_thread(store.summaries, 'fixture:summary'))[0]['text'] == 'summary'
            async with pool.acquire() as conn:
                assert await conn.fetchval('SELECT count(*) FROM being.work') == 1
                assert await conn.fetchval('SELECT count(*) FROM being.queue') == 1
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute("INSERT INTO being.summaries(side,scope,level,covers,text) "
                                       "VALUES ('outside','private',1,'[1]','forbidden')")
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute("UPDATE being.work SET note='forbidden' WHERE id=1")
        finally:
            await pool.close()
    asyncio.run(check())


def test_context_assembly_and_embedding_use_api_roles_and_work_attribution(cluster, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from api.context import assemble
    from api.auth import Principal
    from api.memory import SearchMemory
    import api.context as context_module

    cluster.psql("INSERT INTO models.allowances (being,side,scope,budget_usd,set_by,reason,tool_limits) "
        "VALUES ('prime','inside','standing',0,'test','fixture', "
        "'{\"embedding\":{\"calls_per_hour\":100,\"seconds_per_hour\":36000}}'); "
        "INSERT INTO models.envelopes (max_usd,max_attempts,max_tool_executions,ends_at,set_by,reason) "
        "VALUES (0,100,100,clock_timestamp()+interval '1 hour','test','fixture');", database='zaum_models')
    folder = tmp_path / 'prime'
    folder.mkdir()
    identity = '@prime:example.test'
    (folder / 'memory-access.json').write_text(json.dumps({'inside': {
        'matrix_id': identity, 'rooms': ['!own:example', '!notebook:example']}}))
    cfg = json.loads((REPO / 'beings/prime/inside.json').read_text())
    import runtime_config
    cfg.update(matrix_id=identity, installation_file=str(runtime_config.installation_path()),
               passive_memory={'query_chars': 2000, 'count': 1, 'scopes': [{'room_id': '!own:example'}]})
    cfg['notebook'] = {'room': '!notebook:example', 'indexer': runtime_config.installation()['memory']['matrix_id'], 'join_timeout_s': 60}
    cfg['dialogue'] = {'transport': 'matrix', 'room_id': '!own:example', 'inside_id': identity,
                       'outside_id': '@person:example.test', 'allowed_members': [identity, '@person:example.test']}

    class Matrix:
        def __init__(self, *args):
            self.user_id = identity
            self.http = SimpleNamespace(aclose=AsyncMock())
        async def joined_rooms(self):
            idx = runtime_config.installation()['memory']['matrix_id']
            return {'!own:example': {'label': 'Fixture', 'members': [identity, '@person:example.test']}, '!notebook:example': {'label':'Notebook','members':[identity,idx]}}
        async def _req(self, method, path, **kwargs):
            from inside.gate import TYPE, INITIAL
            if path.endswith('/state'): return []
            assert '/state/'+TYPE+'/' in path
            return {'revision': 'birth', 'settings': INITIAL}
        async def active_members(self, room):
            return {identity:'join',runtime_config.installation()['memory']['matrix_id']:'join'}
        async def joined_members(self, room):
            if room=='!notebook:example': return [identity,runtime_config.installation()['memory']['matrix_id']]
            assert room == '!own:example'
            return [identity, '@person:example.test']
        async def history(self, room):
            if room=='!notebook:example': return []
            assert room == '!own:example'
            return [{'event_id': '$one', 'body': 'wake', 'sender': '@person:example.test', 'thread': None, 'ts': 1794190000000}]

    class Model:
        def __init__(self, *args, **kwargs):
            pass
        def pointers(self):
            return {'fixture': True}
        def spend(self):
            return {'fixture': True}
        def close(self):
            pass

    monkeypatch.setattr(context_module, 'Matrix', Matrix)
    monkeypatch.setattr(context_module, 'ZaumModelClient', Model)
    async def check():
        store = await asyncpg.create_pool(cluster.dsn('zaum_api', 'prime'), min_size=1, max_size=2)
        memory_pool = await asyncpg.create_pool(cluster.dsn('zaum_api', 'zaum_memory'), min_size=1, max_size=2)
        ledger = await asyncpg.create_pool(cluster.dsn('zaum_api', 'zaum_models'), min_size=1, max_size=2)
        memory = object.__new__(SearchMemory)
        memory.pool, memory.ledger_pool, memory.beings = memory_pool, ledger, tmp_path
        memory.cfg = {'embedding_model': 'fixture', 'query_instruction': 'query:', 'search_count_most': 4,
                      'search_count': 1, 'embedding_limits': {'timeout_s': 1}}
        memory.rooms_of = AsyncMock(return_value={'!own:example': 'Fixture', '!notebook:example': 'Notebook'})
        memory.embed = AsyncMock(return_value=[[1.0] + [0.0] * 1023])
        request = SimpleNamespace(headers={'authorization': 'Bearer fixture'}, app=SimpleNamespace(state=
            SimpleNamespace(auth=SimpleNamespace(homeserver='https://matrix.test'), origin='http://api.test')))
        try:
            result = await assemble(request, Principal('inside', identity, 'prime'), cfg, store, memory,
                                    1, ['matrix:$one'], None, None)
            facts = result['situation']
            assert facts['incoming'][0]['body'] == 'wake'
            assert facts['conversations'][-1]['recent'][0]['event_id'] == '$one'
            assert facts['associative_memory']['status'] == 'ok'
            row = await ledger.fetchrow("SELECT being,side,work_ref,state FROM models.tool_admissions WHERE kind='embedding'")
            assert dict(row) == {'being': 'prime', 'side': 'inside', 'work_ref': 'work:1', 'state': 'finished'}
            assert await memory_pool.fetchval('SELECT count(*) FROM memory.searches') == 2
            # Stable work input reuses the embedding receipt instead of redispatching.
            await assemble(request, Principal('inside', identity, 'prime'), cfg, store, memory,
                           1, ['matrix:$one'], None, None)
            assert memory.embed.await_count == 2
        finally:
            await store.close()
            await memory_pool.close()
            await ledger.close()
    asyncio.run(check())


def test_broker_migration_grants_only_fixture_and_api_reads(cluster):
    from lifecycle.tool_grants import active
    # Migration 003 grants the definition shipped with that migration, not
    # whatever later definition happens to be in the current source tree.
    historical_digest = '19388cb213e7bb27066b5e390609770bd839c07c07ad54b2da656348d83db95f'
    async def check():
        for being in ('prime', 'e2e_inside'):
            conn = await asyncpg.connect(cluster.dsn('zaum_api', being))
            try:
                grants = await active(conn, installation='ЗАУМ', being=being)
                assert len(grants) == (1 if being == 'e2e_inside' else 0)
                if grants:
                    assert grants[0]['tool'] == 'search_memory'
                    assert grants[0]['definition_sha256'] == historical_digest
                    assert grants[0]['expires_at'] is None
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute("UPDATE being.tool_grants SET revoked_at=clock_timestamp()")
            finally:
                await conn.close()
    asyncio.run(check())


def test_status_reads_turn_metadata_but_not_content_or_other_side(cluster):
    from api import status
    from api.reads import Reads
    cluster.psql("INSERT INTO being.loop_turns (side,started_at,ended_at,trigger,steps,outcome,error,work_id) VALUES "
        "('inside',now(),now(),'{}','[]','failed','test failure',1), "
        "('outside',now(),now(),'{}','[]','failed','outside secret',2)", database='prime')
    async def check():
        pool = await asyncpg.create_pool(cluster.dsn('zaum_api', 'zaum_models'), min_size=1, max_size=2)
        reads = Reads(cluster.dsn('zaum_api', 'zaum_models'), pool, 2)
        try:
            records = await status.turns(reads, 'prime', 20)
            assert records['last_turn']['work_id'] == 1
            assert len(records['recent_failures']) == 1
            assert records['recent_failures'][0]['error'] == 'test failure'
            own = await reads.pool('prime')
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await own.fetch('SELECT steps FROM being.loop_turns')
        finally:
            await reads.close()
            await pool.close()
    asyncio.run(check())
