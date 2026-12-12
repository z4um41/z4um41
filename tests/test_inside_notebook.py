import asyncio
from copy import deepcopy
import json
import pytest
from inside import notebook
from inside.matrix import wanted
from tests.harness.grants import provision_inside
from tests.harness.memory import MemoryAccess
from tests.test_inside_turns import CFG, MESSAGE, FakeBeing, FakeMatrix, FakeModel, call, take, ANSWER, DONE


def fixture(tmp_path, answers):
    mx, store, model = FakeMatrix(), FakeBeing(), FakeModel(answers)
    side = provision_inside(CFG, mx, store, model, tmp_path/'state.json', memory=MemoryAccess(mx.user_id))
    return side, mx, store, model


def test_midturn_and_closing_text_are_notes_with_provenance(tmp_path):
    mid = call('update_self', text='Self description')
    mid['message']['content'] = 'Private observation alongside a tool.'
    side,mx,store,model=fixture(tmp_path,[mid,DONE,ANSWER,DONE])
    assert take(side,store,{'kind':'matrix',**MESSAGE})=='ended'
    assert mx.notebook_messages[0]['body']==mid['message']['content']
    assert mx.notebook_messages[0]['notebook']['work_id']==1
    assert take(side,store,{'kind':'matrix',**MESSAGE,'event_id':'$two'})=='ended'
    assert len(mx.notebook_messages)==2 and mx.sent==[]
    assert take(side,store,{'kind':'matrix',**MESSAGE,'event_id':'$three'})=='ended'
    from agent_context import inspect_messages
    windows=inspect_messages(model.seen[-1])['situation']['conversations']
    window=next(w for w in windows if w['room_id']==side.cfg['notebook']['room'])
    assert {m['body'] for m in window['recent']}=={mid['message']['content'],ANSWER['message']['content']}
    assert store.recorded[1]['note']==ANSWER['message']['content']


@pytest.mark.parametrize('delivered',[False,True])
def test_note_failure_replays_saved_text_before_tools_or_model(tmp_path,delivered):
    answer=call('send_matrix',room_id=MESSAGE['room_id'],text='Public reply')
    answer['message']['content']='Private reasoning note'
    side,mx,store,model=fixture(tmp_path,[answer,DONE])
    send=mx.send
    async def fail(*args,**kwargs):
        if kwargs.get('extra',{}).get('zaum.notebook'):
            if delivered: await send(*args,**kwargs)
            raise RuntimeError('note acknowledgement lost')
        return await send(*args,**kwargs)
    mx.send=fail
    assert take(side,store,{'kind':'matrix',**MESSAGE})=='retry'
    assert 'note acknowledgement lost' in store.recorded[-1]['error']
    assert mx.sent==[] and len(model.seen)==1
    mx.send=send
    work=store.claim(side.owner,0)
    outcome,record=asyncio.run(side.turn(work))
    assert outcome=='ended',record['error']
    assert len(mx.notebook_messages)==1 and len(mx.sent)==1 and len(model.seen)==2


def test_notebook_never_queues_even_with_scheduled_marker(tmp_path):
    side,mx,store,_=fixture(tmp_path,[])
    event={'type':'m.room.message','event_id':'$note','sender':mx.user_id,
           'content':{'body':'note','zaum.notebook':{'kind':'note'},'zaum.scheduled':3}}
    assert wanted(side.cfg['notebook']['room'],[event],mx.user_id)==[]
    asyncio.run(side.queue_matrix({'rooms':{'join':{side.cfg['notebook']['room']:{'timeline':{'events':[event]}}}}},'cursor'))
    assert store.claim(side.owner,0) is None


def test_missing_configuration_and_extra_member_fail(tmp_path):
    with pytest.raises(ValueError,match='notebook'):
        notebook.configuration(CFG)
    side,mx,_,_=fixture(tmp_path,[])
    async def members(room):return {mx.user_id:'join','@memory:zaum.ai':'join','@human:zaum.ai':'invite'}
    mx.active_members=members
    with pytest.raises(PermissionError,match='only its inside'):
        asyncio.run(notebook.room(side.cfg,mx))


