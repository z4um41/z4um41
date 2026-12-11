import asyncio
from unittest.mock import AsyncMock

import pytest

from inside.matrix import room_events


def event(key, ts):
    return {'event_id': key, 'origin_server_ts': ts, 'type': 'm.room.message',
            'sender': '@peer:example', 'content': {'body': key}}


@pytest.mark.parametrize('times', [(1000, 1000), (2000, 1000)])
def test_room_order_survives_timestamps_and_duplicate_gap_overlap(times):
    first, second = event('$z', times[0]), event('$a', times[1])
    matrix = AsyncMock()
    matrix.gap.return_value = [first, second]
    got = asyncio.run(room_events(matrix, '!room:example',
        {'limited': True, 'prev_batch': 'previous', 'events': [second]}, 'since'))
    assert [e['event_id'] for e in got] == ['$z', '$a']
    matrix.gap.assert_awaited_once_with('!room:example', 'previous', 'since')


def test_incomplete_gap_metadata_is_an_error_before_delivering_events():
    matrix = AsyncMock()
    with pytest.raises(ValueError, match='gap cursor'):
        asyncio.run(room_events(matrix, '!room:example', {'limited': True, 'events': [event('$a', 1)]}, 'since'))
    matrix.gap.assert_not_awaited()


def test_inside_requires_birth_cursor_and_restart_uses_saved_cursor(tmp_path):
    import json
    from tests.harness.grants import provision_inside
    from tests.harness.memory import MemoryAccess
    from tests.test_inside_turns import CFG, FakeMatrix, FakeBeing, FakeModel
    matrix = FakeMatrix()
    cfg = {k: v for k, v in CFG.items() if k != 'initial_matrix_cursor'}
    path = tmp_path/'state.json'
    with pytest.raises(ValueError, match='initial_matrix_cursor'):
        provision_inside(cfg, matrix, FakeBeing(), FakeModel([]), path, memory=MemoryAccess(matrix.user_id))
    assert not path.exists()
    side = provision_inside({**cfg, 'initial_matrix_cursor': 'at-birth'}, matrix, FakeBeing(), FakeModel([]), path,
                  memory=MemoryAccess(matrix.user_id))
    assert json.loads(path.read_text())['since'] == 'at-birth'
    side.state['since'] = 'progressed'
    side._save()
    resumed = provision_inside(cfg, matrix, FakeBeing(), FakeModel([]), path, memory=MemoryAccess(matrix.user_id))
    assert resumed.state['since'] == 'progressed'
    path.write_text(json.dumps({'since': None}))
    with pytest.raises(ValueError, match='saved inside Matrix cursor'):
        provision_inside({**cfg, 'initial_matrix_cursor': 'new'}, matrix, FakeBeing(), FakeModel([]), path,
               memory=MemoryAccess(matrix.user_id))
