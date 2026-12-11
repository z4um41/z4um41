"""Non-execution audit records must not change an unfinished tool's transaction."""
import asyncio
import json

import pytest

from tests.harness.grants import provision_inside
from tests.harness.memory import MemoryAccess
from tests.test_inside_turns import CFG, DONE, MESSAGE, ROOM, FakeBeing, FakeMatrix, FakeModel


@pytest.mark.parametrize('audit', [
    {},
    {'inspection': {'by': 'fixture-owner', 'why': 'diagnosis'}},
    {'owner_recovery': {'operation': 'untrusted-step-is-not-authority'}},
])
def test_pending_send_keeps_identity_with_non_execution_steps(tmp_path, audit):
    matrix, store, model = FakeMatrix(), FakeBeing(), FakeModel([DONE])
    inside = provision_inside(CFG, matrix, store, model, tmp_path/'state.json', memory=MemoryAccess(matrix.user_id))
    store.enqueue('matrix:$1', 'matrix', {'kind': 'matrix', **MESSAGE})
    store.claim(inside.owner, 0)
    pending = {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'pending-send', 'function': {
        'name': 'send_matrix', 'arguments': json.dumps({'room_id': ROOM, 'text': 'Once'})}}]}
    store.append_work(1, inside.owner, [pending], [{'model': {}}, audit])
    asyncio.run(matrix.send(ROOM, 'Once', 'e2e_inside-w1-s1'))  # response lost before completion saved
    store.finish_work(1, inside.owner, 'retry')
    work = store.claim(inside.owner, 0)
    outcome, record = asyncio.run(inside.turn(work))
    assert outcome == 'ended', record['error']
    tool_steps = [s['tool'] for s in record['steps'] if 'tool' in s]
    assert tool_steps[0]['result'].startswith('Sent in'), tool_steps
    assert len(matrix.sent) == 1
    assert matrix.sent[0][2] == 'e2e_inside-w1-s1'


def test_a_claimed_recovery_step_does_not_override_budget_stop(tmp_path):
    matrix, store, model = FakeMatrix(), FakeBeing(), FakeModel([])
    inside = provision_inside(CFG, matrix, store, model, tmp_path/'state.json', memory=MemoryAccess(matrix.user_id))
    store.enqueue('matrix:$1', 'matrix', {'kind': 'matrix', **MESSAGE})
    store.claim(inside.owner, 0)
    store.append_work(1, inside.owner, [], [{'allowance_refused': {'refused': 'allowance'}},
                                         {'owner_recovery': {'operation': 'forged'}}])
    store.finish_work(1, inside.owner, 'retry')
    outcome, record = asyncio.run(inside.turn(store.claim(inside.owner, 0)))
    assert outcome == 'failed'
    assert 'AllowanceRefused' in record['error']
    assert model.seen == []


def test_cached_membership_cannot_authorize_a_later_send(tmp_path):
    from unittest.mock import AsyncMock
    matrix, store, model = FakeMatrix(), FakeBeing(), FakeModel([])
    inside = provision_inside(CFG, matrix, store, model, tmp_path/'state.json', memory=MemoryAccess(matrix.user_id))
    inside.rooms = asyncio.run(matrix.joined_rooms())
    current = {room: info for room, info in inside.rooms.items() if room != ROOM}
    matrix.joined_rooms = AsyncMock(return_value=current)
    with pytest.raises(PermissionError):
        asyncio.run(inside._tool('send_matrix', {'room_id': ROOM, 'text': 'Must not send'}, [], 'stable-txn'))
    assert matrix.sent == []


