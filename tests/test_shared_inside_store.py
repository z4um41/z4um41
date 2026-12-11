"""Shared store exercises the standard handlers with real PostgreSQL tenant isolation."""
import asyncio
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import asyncpg
import pytest
from apis.being import app as standard
from api import inside_store
from api.auth import Principal
from api.problems import Failure
from rehearsal.cluster import Cluster

ROOT=Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which('initdb'),reason='PostgreSQL required')
def test_standard_work_retry_state_and_cross_being_isolation():
    cluster=Cluster()
    try:
        cluster.models()
        for migration in ('001_service_role','005_outside_identity','006_being_registry','007_conversation_birth','009_shared_inside_store','010_child_processes'):
            cluster.psql((ROOT/'api/db'/f'{migration}.sql').read_text(),database='zaum_models')
        cluster.psql("INSERT INTO api.beings(being,inside,outside,room,indexer,registered_by) SELECT name,'@'||name||':test','@zaum-outside-'||name||':test','!'||name||':test','@memory:test','test' FROM (VALUES ('a'),('b')) n(name);"
            "INSERT INTO api.child_processes(being,run_mode,settings,origin) SELECT being,'always',"
            "'{\"runtime\":{\"api_max_wait_s\":1,\"work_lease_s\":60}}','{}' FROM api.beings;"
            "INSERT INTO being.runtime_state(being,state,self_text) SELECT being,'{\"since\":\"initial\"}',being FROM api.beings;",database='zaum_models')
        async def run():
            async with asyncpg.create_pool(cluster.dsn('zaum_api','zaum_models'),min_size=1,max_size=2) as pool:
                app=SimpleNamespace(state=SimpleNamespace(pool=pool,store_changes=standard.Dialogue()))
                def request(being,params=None,query=None):
                    return SimpleNamespace(app=app,state=SimpleNamespace(principal=Principal('inside','@'+being+':test',being)),
                        method='POST',path_params=params or {},query_params=query or {},is_disconnected=AsyncMock(return_value=False))
                async def call(being,handler,body,params=None,query=None):
                    return json.loads((await inside_store.invoke(request(being,params,query),handler,body)).body)
                async def enqueue(who,key): return await call(who,standard.enqueue,{'source_key':key,'kind':'matrix','payload':{'body':who}})
                assert (await enqueue('a','same'))['queued']
                assert (await enqueue('b','same'))['queued']
                assert not (await enqueue('a','same'))['queued']
                wa=(await call('a',standard.claim_work,{'owner':'worker-a','wait':0}))['work']
                wb=(await call('b',standard.claim_work,{'owner':'worker-b','wait':0}))['work']
                assert wa['id']!=wb['id'] and wa['events'][0]['body']=='a'
                params={'wid':str(wa['id'])}
                await call('a',standard.append_work,{'owner':'worker-a','messages':[{'role':'assistant','content':'saved'}],'steps':[]},params)
                with pytest.raises(Failure) as denied:
                    await call('b',standard.read_work,{},params)
                assert denied.value.status==404
                with pytest.raises(Failure):
                    await call('b',standard.append_work,{'owner':'worker-b','messages':[],'steps':[]},params)
                await call('a',standard.finish_work,{'owner':'worker-a','outcome':'retry','retry_after_s':0},params)
                await enqueue('a','new')
                retry=(await call('a',standard.claim_work,{'owner':'worker-a','wait':0}))['work']
                assert retry['id']==wa['id'] and retry['attempt']==2 and len(retry['events'])==2
                assert retry['messages']==[{'role':'assistant','content':'saved'}]
                await call('a',standard.finish_work,{'owner':'worker-a','outcome':'ended'},params)
                assert (await call('a',standard.claim_work,{'owner':'worker-a','wait':0}))['work'] is None
                summary={'scope':'matrix:room','level':0,'covers':['$one'],'text':'private summary'}
                assert (await call('a',standard.add_summary,summary))['stored']
                assert not (await call('a',standard.add_summary,summary))['stored']
                assert (await call('b',standard.list_summaries,{},query={'scope':'matrix:room'}))['summaries']==[]
                scheduled=(await call('a',standard.add_schedule,{'text':'wake','room_id':'!a:test','at':'2026-01-01T00:00:00Z'}))['scheduled']
                assert (await call('b',standard.list_schedule,{}))['schedule']==[]
                with pytest.raises(Failure):
                    await call('b',standard.cancel_schedule,{},params={'sid':str(scheduled['id'])})
                # A forged session/work reference cannot join records across tenants, even through SQL.
                proxy=await inside_store.bound(request('b'))
                with pytest.raises(asyncpg.ForeignKeyViolationError):
                    await standard._run(proxy,'inside',lambda c:c.execute("INSERT INTO being.loop_turns(side,work_id,started_at,ended_at,trigger,steps,outcome) VALUES ('inside',$1,now(),now(),'{}','[]','ended')",wa['id']))
                # Tenant session settings are transaction-local, not left on reused connections.
                async with pool.acquire() as conn:
                    assert await conn.fetchval("SELECT nullif(current_setting('zaum.being',true),'')") is None
                # Exercise the real FastAPI boundary, including optimistic state writes.
                import httpx
                from api.app import create_app
                from tests.test_zaum_api import no_startup
                web=create_app(startup=no_startup)
                web.state.origin='http://testserver'
                web.state.pool=pool
                web.state.auth=SimpleNamespace(authenticate=AsyncMock(return_value=Principal('inside','@a:test','a')))
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web),base_url='http://testserver') as http:
                    state=(await http.get('/v1/inside-store/state')).json()
                    assert state['self_text']=='a' and state['revision']==0
                    update={**state,'state':{'since':'next'}}
                    assert (await http.put('/v1/inside-store/state',json=update)).json()=={'revision':1}
                    conflict=await http.put('/v1/inside-store/state',json=update)
                    assert conflict.status_code==409 and conflict.headers['content-type']=='application/problem+json'
                    bad=await http.post('/v1/inside-store/queue',json=[])
                    assert bad.status_code==422
                    web.state.auth.authenticate=AsyncMock(return_value=Principal('owner','owner'))
                    forbidden=await http.get('/v1/inside-store/state')
                    assert forbidden.status_code==403 and forbidden.headers['content-type']=='application/problem+json'
        asyncio.run(run())
    finally:
        cluster.stop()


def test_being_client_interface_uses_only_shared_route():
    import httpx
    from client.zaum_being import ZaumBeingClient
    seen=[]
    def handle(request):
        assert request.headers['authorization']=='Bearer memory-only'
        seen.append((request.method,request.url.path,json.loads(request.content) if request.content else None))
        return httpx.Response(200,json={'work':None})
    client=ZaumBeingClient('http://api',matrix_token='memory-only',timeout=2)
    client._http.close()
    client._http=httpx.Client(base_url='http://api',headers={'Authorization':'Bearer memory-only'},transport=httpx.MockTransport(handle))
    try:
        assert client.claim('runner',0) is None
        assert seen==[('POST','/v1/inside-store/work/claim',{'owner':'runner','wait':0})]
    finally:
        client.close()


def test_openapi_has_the_store_path_parameters():
    from api.app import create_app
    schema=create_app().openapi()
    for path,ops in schema['paths'].items():
        if path.startswith('/v1/inside-store/'):
            for name in ('wid','sid'):
                if '{'+name+'}' in path:
                    for op in ops.values():
                        assert any(p['name']==name and p['in']=='path' for p in op['parameters'])
