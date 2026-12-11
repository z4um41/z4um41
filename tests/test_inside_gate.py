import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from inside import gate
from inside.matrix import MatrixError
from tests.harness.notebook import provision
from tests.test_inside_turns import FakeMatrix, CFG


def fixture():
    matrix = FakeMatrix()
    cfg = provision(CFG, matrix)
    return cfg, matrix


def test_initial_edit_and_retry():
    async def run():
        cfg, matrix = fixture()
        first = await gate.read(cfg, matrix)
        assert first['settings'] == gate.INITIAL
        changed = {**gate.INITIAL, 'rules': [{'room_id': None, 'sender': '@fixture:test', 'admit': False}]}
        saved = await gate.update(cfg, matrix, changed, 'tool:1')
        assert await gate.read(cfg, matrix) == saved
        assert await gate.update(cfg, matrix, changed, 'tool:1') == saved
        assert gate.evaluate(saved['settings'], {'room_id': '!room:test', 'sender': '@fixture:test'}) == {'admit': False}
        assert gate.evaluate(saved['settings'], {'room_id': '!room:test', 'sender': '@other:test'}) == {'admit': True}
    asyncio.run(run())


def test_membership_failure_never_initializes_or_edits():
    async def run():
        cfg, matrix = fixture()
        matrix.active_members = AsyncMock(return_value={matrix.user_id:'join', '@stranger:test':'join'})
        with pytest.raises(PermissionError): await gate.read(cfg, matrix, initialize=True)
        with pytest.raises(PermissionError): await gate.update(cfg, matrix, gate.INITIAL, 'tool:1')
    asyncio.run(run())


def test_missing_state_initializes_only_at_start_and_other_errors_fail():
    async def run():
        cfg, matrix = fixture()
        matrix._req = AsyncMock(side_effect=MatrixError('failure', 503))
        with pytest.raises(MatrixError): await gate.read(cfg, matrix, initialize=True)
        assert matrix._req.await_count == 1
        matrix._req = AsyncMock(side_effect=[MatrixError('missing',404), {'event_id':'$created'}])
        assert (await gate.read(cfg, matrix, initialize=True))['settings'] == gate.INITIAL
        assert [call.args[0] for call in matrix._req.await_args_list] == ['GET','PUT']
    asyncio.run(run())


def test_gate_hold_retains_scope_and_reuses_operation_after_edit():
    async def run():
        cfg, matrix = fixture()
        receipts = {}
        def wake(operation, state, event):
            if operation not in receipts:
                receipts[operation] = {**gate.evaluate(state['settings'],event), 'call_id':1,'gate_revision':state['revision']}
            return receipts[operation]
        side = SimpleNamespace(cfg=cfg,matrix=matrix,model=SimpleNamespace(wake=wake))
        msg={'room_id':'!fixture:test','event_id':'$held','sender':'@fixture:test','thread':None}
        await gate.update(cfg,matrix,{**gate.INITIAL,'otherwise':False},'tool:hold')
        assert not await gate.admit(side,msg)
        await gate.update(cfg,matrix,gate.INITIAL,'tool:open')
        assert not await gate.admit(side,msg)
        assert await gate.admit(side,{**msg,'event_id':'$wake'})
        assert await gate.scopes(cfg,matrix)==[('!fixture:test',None)]
        assert len(receipts)==2
    asyncio.run(run())


def test_wake_http_route_rejects_non_inside_and_uses_authenticated_being():
    from unittest.mock import patch
    from api.auth import Principal
    from tests.test_zaum_api import application, client, AUTH
    from api import gate as adapter
    app=application()
    body={'kind':'wake','operation':'gate:'+'a'*64,
          'gate':{'revision':'birth','settings':gate.INITIAL},
          'message':{'room_id':'!room:test','event_id':'$event','sender':'@person:test'}}
    handler=AsyncMock(return_value={'admit':True,'call_id':1,'gate_revision':'birth'})
    with patch.object(adapter,'execute',handler),client(app) as http:
        assert http.post('/v1/model-calls',json=body,headers=AUTH).status_code==200
        assert handler.call_args.args[1].being=='prime'
        handler.reset_mock()
        app.state.auth.authenticate=AsyncMock(return_value=Principal('outside','fixture','prime'))
        assert http.post('/v1/model-calls',json=body,headers=AUTH).status_code==403
        handler.assert_not_called()
