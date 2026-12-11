"""The assigned runtime uses Inside itself, including silence and durable state."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock
import pytest
from inside.remote_state import RemoteState


def test_state_persists_self_cursor_and_stop_without_files():
    client=SimpleNamespace(runtime_state=Mock(return_value={'revision':0,'state':{'since':'a'},'self_text':'','dialogue_stop':None}),
                           save_runtime_state=Mock(side_effect=[{'revision':1},{'revision':2},{'revision':3}]))
    state=RemoteState(client)
    state.state['since']='b'
    state.flush()
    state.update('I am the child')
    state.stop({'reason':'membership removed'})
    assert state.read()=='I am the child'
    assert state.stopped()=={'reason':'membership removed'}
    assert client.save_runtime_state.call_args.args==(2,{'since':'b'},'I am the child',{'reason':'membership removed'})


def test_mock_child_requests_silence_and_reply():
    from services.mock_chat.app import tool_answer
    from inside.runtime import TOOLS
    tools=[t for t in TOOLS if t['function']['name'] in ('send_matrix',)]
    for body,expected in [('REPLY nonce','send_matrix'),('SILENCE nonce',None)]:
        context={'self':'','situation':{'identity':{'being':'e2e_child'},'incoming':[{'kind':'matrix','body':body,'room_id':'!parent:test','event_id':'$wake','thread':'$thread'}]},'tools':tools,'results':[]}
        result=tool_answer({'model':'fixture','messages':[{'role':'user','content':json.dumps(context)}],'tools':tools})
        message=result['choices'][0]['message']
        if expected is None:
            assert message['content'] == 'Acceptance silence' and not message.get('tool_calls')
            continue
        function=message['tool_calls'][0]['function']
        assert function['name']==expected
        if expected=='send_matrix':
            assert json.loads(function['arguments'])=={'text':'Child reply nonce','room_id':'!parent:test','reply_to':'$wake','thread':'$thread'}


def test_standard_inside_remote_state_reply_and_silence():
    from copy import deepcopy
    from tests.test_inside_turns import CFG,FakeMatrix,FakeBeing,FakeModel,call,MESSAGE,take,ANSWER,DONE
    from tests.harness.grants import provision_inside
    from tests.harness.memory import MemoryAccess
    import runtime_config
    client=SimpleNamespace(runtime_state=Mock(return_value={'revision':0,'state':{'since':'initial'},'self_text':'Child self','dialogue_stop':None}))
    revision=0
    def save(*args):
        nonlocal revision
        assert args[0]==revision
        revision+=1
        return {'revision':revision}
    client.save_runtime_state=Mock(side_effect=save)
    state=RemoteState(client)
    cfg=deepcopy(CFG)
    cfg.pop('self_file')
    cfg['tool_grants']=['send_matrix']
    mx,store=FakeMatrix(),FakeBeing()
    model=FakeModel([call('send_matrix',room_id=MESSAGE['room_id'],reply_to=MESSAGE['event_id'],text='One answer'),DONE,DONE,ANSWER])
    inside=provision_inside(cfg,mx,store,model,None,memory=MemoryAccess(mx.user_id),state_store=state,runtime_settings=runtime_config.being(cfg['being']))
    assert take(inside,store,{'kind':'matrix',**MESSAGE})=='ended'
    assert len(mx.sent)==1
    assert take(inside,store,{'kind':'matrix',**MESSAGE,'event_id':'$silent'})=='ended'
    assert len(mx.sent)==1 and store.claim(inside.owner,0) is None
    assert take(inside,store,{'kind':'matrix',**MESSAGE,'event_id':'$closing'})=='ended'
    assert len([e for e in mx.sent if e[0] != "!notebook:test"]) >= 1 and store.recorded[-1]['note']==ANSWER['message']['content']
    assert all(not any('delivery' in step for step in work['steps']) for work in store.work.values())
    from agent_context import inspect_messages
    context=inspect_messages(model.seen[0])
    assert 'turn' in context['situation'] and context['self']=='Child self'
    assert {t['function']['name'] for t in context['tools']}=={'send_matrix'}
    assert client.save_runtime_state.called


def test_failed_self_write_does_not_change_confirmed_self():
    client=SimpleNamespace(runtime_state=Mock(return_value={'revision':0,'state':{'since':'a'},'self_text':'before','dialogue_stop':None}),
        save_runtime_state=Mock(side_effect=RuntimeError('API unavailable')))
    state=RemoteState(client)
    with pytest.raises(RuntimeError): state.update('unconfirmed')
    assert state.read()=='before' and state.value['revision']==0


def test_child_uses_one_birth_token_standard_inside_and_never_logs_out(tmp_path,monkeypatch):
    from pathlib import Path
    import inside.child as child
    import runtime_config
    cfg={'being':'child','matrix_id':'@child:test','dialogue':{'room_id':'!pair:test'},'self_room':{'room_id':'!parent:test'}}
    profile={'config':cfg,'runtime':{'api_max_wait_s':60},'model_timeout_s':90,'installation':{'name':'test'}}
    store=SimpleNamespace(configuration=Mock(return_value=profile),claim_birth_room=Mock(return_value={'parent_room':'!parent:test'}),runtime_state=Mock(return_value={
        'revision':0,'state':{'since':'saved'},'self_text':'','dialogue_stop':None}),close=Mock(),_http=SimpleNamespace())
    matrix=SimpleNamespace(user_id='@child:test',verify_identity=AsyncMock(),_req=AsyncMock(),http=SimpleNamespace(aclose=AsyncMock()))
    side=SimpleNamespace(run=AsyncMock(),_available_tools=AsyncMock(return_value=[{'function':{'name':n}} for n in ('send_matrix',)]))
    constructor=Mock(return_value=side)
    original_read,original_write=Path.read_text,Path.write_text
    monkeypatch.setattr(Path,'read_text',lambda p,*a,**k:'own-birth-token' if str(p)=='/run/inside/matrix-token' else original_read(p,*a,**k))
    monkeypatch.setattr(Path,'write_text',lambda p,text,*a,**k:original_write(tmp_path/'installation.json',text) if str(p)=='/tmp/installation.json' else original_write(p,text,*a,**k))
    monkeypatch.setattr(runtime_config,'installation',runtime_config.installation)
    def client(origin,*,matrix_token,**kwargs):
        assert matrix_token=='own-birth-token'
        return store
    monkeypatch.setattr(child,'ZaumBeingClient',client)
    monkeypatch.setattr(child,'ZaumModelClient',lambda *a,**k:SimpleNamespace(close=Mock()))
    monkeypatch.setattr(child,'ZaumMemoryClient',lambda *a,**k:SimpleNamespace(close=Mock()))
    monkeypatch.setattr(child,'Matrix',lambda origin,token,user:matrix if token=='own-birth-token' else None)
    monkeypatch.setattr(child,'Inside',constructor)
    asyncio.run(child.start({'being':'child','matrix_id':'@child:test','homeserver':'https://matrix','zaum_api':'http://api','timeout_s':30}))
    assert isinstance(constructor.call_args.kwargs['state_store'],RemoteState)
    side.run.assert_awaited_once()
    assert [c.args for c in matrix._req.await_args_list]==[('POST','/join/%21pair%3Atest'),('POST','/join/%21parent%3Atest')]
    # The child claims its parent room once, after it has joined it.
    store.claim_birth_room.assert_called_once_with()
    assert not any('/logout' in str(c) for c in matrix._req.await_args_list)
