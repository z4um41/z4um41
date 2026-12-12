"""Validate the entire saved sequence before resuming any pending effect."""
import asyncio
import copy

import pytest

from agent_context import SelfDescription
from tests.harness.grants import provision_inside
from tests.harness.memory import MemoryAccess
from tests.test_inside_turns import CFG, FakeBeing, FakeMatrix, FakeModel, DONE, MESSAGE, call


@pytest.fixture(params=['inside'])
def runtime(request, tmp_path):
    matrix, store, model = FakeMatrix(), FakeBeing(), FakeModel([DONE])
    path = tmp_path/'self.json'
    SelfDescription(path, CFG['being'], 'inside').initialize('Fixture inside.')
    side = provision_inside({**CFG, 'self_file':str(path)}, matrix, store, model, tmp_path/'state.json',
                            memory=MemoryAccess(matrix.user_id))
    store.enqueue('matrix:$one', 'matrix', {'kind':'matrix', **MESSAGE})
    name, args = 'send_matrix', {'room_id':'!dm:zaum.ai', 'text':'pending effect'}
    work = store.claim(side.owner, 0)
    invocation = call(name, **args)['message']['tool_calls'][0]
    invocation['id'] = 'a'
    yield side, store, model, matrix, work, invocation


def result(identifier):
    return {'role':'tool', 'tool_call_id':identifier, 'content':'saved', 'status':'ok'}


def assistant(calls):
    return {'role':'assistant', 'content':'', 'tool_calls':calls}


@pytest.mark.parametrize('case', ['out_of_order', 'later_model', 'orphan', 'duplicate_result', 'input_during_batch'])
def test_malformed_sequence_never_executes_pending_calls(runtime, case):
    side, store, model, matrix, work, first = runtime
    second = {**copy.deepcopy(first), 'id':'b'}
    histories = {
        'out_of_order': [assistant([first, second]), result('b')],
        'later_model': [assistant([first]), assistant([second])],
        'orphan': [result('unknown'), assistant([first])],
        'duplicate_result': [assistant([first, second]), result('a'), result('a')],
        'input_during_batch': [assistant([first]), {'role':'user', 'content':'new request'}],
    }
    store.append_work(work['id'], side.owner, histories[case], [{'model':{}}])
    work = store.claim(side.owner, 0)
    outcome, record = asyncio.run(side.turn(work))
    assert outcome == 'retry' and 'ValueError' in record['error']
    assert not matrix.sent
    assert model.seen == [] and model.quote_requests == []


def test_valid_partial_batch_executes_only_remaining_suffix(runtime):
    side, store, model, matrix, work, first = runtime
    second = {**copy.deepcopy(first), 'id':'b'}
    store.append_work(work['id'], side.owner, [assistant([first, second]), result('a')], [{'model':{}}, {'tool':{}}])
    outcome, record = asyncio.run(side.turn(store.claim(side.owner, 0)))
    assert outcome == 'ended', record['error']
    assert len(matrix.sent) == 1
