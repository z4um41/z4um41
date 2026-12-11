from tests.harness.memory import MemoryAccess
import asyncio
import copy
import json
from unittest.mock import Mock

import pytest

from history import results

CALL = {'id': 'c1', 'function': {'name': 'observe', 'arguments': '{"when":"now"}'}}
RESULT = {'role': 'tool', 'tool_call_id': 'c1', 'status': 'ok', 'content': {'text': '東京 ✈\n' * 100}}
WORK = {'id': 42, 'side': 'outside', 'messages': [
    {'role': 'assistant', 'tool_calls': [CALL]}, RESULT]}


def test_unicode_pages_reconstruct_exact_result_with_stable_source():
    client = Mock(read_work=Mock(return_value=WORK))
    ref = results.source(42, CALL, RESULT)
    offset, pieces = 0, []
    while offset is not None:
        page = asyncio.run(results.read(client, 'outside', {**ref, 'offset': offset, 'count': 17}))
        assert len(page['text']) <= 17 and page['source'] == ref
        pieces.append(page['text'])
        offset = page['next_offset']
    restored = json.loads(''.join(pieces))
    assert restored['output'] == RESULT['content']
    assert restored['arguments'] == CALL['function']['arguments']
    assert restored['status'] == 'ok'


@pytest.mark.parametrize('change', ['side', 'id', 'missing', 'duplicate', 'changed'])
def test_wrong_side_work_missing_duplicate_and_changed_results_fail(change):
    work = copy.deepcopy(WORK)
    if change == 'side': work['side'] = 'inside'
    if change == 'id': work['id'] = 43
    if change == 'missing': work['messages'].pop()
    if change == 'duplicate': work['messages'].append(copy.deepcopy(RESULT))
    if change == 'changed': work['messages'][-1]['content'] = 'different'
    client = Mock(read_work=Mock(return_value=work))
    with pytest.raises((PermissionError, ValueError)):
        asyncio.run(results.read(client, 'outside', {**results.source(42, CALL, RESULT), 'offset': 0, 'count': 1}))


def test_invalid_page_arguments_never_read_storage():
    client = Mock()
    args = {**results.source(42, CALL, RESULT), 'offset': 0, 'count': 1}
    for change in ({'offset': -1}, {'count': 12001}, {'count': True}, {'work_id': False}, {'room_id': '!other'}):
        with pytest.raises(ValueError):
            asyncio.run(results.read(client, 'outside', {**args, **change}))
    client.read_work.assert_not_called()


def test_inside_reader_requires_grant_and_uses_inside_scope(tmp_path):
    from agent_context import SelfDescription
    from tests.harness.grants import provision_inside
    from tests.test_inside_turns import CFG, FakeBeing, FakeMatrix, FakeModel
    path = tmp_path/'self.json'
    SelfDescription(path, CFG['being'], 'inside').initialize('Fixture')
    store = FakeBeing()
    work = {**WORK, 'side': 'inside'}
    store.read_work = Mock(return_value=work)
    cfg = {**CFG, 'self_file': str(path), 'tool_grants': ['read_work_result']}
    inside = provision_inside(cfg, FakeMatrix(), store, FakeModel([]), tmp_path/'state.json', memory=MemoryAccess((FakeMatrix()).user_id))
    args = {**results.source(42, CALL, RESULT), 'offset': 0, 'count': 12}
    page = json.loads(asyncio.run(inside._tool('read_work_result', args, [])))
    assert page['next_offset'] == 12
    store.read_work.reset_mock()
    inside.being.grants = []
    with pytest.raises(PermissionError):
        asyncio.run(inside._tool('read_work_result', args, []))
    store.read_work.assert_not_called()


def test_result_page_requires_source_work_authority_and_propagates_dependencies():
    from unittest.mock import AsyncMock
    client = Mock(read_work=Mock(return_value=WORK))
    args = {**results.source(42, CALL, RESULT), 'offset': 0, 'count': 17}
    authorize = AsyncMock(side_effect=PermissionError('source revoked'))
    with pytest.raises(PermissionError, match='source revoked'):
        asyncio.run(results.read(client, 'outside', args, authorize=authorize))
    authorize.assert_awaited_once_with(WORK)
    authorize = AsyncMock(return_value=['!original:example'])
    page = asyncio.run(results.read(client, 'outside', args, authorize=authorize))
    assert page['memory_rooms'] == ['!original:example']
