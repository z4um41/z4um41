import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from history.access import require_access
from tests.harness.grants import provision_inside
from tests.test_inside_turns import CFG, FakeBeing, FakeMatrix, FakeModel, ROOM


@pytest.mark.parametrize('grant', [None, {}, {'as': '@other:example', 'room_id': ROOM},
                                   {'as': '@inside:example', 'room_id': '!other:example'}])
def test_bad_authority_cannot_reach_matrix(grant):
    matrix = SimpleNamespace(user_id='@inside:example', joined_members=AsyncMock())
    memory = Mock(access=Mock(return_value=grant))
    with pytest.raises(PermissionError):
        asyncio.run(require_access(memory, matrix, ROOM))
    matrix.joined_members.assert_not_awaited()


@pytest.mark.parametrize('name,args', [
    ('search_memory', {'mode': 'span', 'count': 5, 'scope': {'room_id': ROOM}, 'event_id': '$private'}),
    ('search_memory', {'mode': 'span', 'count': 5, 'scope': {'room_id': ROOM}, 'summary_id': 1}),
    ('search_memory', {'mode': 'literal', 'scope': {'room_id': ROOM}, 'query': 'private', 'count': 5}),
])
def test_inside_revoked_memory_grant_prevents_raw_reads(tmp_path, name, args):
    matrix, being = FakeMatrix(), FakeBeing()
    matrix.event, matrix.page, matrix.thread = AsyncMock(), AsyncMock(), AsyncMock()
    being.summaries = Mock()
    memory = Mock(access=Mock(side_effect=PermissionError('memory revoked')))
    side = provision_inside({**CFG, 'tool_grants': [name]}, matrix, being, FakeModel([]), tmp_path/'state.json', memory=memory)
    with pytest.raises(PermissionError, match='memory revoked'):
        asyncio.run(side._tool(name, args, []))
    matrix.event.assert_not_awaited()
    matrix.page.assert_not_awaited()
    matrix.thread.assert_not_awaited()
    being.summaries.assert_not_called()


def test_automatic_window_rechecks_grant_on_each_assembly(tmp_path):
    from tests.harness.memory import MemoryAccess
    from tests.test_inside_turns import MESSAGE
    matrix, being, model = FakeMatrix(), FakeBeing(), FakeModel([])
    memory = MemoryAccess(matrix.user_id)
    side = provision_inside(CFG, matrix, being, model, tmp_path/'state.json', memory=memory)
    events = [{'kind': 'matrix', **MESSAGE}]
    asyncio.run(side._assemble(events, [], 1))
    matrix.history = AsyncMock(side_effect=AssertionError('revoked history read'))
    being.summaries = Mock(side_effect=AssertionError('revoked summary read'))
    memory.access = Mock(side_effect=PermissionError('revoked'))
    with pytest.raises(PermissionError, match='revoked'):
        asyncio.run(side._assemble(events, [], 1))
    matrix.history.assert_not_awaited()
    being.summaries.assert_not_called()
    assert model.seen == []


def test_configured_background_room_does_not_grant_memory_access(tmp_path):
    from tests.harness.memory import MemoryAccess
    matrix, being = FakeMatrix(), FakeBeing()
    background = '!background:example'
    joined = matrix.joined_rooms
    async def rooms():
        return {**await joined(), background: {'label': 'Background', 'members': [matrix.user_id]}}
    matrix.joined_rooms = rooms
    memory = MemoryAccess(matrix.user_id)
    def grant(room):
        if room == background:
            raise PermissionError('background not granted')
        return {'as': matrix.user_id, 'room_id': room}
    memory.access = grant
    side = provision_inside({**CFG, 'context_conversations': [{'room_id': background}]}, matrix, being,
                  FakeModel([]), tmp_path/'state.json', memory=memory)
    original_history = matrix.history
    async def history(room):
        assert room != background, 'unauthorized history reached'
        return await original_history(room)
    matrix.history = history
    with pytest.raises(PermissionError, match='background not granted'):
        asyncio.run(side._assemble([], [], 1))


