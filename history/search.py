"""Literal search of one authorized Matrix history page, with raw source references."""

DEFINITION = {"type": "function", "function": {
    "name": "search_matrix",
    "description": "Search one page of a joined Matrix room for a case-sensitive literal substring. Optionally filter by sender or thread (null means unthreaded). Results keep raw event IDs. Pass earlier as before to continue; no matches on one page does not mean none in older history. count is the page size, at most 100 messages per call.",
    "parameters": {"type": "object", "additionalProperties": False, "properties": {
        "room_id": {"type": "string"}, "query": {"type": "string"},
        "count": {"type": "integer", "minimum": 1, "maximum": 100},
        "before": {"type": "string"}, "sender": {"type": "string"},
        "thread": {"type": ["string", "null"]}}, "required": ["room_id", "query", "count"]}}}


async def page(matrix, arguments):
    allowed = set(DEFINITION['function']['parameters']['properties'])
    if not isinstance(arguments, dict) or set(arguments) - allowed:
        raise ValueError('search_matrix arguments must use only the declared field names')
    room, query, count = arguments['room_id'], arguments['query'], arguments['count']
    if not isinstance(room, str) or not room.startswith('!'):
        raise ValueError('room_id must identify a Matrix room')
    if not isinstance(query, str) or not query:
        raise ValueError('query must be a nonempty literal substring')
    if type(count) is not int or not 1 <= count <= 100:
        raise ValueError('count must be an integer from 1 to 100 (search_matrix page limit)')
    for key in ('sender', 'before'):
        if key in arguments and (not isinstance(arguments[key], str) or not arguments[key]):
            raise ValueError(f'{key} must be a nonempty string when supplied')
    if 'thread' in arguments and arguments['thread'] is not None and (
            not isinstance(arguments['thread'], str) or not arguments['thread']):
        raise ValueError('thread must be an event ID string or null')
    members = await matrix.joined_members(room)
    if matrix.user_id not in members:
        raise PermissionError('search room is not currently joined')
    data = await matrix.page(room, arguments.get('before'), count)
    matches = []
    for message in data['messages']:
        if message['room_id'] != room:
            raise ValueError('Matrix page returned a message outside the requested room')
        if 'sender' in arguments and message['sender'] != arguments['sender']:
            continue
        if 'thread' in arguments:
            thread = arguments['thread']
            if message.get('thread') != thread and not (thread is not None and message['event_id'] == thread):
                continue
        if query in message['body']:
            matches.append(message)
    return {'scope': {k: arguments[k] for k in ('room_id', 'thread', 'sender') if k in arguments},
            'query': query, 'matching': 'case-sensitive literal substring', 'matches': matches,
            'scanned_messages': len(data['messages']), 'earlier': data['earlier'],
            'exhausted': data['earlier'] is None, 'page_limit': count}
