"""Read current semantic/source authority before an owned side retrieves history."""
import asyncio


async def require_access(memory, matrix, room_id):
    if room_id is not None and room_id == getattr(matrix, "store_room_id", None):
        # The being's store dialogue (internal-dialogue): the being API admits only this being's two signed
        # sides on every read; the memory API knows Matrix rooms only and has no say over it.
        if matrix.user_id not in await matrix.joined_members(room_id):
            raise PermissionError('this side is not in its store dialogue')
        return
    if memory is None:
        raise PermissionError('history retrieval requires configured memory authorization')
    grant = await asyncio.to_thread(memory.access, room_id)
    if not isinstance(grant, dict) or grant != {'as': matrix.user_id, 'room_id': room_id}:
        raise PermissionError('memory authority does not match this Matrix side and room')
    if matrix.user_id not in await matrix.joined_members(room_id):
        raise PermissionError('history room is no longer joined')


def saved_rooms(work, dialogue_room):
    """Matrix sources in recorded contexts and completed memory-tool returns.

    Stop the whole reuse if a dependency is revoked: model decisions may already
    contain the source, so dropping just the original snippet is insufficient.
    """
    import json
    rooms = set()
    def add(room):
        if not isinstance(room, str) or not room.startswith('!'):
            raise PermissionError('saved memory source lacks a valid room')
        rooms.add(room)
    for step in work.get('steps', []):
        model = step.get('model', {})
        if 'context' not in model:
            continue
        context = model['context']
        if not isinstance(context, dict) or not isinstance(context.get('situation'), dict):
            raise PermissionError('saved model context lacks verifiable memory sources')
        situation = context['situation']
        for window in situation.get('conversations', []):
            if 'room_id' in window:
                add(window['room_id'])
        for search in situation.get('associative_memory', {}).get('searches', []):
            if search.get('matches'):
                scope = search.get('scope')
                if scope == {'source': 'own-dialogue'}:
                    add(dialogue_room)  # the being's store dialogue; require_access checks it there
                elif isinstance(scope, dict) and 'room_id' in scope:
                    add(scope['room_id'])
                else:
                    raise PermissionError('saved recall lacks verifiable memory sources')
    calls = {}
    for message in work.get('messages', []):
        if message['role'] == 'assistant':
            for call in message.get('tool_calls', []):
                calls[call['id']] = call
        elif message['role'] == 'tool' and message.get('status') != 'error':
            call = calls[message['tool_call_id']]
            name = call['function']['name']
            if name in ('read_matrix', 'read_summary', 'search_matrix'):
                add(json.loads(call['function']['arguments'])['room_id'])
            elif name in ('read_dialogue', 'search_dialogue'):
                add(dialogue_room)
            elif name in ('search_memory', 'read_work_result'):
                content = message['content']
                try:
                    data = json.loads(content) if isinstance(content, str) else content
                    if name == 'search_memory' and not isinstance(data['rooms'], dict):
                        raise ValueError('semantic source rooms must be a mapping')
                    dependencies = list(data['rooms']) if name == 'search_memory' else data['memory_rooms']
                    if not isinstance(dependencies, list):
                        raise ValueError('source rooms must be a list')
                    for room in dependencies:
                        add(room)
                except (TypeError, ValueError, KeyError) as error:
                    raise PermissionError(f'saved {name} result lacks verifiable memory sources') from error
    return sorted(rooms)


async def require_saved_access(memory, matrix, work, dialogue_room):
    rooms = saved_rooms(work, dialogue_room)
    for room in rooms:
        await require_access(memory, matrix, room)
    return rooms
