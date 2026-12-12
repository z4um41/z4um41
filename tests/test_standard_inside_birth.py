"""Initialize a standard child against real stores; no per-child database."""
import asyncio
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

import asyncpg
import httpx
import pytest
from rehearsal.cluster import Cluster
from api.auth import Principal
from api.birth import create,Birth
from api.beings import Registry
from api.context_store import ContextStore
from tests.test_conversation_birth import Matrix,dialogue,BODY
from inside.runtime import TOOLS
from inside.extensions import definition_sha256
import runtime_config

ROOT=Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which('initdb'),reason='PostgreSQL required')
def test_child_initializes_standard_settings_grants_state_and_current_identity(monkeypatch):
    c=Cluster()
    try:
        c.models(); c.being('prime')
        grant_sql=(ROOT/'deploy/child-process/grant_e2e_basic.sql').read_text().replace('e2e_inside','prime').replace('NULL,true','600,false').replace('NULL, true','600, false').replace('ЗАУМ', runtime_config.installation()['name'])
        c.psql(''.join(line for line in grant_sql.splitlines(True) if "'inside','send_matrix'," not in line),database='prime')
        for name in ('001_service_role','005_outside_identity','006_being_registry','007_conversation_birth','009_shared_inside_store','010_child_processes'):
            c.psql((ROOT/'api/db'/f'{name}.sql').read_text(),database='zaum_models')
        c.psql("INSERT INTO api.beings(being,inside,outside,room,indexer,registered_by) VALUES ('prime','@prime:test','@zaum-outside-prime:test','!parent:test','@memory:test','test');"
            "INSERT INTO models.allowances(being,side,scope,budget_usd,set_by,reason,owned_calls_per_hour,owned_seconds_per_hour,tool_limits) VALUES ('prime','inside','standing',0,'test','test',100,36000,'{\"embedding\": {\"calls_per_hour\": 7, \"seconds_per_hour\": 9}}');"
            "INSERT INTO models.pointers(being,side,kind,route,fallbacks,set_by,reason) SELECT 'prime','inside',kind,'mock/openai/gpt-oss-120b',ARRAY[]::text[],'test','test' FROM (VALUES ('chat'),('summary')) k(kind);",database='zaum_models')
        class Homeserver(Matrix):
            def handle(self,request):
                if unquote(request.url.path).endswith('/sync'):
                    return httpx.Response(200,json={'next_batch':'birth-cursor'})
                return super().handle(request)
        async def dispatch(action,being,operation):
            return {'inside':'@zaum-child-child:test', **({'container_id':'independent'} if action=='start' else {})}
        async def run():
            d=dialogue(Homeserver())
            try:
                async with asyncpg.create_pool(c.dsn('zaum_api','zaum_models'),min_size=1,max_size=3) as pool, asyncpg.create_pool(c.dsn('prime','prime')) as parent_pool:
                    async def parent(name):
                        assert name=='prime'
                        return parent_pool
                    state=SimpleNamespace(pool=pool,dialogue=d,beings=Registry(pool),origin='http://api',
                        auth=SimpleNamespace(homeserver='https://matrix.test',outside=SimpleNamespace(settings=SimpleNamespace(issuer='spiffe://zaum.local',trust_domain='zaum.local'))),
                        reads=SimpleNamespace(pool=parent,configuration=lambda p:{'max_output_tokens':{'chat':1024,'summary':2048}, 'notebook':{'join_timeout_s':60}, 'passive_memory':{'query_chars':2000,'count':4,'scopes':[]}}),
                        provisioner=SimpleNamespace(call=dispatch))
                    request=SimpleNamespace(app=SimpleNamespace(state=state),headers={})
                    owner=Principal('owner','test-owner')
                    body=Birth.model_validate(BODY)
                    from api.problems import Failure
                    with pytest.raises(Failure,match='Parent must hold current'):
                        await create(request,owner,body)
                    assert await pool.fetchval("SELECT count(*) FROM api.child_processes WHERE being='child'")==0
                    c.psql(grant_sql,database='prime')
                    born=await create(request,owner,body)
                    assert await create(request,owner,body)==born
                    receipt={'settings':json.loads(await pool.fetchval("SELECT settings FROM api.child_processes WHERE being='child'"))}
                    cfg=receipt['settings']['inside_config']
                    assert cfg['being']=='child' and cfg['matrix_id']==born['inside']
                    assert cfg['dialogue']['room_id']==born['room']
                    assert cfg['self_room']['room_id']==born['parent_room']
                    assert receipt['settings']['runtime']==runtime_config.being('prime')
                    store=ContextStore(pool,'child')
                    rows=await store.rows('SELECT * FROM being.runtime_state')
                    assert len(rows)==1 and json.loads(rows[0]['state'])=={} and rows[0]['self_text']==''
                    grants=await store.rows('SELECT tool,definition_sha256,expires_at FROM being.tool_grants')
                    parent_expiries={g['tool']:g['expires_at'] for g in await parent_pool.fetch('SELECT tool,expires_at FROM being.tool_grants')}
                    assert all(g['expires_at']==parent_expiries[g['tool']] and g['expires_at'] is not None for g in grants)
                    assert {g['tool']:g['definition_sha256'] for g in grants}=={t['function']['name']:definition_sha256(t) for t in TOOLS + [__import__('inside.gate', fromlist=['TOOL']).TOOL] if t['function']['name'] in {'send_matrix','update_gate'}}
                    assert cfg['notebook']['room']=='#zaum-notebook-child:test'
                    assert receipt['settings']['memory_grant']=={'matrix_id':born['inside'], 'rooms':[born['room'],born['parent_room'],cfg['notebook']['room']]}
                    assert await pool.fetchval("SELECT count(*) FROM pg_database WHERE datname='child'")==0
                    assert await pool.fetchval("SELECT run_mode FROM api.child_processes WHERE being='child'")=='always'
                    assert json.loads(await pool.fetchval("SELECT tool_limits FROM models.allowances WHERE being='child'"))=={'embedding': {'calls_per_hour': 7, 'seconds_per_hour': 9}}
                    assert 'access_token' not in json.dumps(receipt)
            finally:
                await d.http.aclose()
        asyncio.run(run())
    finally:
        c.stop()
