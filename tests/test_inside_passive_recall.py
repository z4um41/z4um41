import asyncio
import tempfile
from pathlib import Path
from unittest.mock import Mock
from agent_context import inspect_messages
from tests.harness.grants import provision_inside
from tests.test_inside_turns import CFG, ROOM, MESSAGE, FakeMatrix, FakeBeing, FakeModel, DONE, take


def test_inside_message_gets_passive_recall_without_an_explicit_tool():
    with tempfile.TemporaryDirectory() as root:
        config = {**CFG, 'passive_memory': {'query_chars': 1000, 'count': 1, 'scopes': [{'room_id': ROOM}]}}
        memory = Mock(search=Mock(return_value={'found': [{
            'room_id': ROOM, 'event_id': '$older', 'sender': '@human:zaum.ai',
            'sent_at': '2026-11-01T00:00:00Z', 'text': 'Earlier question'}]}))
        matrix, being, model = FakeMatrix(), FakeBeing(), FakeModel([DONE])
        memory.access = Mock(side_effect=lambda room: {"as": matrix.user_id, "room_id": room})
        inside = provision_inside(config, matrix, being, model, Path(root)/'state.json', memory=memory)
        assert take(inside, being, {'kind': 'matrix', **MESSAGE, 'body': 'New question'}) == 'ended'
        context = inspect_messages(model.seen[0])
        recall = context['situation']['associative_memory']
        assert recall['searches'][0]['matches'][0]['event_id'] == '$older'
        assert 'New question' in recall['query']
        assert context['results'] == [] and matrix.sent == []


def test_summary_read_rechecks_membership_before_reading_stored_text():
    from unittest.mock import AsyncMock
    import pytest
    with tempfile.TemporaryDirectory() as root:
        matrix, being = FakeMatrix(), FakeBeing()
        being.summaries = Mock(return_value=[])
        memory = Mock(access=Mock(return_value={"as": matrix.user_id, "room_id": ROOM}))
        inside = provision_inside(CFG, matrix, being, FakeModel([]), Path(root)/'state.json', memory=memory)
        # Previous context is not authority for a later tool dispatch.
        inside.rooms = {ROOM: {}}
        rooms = asyncio.run(matrix.joined_rooms())
        del rooms[ROOM]
        matrix.joined_rooms = AsyncMock(return_value=rooms)
        with pytest.raises(PermissionError, match='no longer joined'):
            asyncio.run(inside._tool('search_memory', {'mode': 'span', 'count': 5, 'scope': {'room_id': ROOM}, 'summary_id': 1}, []))
        being.summaries.assert_not_called()