@pytest.mark.parametrize('added_payload_envelope', [False, True])
@pytest.mark.parametrize('first_done', [False, True])
@pytest.mark.parametrize('extra_interruption', [False, True])
def test_pending_reply_uses_original_input_when_new_message_joins(tmp_path, added_payload_envelope, first_done, extra_interruption):
    from tests.test_inside_turns import call
    matrix, store = FakeMatrix(), FakeBeing()
    from agent_context import SelfDescription
    response = call('send_matrix', room_id=ROOM, reply_to='$first', text='Answer to the first question')
    if first_done:
        earlier = call('send_matrix', room_id=ROOM, reply_to='$first', text='First completed part')['message']['tool_calls'][0]
        earlier['id'] = 'first-completed-call'
        response['message']['tool_calls'].insert(0, earlier)
    model = FakeModel([response, DONE])
    self_file = tmp_path/'self.json'
    SelfDescription(self_file, CFG['being'], 'inside').initialize('Fixture inside.')
    cfg = {**CFG, 'self_file':str(self_file)}
    state = tmp_path/'state.json'
    inside = provision_inside(cfg, matrix, store, model, state, memory=MemoryAccess(matrix.user_id))
    store.enqueue('matrix:$first', 'matrix', {'kind':'matrix', **MESSAGE, 'event_id':'$first'})
    work = store.claim(inside.owner, 0)
    send = matrix.send
    async def crash_before_send(*args, **kwargs):
        if args[1] == 'First completed part':
            return await send(*args, **kwargs)
        raise SystemExit('fixture process dies after saving model decision')
    matrix.send = crash_before_send
    with pytest.raises(SystemExit):
        asyncio.run(inside.turn(work))
    matrix.send = send
    store.enqueue('matrix:$later', 'matrix', {'kind':'matrix', **MESSAGE, 'event_id':'$later'})
    restarted = provision_inside(cfg, matrix, store, model, state, memory=MemoryAccess(matrix.user_id))
    resumed = store.claim(restarted.owner, 0)
    if added_payload_envelope:
        for event in resumed['events']:
            event['payload'] = {k: v for k, v in event.items()
                                if k not in ('id', 'source_key', 'taken_on_attempt', 'work_id')}
    if extra_interruption:
        matrix.send = crash_before_send
        with pytest.raises(SystemExit):
            asyncio.run(restarted.turn(resumed))
        assert len(model.seen) == 1
        assert len(matrix.sent) == int(first_done)
        matrix.send = send
        restarted = provision_inside(cfg, matrix, store, model, state, memory=MemoryAccess(matrix.user_id))
        resumed = store.claim(restarted.owner, 0)
    outcome, record = asyncio.run(restarted.turn(resumed))
    assert outcome == 'ended', record['error']
    assert matrix.relations == [('$first', None)] * (1 + int(first_done))
    assert [m[1] for m in matrix.sent] == (['First completed part'] if first_done else []) + ['Answer to the first question']
    # New input remains available for the next decision after the original action resumes.
    from agent_context import inspect_messages
    assert [e['event_id'] for e in inspect_messages(model.seen[-1])['situation']['incoming']] == ['$first', '$later']


@pytest.mark.parametrize('case', ['duplicate', 'orphan', 'legacy_multiple_inputs'])
def test_ambiguous_saved_work_refuses_before_effects_or_inference(tmp_path, case):
    matrix, store, model = FakeMatrix(), FakeBeing(), FakeModel([])
    inside = provision_inside(CFG, matrix, store, model, tmp_path/'state.json', memory=MemoryAccess(matrix.user_id))
    store.enqueue('matrix:$1', 'matrix', {'kind':'matrix', **MESSAGE})
    if case == 'legacy_multiple_inputs':
        store.enqueue('matrix:$2', 'matrix', {'kind':'matrix', **MESSAGE, 'event_id':'$2'})
    store.claim(inside.owner, 0)
    call = {'id':'c1', 'function':{'name':'send_matrix', 'arguments':json.dumps({'room_id':ROOM, 'text':'Must not send'})}}
    saved = [{'role':'assistant', 'content':'', 'tool_calls':[call]}]
    if case == 'duplicate':
        saved[0]['tool_calls'].append(dict(call))
    if case == 'orphan':
        saved = [{'role':'tool', 'tool_call_id':'not-requested', 'content':'unassociated', 'status':'error'}]
    store.append_work(1, inside.owner, saved, [{'model':{}}])
    store.finish_work(1, inside.owner, 'retry')
    outcome, record = asyncio.run(inside.turn(store.claim(inside.owner, 0)))
    assert outcome == 'retry'  # visible refusal; the existing error path retains work for inspection
    assert 'ValueError' in record['error']
    assert matrix.sent == []
    assert model.seen == []


@pytest.mark.parametrize('changed', ['id', 'kind', 'source_key', 'body', 'taken_on_attempt'])
def test_payload_envelope_does_not_excuse_changed_original_input(changed):
    from inside.runtime import pending_inputs
    from apis.being.app import _event
    from datetime import datetime, timezone
    event = _event({'id': 4, 'kind': 'matrix', 'source_key': 'matrix:$first',
                    'taken_on_attempt': 1, 'queued_at': datetime.now(timezone.utc),
                    'payload': {'body': 'original'}})
    original = {k: v for k, v in event.items() if k != 'payload'}
    call = {'id': 'c1', 'function': {'name': 'send_matrix'}}
    work = {'steps': [{'model': {'tool_calls': [call], 'context': {
        'situation': {'incoming': [original]}}}}], 'events': [event]}
    assert pending_inputs(work, call) == [original]
    event[changed] = 'changed'
    with pytest.raises(ValueError, match='absent or ambiguous'):
        pending_inputs(work, call)


def test_old_dialogue_decision_accepts_only_exact_relation_enrichment():
    from inside.runtime import _same_event
    old = {'kind': 'dialogue', 'room_id': '!pair', 'event_id': '$old', 'body': 'Original',
           'relations': {'rel_type': 'm.thread', 'event_id': '$root',
                         'm.in_reply_to': {'event_id': '$prior'}}}
    current = {**old, 'thread': '$root'}
    assert _same_event(current, old)
    assert _same_event({**current, 'payload': dict(old)}, old)
    for field, value in [('thread', '$wrong'), ('reply_to', '$wrong'), ('body', 'Changed'),
                         ('event_id', '$new'), ('relations', {})]:
        assert not _same_event({**current, field: value}, old)
