"""Expand one Matrix-history summary level without flattening its source links."""
import asyncio


def scope_for(room_id, thread=None):
    if not isinstance(room_id, str) or not room_id.startswith('!'):
        raise ValueError('history requires a Matrix room ID')
    if thread is not None and (not isinstance(thread, str) or not thread.startswith('$')):
        raise ValueError('thread requires a Matrix event ID')
    return f'matrix:thread:{room_id}:{thread}' if thread else f'matrix:room:{room_id}'


async def expand(being, matrix, room_id, summary_id, thread=None):
    """Caller must establish current room authority before accessing its summaries."""
    scope = scope_for(room_id, thread)
    summaries = await asyncio.to_thread(being.summaries, scope)
    indexed = {str(item['id']): item for item in summaries}
    if str(summary_id) not in indexed:
        raise ValueError('summary does not exist in the requested history scope')
    summary = indexed[str(summary_id)]
    sources = []
    for key in summary['covers']:
        if summary['level'] == 0:
            event = await matrix.event(room_id, str(key))
            if event.get('event_id') != str(key):
                raise ValueError('Matrix returned a different source event')
            sources.append({'kind': 'message', 'source': event})
        else:
            child = indexed.get(str(key))
            if child is None or child['level'] != summary['level'] - 1:
                raise ValueError('summary has a missing or invalid child link')
            sources.append({'kind': 'summary', 'source': child,
                            'expand': {'room_id': room_id, 'thread': thread, 'summary_id': child['id']}})
    return {'scope': scope, 'summary': summary, 'sources': sources}
