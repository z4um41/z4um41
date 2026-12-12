import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import pytest
from history.sources import expand

ROOM = '!dialogue:example'


def store():
    return SimpleNamespace(summaries=Mock(return_value=[
        {'id': 1, 'level': 0, 'covers': ['$a', '$b'], 'text': 'Fine'},
        {'id': 2, 'level': 1, 'covers': ['1'], 'text': 'Coarse'}]))


def test_expand_coarse_then_raw_preserves_scope_and_sources():
    being = store()
    matrix = SimpleNamespace(event=AsyncMock(side_effect=lambda room, key: {'room_id': room, 'event_id': key, 'body': key}))
    coarse = asyncio.run(expand(being, matrix, ROOM, 2, '$thread'))
    assert coarse['sources'][0]['expand'] == {'room_id': ROOM, 'thread': '$thread', 'summary_id': 1}
    matrix.event.assert_not_awaited()
    raw = asyncio.run(expand(being, matrix, **coarse['sources'][0]['expand']))
    assert [source['source']['event_id'] for source in raw['sources']] == ['$a', '$b']
    being.summaries.assert_called_with(f'matrix:thread:{ROOM}:$thread')


def test_missing_child_is_an_error_not_an_empty_success():
    being = store()
    being.summaries.return_value = [{'id': 2, 'level': 1, 'covers': ['missing'], 'text': 'Broken'}]
    with pytest.raises(ValueError, match='missing or invalid child'):
        asyncio.run(expand(being, SimpleNamespace(), ROOM, 2))


def test_summary_ids_cannot_cross_requested_scope():
    being = SimpleNamespace(summaries=Mock(return_value=[]))
    with pytest.raises(ValueError, match='requested history scope'):
        asyncio.run(expand(being, SimpleNamespace(), ROOM, 1))
