import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import asyncpg
from api.gate import WakeCall, execute
from api.problems import Failure
from inside.gate import INITIAL
from apis.model.providers import Answer
from tests.test_model_allowances import Database, FakeProfile, ROUTE


class GateAdapterTest(Database):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        admin = await asyncpg.connect(host=self.sock, user='postgres', database=self.db)
        await admin.execute("DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='zaum_api') THEN CREATE ROLE zaum_api LOGIN; END IF; END $$; GRANT zaum_model_api TO zaum_api")
        await admin.execute((Path(__file__).resolve().parents[1]/'api/db/015_gate_calls.sql').read_text())
        await admin.close()
        await self.pool.close()
        self.pool = await asyncpg.create_pool(host=self.sock,user='zaum_api',database=self.db,min_size=2,max_size=6)
        await self.allowance(0,being='prime')
        self.person=SimpleNamespace(being='prime',subject='@prime:test')
        self.request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(pool=self.pool,provider_timeout_s=10)))
        self.body=WakeCall(kind='wake',operation='gate:'+'a'*64,
            gate={'revision':'birth','settings':INITIAL},
            message={'room_id':'!r:test','event_id':'$event','sender':'@person:test','body':'private input'})

    async def test_function_receipt_restart_isolation_and_full_record(self):
        first=await execute(self.request,self.person,self.body)
        assert first['admit'] is True
        changed=self.body.model_copy(deep=True)
        changed.gate.settings.otherwise=False
        assert await execute(self.request,self.person,changed)==first
        assert await self.owner.fetchval('SELECT count(*) FROM models.calls')==1
        assert await self.owner.fetchval('SELECT count(*) FROM models.owned_calls')==1
        words=await self.owner.fetchval('SELECT content FROM models.text_parts')
        assert 'private input' in words and 'otherwise' in words
        assert json.loads(await self.owner.fetchval('SELECT reply FROM models.call_replies'))=={'admit':True}
        await self.allowance(0,being='other')
        other=await execute(self.request,SimpleNamespace(being='other',subject='@other:test'),changed)
        assert other['admit'] is False and other['call_id']!=first['call_id']

    async def test_interrupted_receipt_does_not_dispatch_again(self):
        await self.owner.execute("INSERT INTO models.gate_calls(being,operation,input) VALUES ('prime',$1,$2::jsonb)",self.body.operation,self.body.model_dump_json())
        with self.assertRaises(Failure) as error: await execute(self.request,self.person,self.body)
        assert error.exception.status==409
        assert await self.owner.fetchval('SELECT count(*) FROM models.calls')==0

    async def test_selected_model_is_funded_and_has_no_fallback(self):
        body=self.body.model_copy(deep=True); body.gate.settings.model=ROUTE
        profile=FakeProfile(ROUTE,8000)
        self.request.app.state.fit_profiles={ROUTE:SimpleNamespace(measure=lambda p:profile.measure({k:v for k,v in p.items() if k!='response_format'}))}
        self.request.app.state.http=None;self.request.app.state.provider_keys={}
        reply=Answer(ROUTE,{'choices':[{'message':{'role':'assistant','content':'{"admit":false}'},'finish_reason':'stop'}],
            'usage':{'prompt_tokens':30,'completion_tokens':5}},1)
        with patch('apis.model.app.call',AsyncMock(return_value=reply)) as provider:
            result=await execute(self.request,self.person,body)
        assert result['admit'] is False and provider.await_count==1
        assert await self.owner.fetchval('SELECT count(*) FROM models.reservations')==1
        assert await self.owner.fetchval('SELECT work_ref FROM models.calls')==body.operation

    async def test_failed_selected_model_is_recorded_without_rule_fallback(self):
        body=self.body.model_copy(deep=True);body.gate.settings.model='unconfigured/provider/model'
        self.request.app.state.fit_profiles={}
        result_count=await self.owner.fetchval('SELECT count(*) FROM models.calls')
        with self.assertRaises(Failure) as first:await execute(self.request,self.person,body)
        assert first.exception.status==422
        with self.assertRaises(Failure):await execute(self.request,self.person,body)
        assert await self.owner.fetchval('SELECT count(*) FROM models.calls')==result_count+1
        row=await self.owner.fetchrow('SELECT kind, ok FROM models.calls ORDER BY id DESC LIMIT 1')
        assert row['kind']=='wake' and not row['ok']

    async def test_interruption_after_call_record_recovers_decision_without_reexecution(self):
        from api import gate
        original=gate.function
        async def interrupted(*args):
            await original(*args)
            raise RuntimeError('fixture lost acknowledgement after commit')
        with patch.object(gate,'function',interrupted):
            with self.assertRaises(Failure): await execute(self.request,self.person,self.body)
        result=await execute(self.request,self.person,self.body)
        assert result['admit'] is True
        assert await self.owner.fetchval('SELECT count(*) FROM models.calls')==1
        assert await self.owner.fetchval('SELECT count(*) FROM models.owned_calls')==1