def test_search_definition_keeps_notebook_room_scope():
    from inside.memory_tool import SEARCH_MEMORY
    # Notebook recall uses the existing query + room scope form even when
    # the tool gains other explicitly granted read modes.
    parameters = SEARCH_MEMORY['function']['parameters']
    assert parameters['properties']['query'] == {'type': 'string'}
    assert parameters['properties']['scope']['properties']['room_id'] == {'type': 'string'}
    assert not parameters.get('required')


def test_summary_messages_are_searchable_records_not_raw_layer_input(tmp_path):
    side,mx,store,model=fixture(tmp_path,[DONE])
    target=side.cfg['notebook']['room']
    context={'situation':{'conversations':[{'room_id':target,'scope':'matrix:room:'+target,
        'summaries':[{'id':5,'level':0,'covers':['$old'],'text':'Notebook summary'}]}]}}
    store.summaries = lambda scope: context['situation']['conversations'][0]['summaries'] if scope == 'matrix:room:'+target else []
    asyncio.run(notebook.summaries(side,context))
    asyncio.run(notebook.summaries(side,context))
    assert len(mx.notebook_messages)==1
    assert take(side,store,{'kind':'matrix',**MESSAGE})=='ended'
    from agent_context import inspect_messages
    windows=inspect_messages(model.seen[0])['situation']['conversations']
    assert next(w for w in windows if w['room_id']==target)['recent']==[]


def test_real_layers_publish_every_derived_summary(tmp_path):
    from history.layers import Layers
    side, mx, store, _ = fixture(tmp_path, [])
    target = side.cfg['notebook']['room']
    scope = 'matrix:room:' + target
    rows = []
    store.summaries = lambda requested: deepcopy(rows) if requested == scope else []
    def add(requested, level, covers, text, route, call_id):
        assert requested == scope
        rows.append({'id': len(rows)+1, 'level': level, 'covers': covers, 'text': text})
    store.add_summary = add
    model = FakeModel([ANSWER]*10)
    layers = Layers(side.cfg['being'], 'inside', store, model, block=2, budget=1024)
    items = [{'key': '$'+str(i), 'body': 'Private observation '+str(i)} for i in range(10)]
    shown, recent = layers.build(scope, items, lambda item: item['body'])
    assert len(rows) > len(shown) and recent
    context = {'situation': {'conversations': [
        {'room_id': target, 'scope': scope, 'summaries': shown, 'recent': recent}]}}
    asyncio.run(notebook.summaries(side, context))
    assert len(mx.notebook_messages) == len(rows)
    assert {m['notebook']['summary_id'] for m in mx.notebook_messages} == {s['id'] for s in rows}
    assert layers.build(scope, items, lambda item: item['body']) == (shown, recent)


def test_summary_batch_reads_history_once_and_sends_only_new(tmp_path):
    from unittest.mock import AsyncMock
    side, mx, store, _ = fixture(tmp_path, [])
    target = side.cfg['notebook']['room']
    rows = [{'id': i, 'text': str(i), 'level': 0, 'covers': ['$'+str(i)]} for i in range(8)]
    store.summaries = lambda scope: rows
    context = {'situation': {'conversations': [{'room_id': target, 'scope': 'matrix:room:'+target}]}}
    mx.history = AsyncMock(wraps=mx.history)
    mx.send = AsyncMock(wraps=mx.send)
    asyncio.run(notebook.summaries(side, context))
    assert mx.history.await_count == 1 and mx.send.await_count == 8
    mx.history.reset_mock()
    mx.send.reset_mock()
    asyncio.run(notebook.summaries(side, context))
    assert mx.history.await_count == 1
    mx.send.assert_not_awaited()
    rows.append({'id': 9, 'text': 'new', 'level': 0, 'covers': ['$new']})
    mx.history.reset_mock()
    asyncio.run(notebook.summaries(side, context))
    assert mx.history.await_count == 1 and mx.send.await_count == 1


def test_pending_batch_reads_once_and_receipts_need_no_history(tmp_path):
    from unittest.mock import AsyncMock
    side, mx, _, _ = fixture(tmp_path, [])
    work = {'id': 7, 'steps': [{'model': {'content': str(i)}} for i in range(3)]}
    record = {'steps': []}
    async def save(work, record, messages, steps):
        record['steps'].extend(steps)
    side._save_step = save
    mx.history = AsyncMock(wraps=mx.history)
    asyncio.run(notebook.pending(side, work, record))
    assert mx.history.await_count == 1 and len(mx.notebook_messages) == 3
    mx.history.reset_mock()
    asyncio.run(notebook.pending(side, work, record))
    mx.history.assert_not_awaited()


