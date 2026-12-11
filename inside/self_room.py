"""The inside invites the installation indexer using only its own Matrix token."""
import asyncio
import json
from pathlib import Path
from urllib.parse import quote
from inside.matrix import MatrixError


def allowed(cfg):
    members = cfg['self_room']['allowed_members']
    indexer = json.loads(Path(cfg['installation_file']).read_text())['memory']['matrix_id']
    if (not isinstance(members, list) or any(not isinstance(m, str) or not m.startswith('@') for m in members)
            or len(set(members)) != len(members)
            or not isinstance(indexer, str) or not indexer.startswith('@')):
        raise ValueError('self room needs explicit allowed_members')
    return sorted(set(members) | {indexer}), indexer


async def start(cfg, matrix):
    from inside.notebook import configuration
    timeout = configuration(cfg)['join_timeout_s']
    room = cfg['self_room']['room_id']
    if not isinstance(room, str) or not room.startswith('!'):
        raise ValueError('self room requires a Matrix room ID')
    permitted, indexer = allowed(cfg)
    permitted = set(permitted)
    members = await matrix.active_members(room)
    if members.get(matrix.user_id) != 'join' or not set(members).issubset(permitted):
        raise PermissionError('self room is not joined or contains an unauthorized member/invitation')
    if indexer not in members:
        path = '/rooms/' + quote(room, safe='')
        powers = await matrix._req('GET', path + '/state/m.room.power_levels')
        # These defaults are Matrix protocol semantics, not guessed privileges.
        own = powers.get('users', {}).get(matrix.user_id, powers.get('users_default', 0))
        required = powers.get('invite', 0)
        if own < required:
            raise PermissionError(f'Self room {room} cannot invite indexer; power_state=' + json.dumps(powers, sort_keys=True))
        try:
            await matrix._req('POST', path + '/invite', json={'user_id': indexer})
        except MatrixError as error:
            if error.status == 403:
                powers = await matrix._req('GET', path + '/state/m.room.power_levels')
                raise PermissionError(f'Self room {room} refused indexer invitation; power_state=' + json.dumps(powers, sort_keys=True)) from error
            raise
    try:
        async with asyncio.timeout(timeout):
            while True:
                members = await matrix.active_members(room)
                if members.get(matrix.user_id) != 'join' or not set(members).issubset(permitted):
                    raise PermissionError('self room membership changed outside the allowed set')
                if members.get(indexer) == 'join':
                    return room
                if members.get(indexer) != 'invite':
                    raise PermissionError('self room indexer invitation is absent')
                await asyncio.sleep(1)
    except TimeoutError as error:
        raise TimeoutError(f'Self room {room}: indexer did not join within notebook.join_timeout_s={timeout}') from error

