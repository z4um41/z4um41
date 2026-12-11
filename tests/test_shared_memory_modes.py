"""Literal/span HTTP calls use the child's actual RLS store, including summary expansion."""
import asyncio
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
import asyncpg
import httpx
import pytest
from api.auth import Principal
from api.app import create_app
from api.problems import Failure
from tests.test_zaum_api import no_startup
from inside.memory_tool import SEARCH_MEMORY
from inside.extensions import definition_sha256
from rehearsal.cluster import Cluster
import runtime_config


@pytest.mark.skipif(not shutil.which('initdb'),reason='Postgres required')
def test_child_literal_span_and_cross_child_denials(monkeypatch):
    cluster=Cluster();root=Path(__file__).resolve().parents[1]
    try:
        cluster.models()
        for name in ('001_service_role','005_outside_identity','006_being_registry','007_conversation_birth','009_shared_inside_store','010_child_processes'):
            cluster.psql((root/'api/db'/f'{name}.sql').read_text(),database='zaum_models')
        installation=runtime_config.installation()['name'];digest=definition_sha256(SEARCH_MEMORY)
        cluster.psql("INSERT INTO api.beings(being,inside,outside,room,indexer,registered_by) SELECT n,'@'||n||':test','@zaum-outside-'||n||':test','!'||n||':test','@memory:test','test' FROM (VALUES ('a'),('b')) v(n);"
            "INSERT INTO being.work(being,side,state) SELECT being,'inside','running' FROM api.beings;"
            f"INSERT INTO being.tool_proposals(id,installation,being,side,tool,definition_sha256,purpose,no_expiry,proposed_by) SELECT being.proposal_id('{installation}',being,'inside','search_memory','{digest}','test',NULL,true),'{installation}',being,'inside','search_memory','{digest}','test',true,'test' FROM api.beings;"
            "INSERT INTO being.tool_grants(being,proposal_id,tool,definition_sha256,operation,granted_by,surface,reason) SELECT being,id,tool,definition_sha256,'grant-'||being,'owner','test','test' FROM being.tool_proposals;"
            "INSERT INTO being.summaries(being,side,scope,level,covers,text) VALUES ('a','inside','matrix:room:!a:test',0,'[\"$one\"]','private a');",database='zaum_models')
        ids=json.loads(cluster.psql("SELECT json_object_agg(being,id) FROM being.work",database='zaum_models'))
        sid=int(cluster.psql('SELECT id FROM being.summaries',database='zaum_models'))
        class Matrix:
            def __init__(self,homeserver,token,subject):
                self.user_id=subject;self.http=SimpleNamespace(aclose=AsyncMock())
            async def joined_members(self,room):return ['@'+room[1:]]
            async def event(self,room,event):return {'room_id':room,'event_id':event,'sender':'@a:test','body':'exact needle','ts':1}
            async def page(self,room,before,count):return {'messages':[await self.event(room,'$one')],'earlier':None}
        monkeypatch.setattr('inside.matrix.Matrix',Matrix)
        async def access(memory,person,room):
            if room!='!'+person.being+':test':raise Failure(403,'memory-access','room denied',cause='no_grant')
            return {'as':person.subject,'room_id':room}
        monkeypatch.setattr('api.memory.access',access)
        async def run():
            async with asyncpg.create_pool(cluster.dsn('zaum_api','zaum_models'),min_size=1,max_size=3) as pool:
                app=create_app(startup=no_startup);app.state.origin='http://testserver'
                app.state.auth=SimpleNamespace(authenticate=AsyncMock(return_value=Principal('inside','@a:test','a')),homeserver='https://matrix.test')
                async def resources(p):return {'matrix_id':p.subject},pool,p.being,{}
                app.state.reads=SimpleNamespace(context_resources=resources,memory=AsyncMock(return_value=SimpleNamespace(close=AsyncMock())))
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as http:
                    base={'count':3,'operation':'read','work_ref':'work:'+str(ids['a'])}
                    async def post(args):return await http.post('/v1/tools/search_memory/calls',headers={'Authorization':'Bearer token'},json={**base,**args})
                    literal=await post({'mode':'literal','scope':{'room_id':'!a:test'},'query':'needle'})
                    assert literal.status_code==200,literal.text
                    assert literal.json()['matches'][0]['event_id']=='$one'
                    span={'mode':'span','scope':{'room_id':'!a:test'},'summary_id':sid}
                    own=await post(span)
                    assert own.status_code==200,own.text
                    assert own.json()['sources'][0]['source']['body']=='exact needle'
                    app.state.auth.authenticate.return_value=Principal('inside','@b:test','b')
                    assert (await post(span)).status_code==403  # a's work never belongs to b
                    base['work_ref']='work:'+str(ids['b'])
                    span['scope']={'room_id':'!b:test'}
                    denied=await post(span)
                    assert denied.status_code==422 and 'private a' not in denied.text
                    assert (await post({'mode':'literal','scope':{'room_id':'!a:test'},'query':'needle'})).status_code==403
        asyncio.run(run())
    finally:cluster.stop()
