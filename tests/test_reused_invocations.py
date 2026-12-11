"""Later model batches may reuse provider IDs without reusing durable effects."""
import asyncio
import copy

import pytest

from agent_context import inspect_messages, SelfDescription
from history.results import bind_invocations
from tests.harness.grants import provision_inside
from tests.harness.memory import MemoryAccess
from tests.test_inside_turns import CFG, FakeBeing, FakeMatrix, FakeModel, call, DONE, MESSAGE, take


def response(name, text):
    result = call(name, text=text, **({'room_id': '!dm:zaum.ai'} if name == 'send_matrix' else {}))
    result['message']['tool_calls'][0]['id'] = 'reused'
    return result


def test_binding_avoids_other_raw_ids_and_preserves_original_input():
    calls = [response('message_inside', 'new')['message']['tool_calls'][0]]
    calls.append({**copy.deepcopy(calls[0]), 'id': 'reused~1'})
    original = copy.deepcopy(calls)
    saved = [{'role': 'assistant', 'tool_calls': [{'id': 'reused'}]}]
    bound = bind_invocations(calls, saved)
    assert [c['id'] for c in bound] == ['reused~2', 'reused~1']
    assert calls == original
    assert bind_invocations(calls, saved) == bound
    with pytest.raises(ValueError, match='duplicate tool invocation'):
        bind_invocations([calls[0], calls[0]], saved)


def test_inside_reused_id_survives_interruption_before_second_effect(tmp_path):
    matrix, store = FakeMatrix(), FakeBeing()
    model = FakeModel([response('send_matrix', 'first'), response('send_matrix', 'second'), DONE])
    path = tmp_path/'self.json'
    SelfDescription(path, CFG['being'], 'inside').initialize('Fixture inside.')
    cfg = {**CFG, 'self_file': str(path)}
    side = provision_inside(cfg, matrix, store, model, tmp_path/'state.json', memory=MemoryAccess(matrix.user_id))
    original = side._run_tool
    async def interrupt(work, record, invocation, events, step):
        if invocation['id'] != 'reused':
            raise ConnectionError('stopped after saving second decision')
        return await original(work, record, invocation, events, step)
    side._run_tool = interrupt
    assert take(side, store, {'kind': 'matrix', **MESSAGE}) == 'retry'
    assert len(matrix.sent) == 1
    restarted = provision_inside(cfg, matrix, store, model, side.state_path, memory=MemoryAccess(matrix.user_id))
    assert take(restarted, store) == 'ended'
    assert [m[1] for m in matrix.sent] == ['first', 'second']
    context = inspect_messages(model.seen[-1])
    assert [r['invocation_id'] for r in context['results']] == ['reused', 'reused~1']
    decisions = [s['model'] for w in store.work.values() for s in w['steps'] if 'model' in s]
    assert [d['provider_tool_calls'][0]['id'] for d in decisions[:2]] == ['reused', 'reused']
    assert len(model.seen) == 3
