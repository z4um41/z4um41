import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from history.search import page
from tests.harness.grants import provision_inside
from tests.test_inside_turns import CFG, FakeMatrix, FakeBeing, FakeModel, ROOM


def event(key, body, sender='@human:example', thread=None):
    return {'room_id': ROOM, 'event_id': key, 'body': body, 'sender': sender, 'thread': thread, 'ts': 1}


def client(messages, earlier='older'):
    return SimpleNamespace(user_id='@inside:example',
        joined_members=AsyncMock(return_value=['@inside:example']),
        page=AsyncMock(return_value={'messages': messages, 'earlier': earlier}))


def test_scope_filters_keep_sources_and_explicit_continuation():
    messages = [event('$root', 'Aircraft'), event('$reply', 'Aircraft too', thread='$root'),
                event('$other', 'Aircraft', thread='$other-thread'),
                event('$sender', 'Aircraft', sender='@other:example', thread='$root')]
    matrix = client(messages)
    got = asyncio.run(page(matrix, {'room_id': ROOM, 'query': 'Aircraft', 'count': 10,
                                   'thread': '$root', 'sender': '@human:example'}))
    assert got['matches'] == messages[:2]
    assert got['scanned_messages'] == 4 and got['earlier'] == 'older' and not got['exhausted']
    matrix.page.assert_awaited_once_with(ROOM, None, 10)
    empty = asyncio.run(page(matrix, {'room_id': ROOM, 'query': 'aircraft', 'count': 10, 'before': 'older'}))
    assert empty['matches'] == [] and not empty['exhausted']  # Case sensitive, not full-history absence.


def test_unthreaded_filter_and_exhausted_page():
    matrix = client([event('$a', 'match'), event('$b', 'match', thread='$root')], earlier=None)
    got = asyncio.run(page(matrix, {'room_id': ROOM, 'query': 'match', 'count': 2, 'thread': None}))
    assert [m['event_id'] for m in got['matches']] == ['$a'] and got['exhausted']


def test_revoked_access_and_foreign_room_response_fail_explicitly():
    matrix = client([])
    matrix.joined_members.return_value = []
    with pytest.raises(PermissionError):
        asyncio.run(page(matrix, {'room_id': ROOM, 'query': 'x', 'count': 10}))
    matrix.page.assert_not_awaited()
    matrix.joined_members.return_value = [matrix.user_id]
    matrix.page.return_value = {'messages': [{**event('$a', 'x'), 'room_id': '!private:other'}], 'earlier': None}
    with pytest.raises(ValueError, match='outside the requested room'):
        asyncio.run(page(matrix, {'room_id': ROOM, 'query': 'x', 'count': 10}))


@pytest.mark.parametrize('count', [True, 0, 101, '10'])
def test_invalid_page_size_does_not_read(count):
    matrix = client([])
    with pytest.raises(ValueError, match='count'):
        asyncio.run(page(matrix, {'room_id': ROOM, 'query': 'x', 'count': count}))
    matrix.joined_members.assert_not_awaited()


def test_inside_search_requires_grant_and_rechecks_room_each_call(tmp_path):
    matrix = FakeMatrix()
    matrix.page = AsyncMock(return_value={'messages': [event('$found', 'wanted')], 'earlier': None})
    from agent_context import SelfDescription
    self_file = tmp_path/'self.json'
    SelfDescription(self_file, CFG['being'], 'inside').initialize('Test self')
    side = provision_inside({**CFG, 'self_file': str(self_file), 'tool_grants': ['search_memory']}, matrix, FakeBeing(), FakeModel([]), tmp_path/'state.json',
                  memory=Mock(access=Mock(return_value={'as': matrix.user_id, 'room_id': ROOM})))
    args = {'mode': 'literal', 'scope': {'room_id': ROOM}, 'query': 'wanted', 'count': 5}
    got = json.loads(asyncio.run(side._tool('search_memory', args, [])))
    assert got['matches'][0]['event_id'] == '$found'
    matrix.joined_members = AsyncMock(side_effect=PermissionError('revoked'))
    with pytest.raises(PermissionError, match='revoked'):
        asyncio.run(side._tool('search_memory', args, []))
    assert matrix.page.await_count == 1
    side.being.grants = []
    with pytest.raises(PermissionError):
        asyncio.run(side._tool('search_memory', args, []))


@pytest.mark.parametrize('unknown', ['sendr', 'threads', 'room', 'limit'])
def test_unknown_filters_fail_before_reading_any_history(unknown):
    matrix = client([event('$a', 'match'), event('$b', 'match', sender='@other:example')])
    with pytest.raises(ValueError, match='declared field names'):
        asyncio.run(page(matrix, {'room_id': ROOM, 'query': 'match', 'count': 10, unknown: '@human:example'}))
    matrix.joined_members.assert_not_awaited()
    matrix.page.assert_not_awaited()
