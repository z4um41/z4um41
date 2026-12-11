"""Address saved tool results without copying them into every model request."""
import asyncio
import copy
import hashlib
import json

PAGE_CHARS = 12000
TOOL = {'type': 'function', 'function': {
    'name': 'read_work_result',
    'description': 'Read a saved tool result from your own side, as pages of canonical JSON. Use its source reference. '
                   'Offsets/counts are Unicode characters; count is 1..12000 (history.results.PAGE_CHARS). '
                   'Concatenate pages before parsing JSON; sha256 identifies the complete result.',
    'parameters': {'type': 'object', 'properties': {
        'work_id': {'type': 'integer', 'minimum': 1}, 'invocation_id': {'type': 'string'},
        'sha256': {'type': 'string'}, 'offset': {'type': 'integer', 'minimum': 0},
        'count': {'type': 'integer', 'minimum': 1, 'maximum': PAGE_CHARS}},
        'required': ['work_id', 'invocation_id', 'sha256', 'offset', 'count'], 'additionalProperties': False}}}


def bind_invocations(calls, saved):
    """Give later batches distinct saved identities before any call executes.

    Provider IDs need only distinguish calls within their own response. Keep
    unchanged IDs when possible; disambiguate reuse against persisted work and
    the entire new batch. Callers save the original provider calls separately.
    Never rewrite existing work or infer how ambiguous old results were paired.
    """
    ids = [c.get('id') for c in calls]
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('model returned invalid or duplicate tool invocation IDs; no calls in this batch ran')
    prior = {c['id'] for m in saved if m['role'] == 'assistant' for c in m.get('tool_calls', [])}
    reserved = prior | set(ids)
    bound = copy.deepcopy(calls)
    for call in bound:
        original = call['id']
        if original not in prior:
            continue
        suffix = 1
        while f'{original}~{suffix}' in reserved:
            suffix += 1
        call['id'] = f'{original}~{suffix}'
        reserved.add(call['id'])
    return bound


def pending_invocations(saved):
    """Validate sequential saved batches before returning their unfinished suffix.

    Both reference runtimes execute tools in response order and save each result
    before proceeding. A later decision/input cannot precede that batch's last
    result. Old ambiguous records require inspection, not guessed associations.
    """
    pending, seen = [], set()
    for message in saved:
        if not isinstance(message, dict):
            raise ValueError('saved work contains a malformed message')
        role = message.get('role')
        if role == 'tool':
            if not pending or message.get('tool_call_id') != pending[0]['id']:
                raise ValueError('saved tool result is out of order, duplicate or unassociated')
            pending.pop(0)
            continue
        if pending:
            raise ValueError('saved input or model decision precedes completion of its tool batch')
        if role == 'assistant':
            calls = message.get('tool_calls', [])
            if calls is None:
                calls = []
            if not isinstance(calls, list):
                raise ValueError('saved tool batch must be a list')
            for call in calls:
                if (not isinstance(call, dict) or not isinstance(call.get('id'), str) or not call['id']
                        or call['id'] in seen or not isinstance(call.get('function'), dict)
                        or not isinstance(call['function'].get('name'), str) or not call['function']['name']):
                    raise ValueError('saved work has malformed or duplicate tool invocation IDs')
                seen.add(call['id'])
            pending = list(calls)
        elif role not in ('user', 'system'):
            raise ValueError('saved work contains an unknown message role')
    return pending


def encoded(call, message):
    return json.dumps({'tool': call['function']['name'], 'arguments': call['function']['arguments'],
                       'status': message.get('status', 'unknown'), 'output': message['content']},
                      ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def source(work_id, call, message):
    return {'work_id': work_id, 'invocation_id': call['id'],
            'sha256': hashlib.sha256(encoded(call, message).encode('utf-8')).hexdigest()}


async def read(being, side, args, *, authorize=None):
    if set(args) != {'work_id', 'invocation_id', 'sha256', 'offset', 'count'}:
        raise ValueError('provide the exact result reference, offset and count')
    if type(args['work_id']) is not int or args['work_id'] <= 0:
        raise ValueError('work_id must be a positive integer')
    if not isinstance(args['invocation_id'], str) or not args['invocation_id']:
        raise ValueError('invocation_id must be nonempty text')
    if type(args['offset']) is not int or args['offset'] < 0 or type(args['count']) is not int or not 1 <= args['count'] <= PAGE_CHARS:
        raise ValueError(f'offset must be nonnegative and count must be 1..{PAGE_CHARS}')
    # The signed being API enforces side RLS. Check returned identity too; no arbitrary SQL/path/room access.
    work = await asyncio.to_thread(being.read_work, args['work_id'])
    if work.get('id') != args['work_id'] or work.get('side') != side:
        raise PermissionError('work result belongs to another work or side')
    calls = [call for message in work['messages'] if message['role'] == 'assistant'
             for call in message.get('tool_calls', []) if call['id'] == args['invocation_id']]
    results = [message for message in work['messages']
               if message['role'] == 'tool' and message['tool_call_id'] == args['invocation_id']]
    if len(calls) != 1 or len(results) != 1:
        raise ValueError('result reference must identify exactly one saved invocation and result')
    reference = source(work['id'], calls[0], results[0])
    if args['sha256'] != reference['sha256']:
        raise ValueError('saved result differs from its source digest')
    memory_rooms = await authorize(work) if authorize is not None else []
    text = encoded(calls[0], results[0])
    offset = args['offset']
    if offset > len(text):
        raise ValueError('offset is beyond this result')
    end = min(len(text), offset + args['count'])
    return {'source': reference, 'memory_rooms': memory_rooms, 'encoding': 'canonical JSON, UTF-8 digest; Unicode character offsets',
            'offset': offset, 'total_chars': len(text), 'text': text[offset:end],
            'next_offset': end if end < len(text) else None}
