"""Private Matrix notes; retries name the saved model decision, not its attempt."""
import asyncio
import hashlib
from pathlib import Path
import json
from urllib.parse import quote

from inside.matrix import MatrixError


def configuration(cfg):
    value = cfg.get('notebook')
    if (not isinstance(value, dict) or set(value) != {'room', 'indexer', 'join_timeout_s'}
            or not isinstance(value['room'], str) or not value['room'].startswith(('!', '#'))
            or not isinstance(value['indexer'], str) or not value['indexer'].startswith('@')
            or value['indexer'] == cfg['matrix_id']
            or type(value['join_timeout_s']) not in (int, float)
            or not 0 < value['join_timeout_s'] < float('inf')):
        raise ValueError('notebook requires an explicit room ID/alias, indexer identity and positive join_timeout_s')
    configured_indexer = json.loads(Path(cfg['installation_file']).read_text())['memory']['matrix_id']
    if value['indexer'] != configured_indexer:
        raise ValueError('notebook indexer differs from installation memory identity')
    return value


async def _resolve(cfg, matrix, *, create=False):
    value = configuration(cfg)
    target = value['room']
    if target.startswith('#'):
        if not hasattr(matrix, '_notebook_rooms'):
            matrix._notebook_rooms = {}
        if target not in matrix._notebook_rooms:
            try:
                resolved = await matrix._req('GET', '/directory/room/' + quote(target, safe=''))
            except MatrixError as error:
                if not create or error.status != 404:
                    raise
                resolved = await matrix._req('POST', '/createRoom', json={
                    'room_alias_name': target[1:].split(':', 1)[0],
                    'name': cfg['being'] + ' private notebook', 'preset': 'private_chat',
                    'creation_content': {'m.federate': False},
                    'initial_state': [{'type': 'm.room.history_visibility', 'state_key': '',
                                       'content': {'history_visibility': 'joined'}}],
                    'invite': [value['indexer']]})
            matrix._notebook_rooms[target] = resolved['room_id']
        target = matrix._notebook_rooms[target]
    if target == cfg['self_room']['room_id']:
        raise ValueError('notebook must be separate from the scheduled self room')
    return target


async def room(cfg, matrix):
    value = configuration(cfg)
    target = await _resolve(cfg, matrix)
    members = await matrix.active_members(target)
    if members != {cfg['matrix_id']: 'join', value['indexer']: 'join'}:
        raise PermissionError('notebook must contain only its inside and joined indexer, with no other invites')
    return target


async def start(cfg, matrix):
    """The inside creates its own room; only the indexer can accept its invite."""
    value = configuration(cfg)
    target = await _resolve(cfg, matrix, create=True)
    joined = {cfg['matrix_id']: 'join', value['indexer']: 'join'}
    invited = {cfg['matrix_id']: 'join', value['indexer']: 'invite'}
    try:
        async with asyncio.timeout(value['join_timeout_s']):
            while True:
                members = await matrix.active_members(target)
                if members == joined:
                    return target
                if members != invited:
                    raise PermissionError('notebook has unexpected membership or invitations')
                await asyncio.sleep(1)
    except TimeoutError as error:
        raise TimeoutError(
            f"Notebook indexer did not join within notebook.join_timeout_s={value['join_timeout_s']}") from error


async def published(matrix, target):
    """One history read for a publication batch, indexed by durable source identity."""
    return {message['notebook']['identity']: message for message in await matrix.history(target)
            if message['sender'] == matrix.user_id
            and 'identity' in message.get('notebook', {})}


async def write(cfg, matrix, target, text, identity, provenance, existing):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('notebook text must be nonempty')
    key = hashlib.sha256(identity.encode()).hexdigest()
    metadata = {'being': cfg['being'], 'side': 'inside', 'identity': identity, **provenance}
    # Matrix transactions are token-scoped. The batch's history snapshot recovers
    # a lost acknowledgement even after an explicitly replaced token.
    if identity in existing:
        message = existing[identity]
        if message['body'] != text or message['notebook'] != metadata:
            raise ValueError('notebook identity already records different content or provenance')
        return message['event_id']
    event = await matrix.send(target, text, 'notebook-' + key, extra={'zaum.notebook': metadata})
    existing[identity] = {'body': text, 'notebook': metadata, 'event_id': event}
    return event


async def pending(side, work, record):
    entries = work['steps'] + record['steps']
    receipts = {s['notebook']['identity'] for s in entries if 'notebook' in s}
    target = await room(side.cfg, side.matrix)
    existing = None
    for position, step in enumerate(entries):
        model = step.get('model')
        if model is None or not (model.get('content') or '').strip():
            continue
        identity = f"{side.cfg['being']}:inside:work:{work['id']}:step:{position}"
        if identity in receipts:
            continue
        if existing is None:
            existing = await published(side.matrix, target)
        event = await write(side.cfg, side.matrix, target, model['content'], identity,
                            {'kind': 'note', 'work_id': work['id'], 'model_step': position,
                             'call_id': model.get('call_id')}, existing)
        await side._save_step(work, record, [], [{'notebook': {'identity': identity,
                              'room_id': target, 'event_id': event}}])


async def summaries(side, context):
    target = await room(side.cfg, side.matrix)
    existing = None
    for window in context['situation']['conversations']:
        if window.get('room_id') != target:
            continue
        for summary in await asyncio.to_thread(side.being.summaries, window['scope']):
            if existing is None:
                existing = await published(side.matrix, target)
            await write(side.cfg, side.matrix, target, summary['text'],
                f"{side.cfg['being']}:inside:notebook-summary:{summary['id']}",
                {'kind': 'summary', 'summary_id': summary['id'], 'level': summary['level'],
                 'covers': summary['covers'], 'scope': window['scope']}, existing)
