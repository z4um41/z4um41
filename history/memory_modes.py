"""Exact reads for the memory tool, under current source authority."""
import asyncio
from history.access import require_access
from history import search, sources


def mode(arguments):
    selected = arguments.get('mode', 'meaning')  # Existing query-only contract.
    if selected not in ('meaning', 'literal', 'span'):
        raise ValueError('unknown memory mode')
    if selected == 'meaning':
        if set(arguments) - {'mode', 'query', 'count', 'scope'} or not isinstance(arguments.get('query'), str) or not arguments['query'].strip():
            raise ValueError('meaning requires a query and accepts no event, summary or page selector')
    return selected


async def read(matrix, store, memory, arguments):
    selected = mode(arguments)
    if selected == 'meaning':
        raise ValueError('meaning search uses the embedding service')
    if set(arguments) - {'mode', 'query', 'count', 'scope', 'before', 'event_id', 'summary_id'}:
        raise ValueError('unknown exact-memory argument')
    count, scope = arguments['count'], arguments['scope']
    if type(count) is not int or not 1 <= count <= 100:
        raise ValueError('exact memory count must be from 1 to 100')
    if not isinstance(scope, dict) or set(scope) - {'room_id', 'thread', 'sender'}:
        raise ValueError('invalid memory scope')
    if 'sender' in scope and (not isinstance(scope['sender'], str) or not scope['sender'].startswith('@')):
        raise ValueError('sender must be a Matrix user ID')
    for key in ('before', 'event_id'):
        if key in arguments and (not isinstance(arguments[key], str) or not arguments[key]):
            raise ValueError(key + ' must be a nonempty string')
    if 'event_id' in arguments and not arguments['event_id'].startswith('$'):
        raise ValueError('event_id must identify a Matrix event')
    if 'summary_id' in arguments and (type(arguments['summary_id']) is not int or arguments['summary_id'] <= 0):
        raise ValueError('summary_id must be a positive integer')
    room = scope.get('room_id')
    sources.scope_for(room, scope.get('thread'))
    await require_access(memory, matrix, room)
    if selected == 'literal':
        if set(arguments) - {'mode', 'query', 'count', 'scope', 'before'}:
            raise ValueError('literal search cannot select an event or summary')
        result = await search.page(matrix, {**scope, 'query': arguments.get('query'), 'count': count,
            **({'before': arguments['before']} if 'before' in arguments else {})})
    else:
        if 'query' in arguments:
            raise ValueError('span does not accept a query')
        if 'summary_id' in arguments:
            if set(arguments) - {'mode', 'count', 'scope', 'summary_id'} or 'sender' in scope:
                raise ValueError('summary expansion cannot combine paging, event or sender selection')
            result = await sources.expand(store, matrix, room, arguments['summary_id'], scope.get('thread'))
            for item in result['sources']:
                if item['kind'] == 'summary':
                    item['open'] = {'mode': 'span', 'count': count, 'scope': scope,
                                    'summary_id': item['source']['id']}
        elif 'event_id' in arguments:
            if 'before' in arguments or set(scope) != {'room_id'}:
                raise ValueError('exact event cannot combine cursor or filters')
            event = await matrix.event(room, arguments['event_id'])
            if event.get('event_id') != arguments['event_id'] or event.get('room_id') != room:
                raise ValueError('Matrix returned a different source event')
            result = {'found': [event]}
        elif scope.get('thread'):
            if 'before' in arguments:
                raise ValueError('whole-thread read does not accept a page cursor')
            result = {'found': await matrix.thread(room, scope['thread']), 'earlier': None}
        else:
            page = await matrix.page(room, arguments.get('before'), count)
            messages = page['messages']
            if 'thread' in scope:
                messages = [m for m in messages if m.get('thread') is None]
            result = {'found': messages, 'earlier': page['earlier']}
        if 'found' in result:
            if any(m['room_id'] != room for m in result['found']):
                raise ValueError('Matrix returned a different source room')
            if 'sender' in scope:
                result['found'] = [m for m in result['found'] if m['sender'] == scope['sender']]
    # Do not return a result obtained across a membership/grant revocation.
    await require_access(memory, matrix, room)
    return {'mode': selected, 'rooms': {room: None}, **result}
