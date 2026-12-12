"""Conversation ordering and wake markers, without changing history contents."""
import copy


def present(window, items, waking):
    result = copy.deepcopy(window)
    wake_ids = {event['event_id'] for event in waking
                if event.get('room_id') == window['room_id'] and event.get('thread') == window['thread']
                and event.get('event_id')}
    result['waking'] = bool(wake_ids)
    for message in result['recent']:
        if message['event_id'] in wake_ids:
            message['waking'] = True
    timestamps = [item['ts'] for item in items]
    if any(type(value) is not int for value in timestamps):
        raise ValueError('conversation messages require Matrix timestamps')
    result['last_activity_ts'] = max(timestamps) if timestamps else None
    return result


def order(windows):
    """Legacy non-Matrix records stay readable before the ordered Matrix blocks."""
    return sorted(windows, key=lambda window: (
        window.get('waking', False), window.get('last_activity_ts') is not None,
        window.get('last_activity_ts') or 0, window['scope']))