def test_saved_context_and_tool_pages_preserve_room_dependencies():
    import json
    from history.access import saved_rooms
    work = {'steps': [{'model': {'context': {'situation': {
        'conversations': [{'room_id': '!window:example'}],
        'associative_memory': {'searches': [{'scope': {'room_id': '!recall:example'},
                                           'matches': [{'text': 'old'}]}]}}}}}],
        'messages': [
            {'role': 'assistant', 'tool_calls': [{'id': 'read', 'function': {
                'name': 'read_work_result', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': 'read', 'status': 'ok',
             'content': {'memory_rooms': ['!source:example'], 'text': 'page'}},
            {'role': 'assistant', 'tool_calls': [{'id': 'search', 'function': {
                'name': 'search_memory', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': 'search', 'status': 'ok',
             'content': json.dumps({'rooms': {'!semantic:example': 'Shared'}, 'found': []})}]}
    assert saved_rooms(work, '!dialogue:example') == [
        '!recall:example', '!semantic:example', '!source:example', '!window:example']


def test_saved_own_dialogue_recall_depends_on_the_dialogue_room():
    # An outside's passive own-dialogue recall has no Matrix room in its scope; on resume it depends on the
    # being's store dialogue, which require_access checks through the being store (#99, attempt 7).
    from history.access import saved_rooms
    work = {'steps': [{'model': {'context': {'situation': {'associative_memory': {'searches': [
        {'scope': {'source': 'own-dialogue'}, 'matches': [{'event_id': '$dialogue-3'}]}]}}}}}]}
    assert saved_rooms(work, '!dialogue:prime.zaum') == ['!dialogue:prime.zaum']


def test_saved_recall_with_an_unknown_scope_refuses_reuse():
    from history.access import saved_rooms
    work = {'steps': [{'model': {'context': {'situation': {'associative_memory': {'searches': [
        {'scope': {'source': 'elsewhere'}, 'matches': [{'text': 'x'}]}]}}}}}]}
    with pytest.raises(PermissionError, match='verifiable memory sources'):
        saved_rooms(work, '!dialogue:prime.zaum')


def test_unattributed_legacy_semantic_result_refuses_reuse():
    from history.access import saved_rooms
    work = {'messages': [
        {'role': 'assistant', 'tool_calls': [{'id': 's', 'function': {
            'name': 'search_memory', 'arguments': '{}'}}]},
        {'role': 'tool', 'tool_call_id': 's', 'content': 'old prose without source-room fields'}]}
    with pytest.raises(PermissionError, match='verifiable memory sources'):
        saved_rooms(work, '!dialogue:example')


def test_revoked_saved_context_blocks_pending_inside_tool_before_resume(tmp_path):
    from tests.harness.memory import MemoryAccess
    from tests.test_inside_turns import call
    matrix, being, model = FakeMatrix(), FakeBeing(), FakeModel([])
    memory = MemoryAccess(matrix.user_id)
    memory.access = Mock(side_effect=PermissionError('old source revoked'))
    side = provision_inside(CFG, matrix, being, model, tmp_path/'state.json', memory=memory)
    side._run_tool = AsyncMock(side_effect=AssertionError('pending action ran'))
    work = {'id': 8, 'events': [], 'messages': [{'role': 'assistant', **call('update_self', text='saved')['message']}],
            'steps': [{'model': {'context': {'situation': {'conversations': [{'room_id': ROOM}]}}}}]}
    with pytest.raises(PermissionError, match='old source revoked'):
        asyncio.run(side._turn(work, {'steps': []}))
    side._run_tool.assert_not_awaited()
    assert model.seen == []


def test_legacy_model_context_cannot_silently_lose_source_dependencies():
    from history.access import saved_rooms
    for context in ('legacy flattened prompt', {'old_format': 'private text'}):
        with pytest.raises(PermissionError, match='verifiable memory sources'):
            saved_rooms({'steps': [{'model': {'context': context}}]}, '!dialogue:example')
