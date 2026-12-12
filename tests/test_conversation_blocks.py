from inside.conversations import present, order


def message(key, ts):
    return {'event_id': key, 'room_id': '!room:x', 'thread': None, 'sender': '@person:x', 'body': key, 'ts': ts}


def window(room, items, waking=()):
    return present({'scope': 'matrix:room:' + room, 'room_id': room, 'thread': None,
                    'summaries': [], 'recent': items}, items, waking)


def test_blocks_are_oldest_activity_first_and_waking_last():
    wake = {'room_id': '!old:x', 'event_id': '$old'}
    old = window('!old:x', [message('$old', 1)], [wake])
    newer = window('!new:x', [message('$new', 20)])
    latest = window('!last:x', [message('$last', 30)])
    assert order([old, latest, newer]) == [newer, latest, old]
    assert old['recent'][0]['waking'] is True
    assert 'waking' not in newer['recent'][0]
    assert window('!new:x', [message('$new', 20)], [wake]) == newer


def test_empty_and_tied_conversations_have_stable_order():
    a, b = window('!a:x', []), window('!b:x', [])
    assert order([b, a]) == order([a, b]) == [a, b]


def test_thread_wake_does_not_mark_the_room_block():
    event = {**message('$reply', 1), 'thread': '$root'}
    assert not window('!room:x', [event], [event])['waking']