def test_alias_resolved_once_but_membership_rechecked(tmp_path):
    from unittest.mock import AsyncMock
    side, mx, _, _ = fixture(tmp_path, [])
    target = side.cfg['notebook']['room']
    side.cfg['notebook']['room'] = '#notebook:example'
    mx._req = AsyncMock(return_value={'room_id': target})
    mx.active_members = AsyncMock(wraps=mx.active_members)
    assert asyncio.run(notebook.room(side.cfg, mx)) == target
    assert asyncio.run(notebook.room(side.cfg, mx)) == target
    assert mx._req.await_count == 1 and mx.active_members.await_count == 2
    mx.active_members.return_value = {mx.user_id: 'join', '@intruder:example': 'invite'}
    with pytest.raises(PermissionError):
        asyncio.run(notebook.room(side.cfg, mx))
    assert mx._req.await_count == 1



def test_start_creates_missing_room_and_waits_for_indexer_then_reuses(tmp_path):
    from unittest.mock import AsyncMock, patch
    from inside.matrix import MatrixError
    side, mx, _, _ = fixture(tmp_path, [])
    target = side.cfg['notebook']['room']
    side.cfg['notebook']['room'] = '#notebook:example'
    mx._req = AsyncMock(side_effect=[MatrixError('missing', 404), {'room_id': target}])
    joined = {mx.user_id: 'join', side.cfg['notebook']['indexer']: 'join'}
    invited = {**joined, side.cfg['notebook']['indexer']: 'invite'}
    mx.active_members = AsyncMock(side_effect=[invited, joined, joined, joined])
    with patch('inside.notebook.asyncio.sleep', new_callable=AsyncMock) as sleep:
        assert asyncio.run(notebook.start(side.cfg, mx)) == target
        sleep.assert_awaited_once_with(1)
    creation = mx._req.await_args_list[1]
    assert creation.args == ('POST', '/createRoom')
    assert creation.kwargs['json'] == {
        'room_alias_name': 'notebook', 'name': side.cfg['being']+' private notebook',
        'preset': 'private_chat', 'creation_content': {'m.federate': False},
        'initial_state': [{'type': 'm.room.history_visibility', 'state_key': '',
                           'content': {'history_visibility': 'joined'}}],
        'invite': [side.cfg['notebook']['indexer']]}
    assert asyncio.run(notebook.start(side.cfg, mx)) == target
    assert mx._req.await_count == 2
    # A new inside process resolves the existing alias, without recreating it.
    del mx._notebook_rooms
    mx._req = AsyncMock(return_value={'room_id': target})
    assert asyncio.run(notebook.start(side.cfg, mx)) == target
    assert mx._req.await_count == 1 and mx._req.await_args.args[0] == 'GET'


@pytest.mark.parametrize('status', [401, 403, 500])
def test_start_never_creates_on_other_lookup_failure(tmp_path, status):
    from unittest.mock import AsyncMock
    from inside.matrix import MatrixError
    side, mx, _, _ = fixture(tmp_path, [])
    side.cfg['notebook']['room'] = '#notebook:example'
    mx._req = AsyncMock(side_effect=MatrixError('refused', status))
    with pytest.raises(MatrixError):
        asyncio.run(notebook.start(side.cfg, mx))
    assert mx._req.await_count == 1


@pytest.mark.parametrize('unexpected', [False, True])
def test_start_refuses_join_timeout_or_unexpected_member(tmp_path, unexpected):
    from unittest.mock import AsyncMock
    side, mx, _, _ = fixture(tmp_path, [])
    side.cfg['notebook']['join_timeout_s'] = .01
    members = {mx.user_id: 'join', side.cfg['notebook']['indexer']: 'invite'}
    if unexpected:
        members['@someone:example'] = 'invite'
    mx.active_members = AsyncMock(return_value=members)
    with pytest.raises(PermissionError if unexpected else TimeoutError):
        asyncio.run(notebook.start(side.cfg, mx))
