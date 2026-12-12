"""Create the accounts and rooms a new installation starts with, on an empty Synapse. Run as root. Safe to repeat.

It registers the indexer and the first being's inside and creates the owner's account. The server's administrator
creates the inside's self room and its room with the owner, joins the inside to each by the server's admin API,
gives it control, and leaves. It prints the room identifiers and a first sync position for the inside's configuration.

No session of the inside or the owner is used here. Each registered account's token is written once to a root-only
file for its own process, and its password is discarded. The owner signs in themselves.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from install import ETC, administrator, call, write

CLIENT = '/_matrix/client/v3'


def save(path, document):
    write(path, json.dumps(document))


def must(result, what):
    status, body = result
    if status != 200:
        raise SystemExit(f'{what} failed: {status} {body.get("errcode")}')
    return body


def register(origin, directory, name, token):
    """An account registered the way a child's is: by the installation's registration token."""
    path = directory / (name + '.json')
    if path.exists():
        return json.loads(path.read_text())['user_id']
    payload = {'username': name, 'password': secrets.token_urlsafe(48), 'inhibit_login': False}
    status, body = call(origin, 'POST', CLIENT + '/register', payload)
    while status == 401:
        pending = [s for s in body['flows'][0]['stages'] if s not in body.get('completed', [])]
        if not pending or pending[0] not in ('m.login.registration_token', 'm.login.dummy'):
            raise SystemExit('Unsupported registration stage')
        auth = {'type': pending[0], 'session': body['session'], **({'token': token} if pending[0].endswith('token') else {})}
        status, body = call(origin, 'POST', CLIENT + '/register', {**payload, 'auth': auth})
    account = must((status, body), 'Registration of ' + name)
    save(path, {'user_id': account['user_id'], 'access_token': account['access_token'], 'device_id': account['device_id']})
    return account['user_id']


def create(origin, server_name, token, inside, indexer, owner):
    if os.geteuid() != 0:
        raise SystemExit('Run as root')
    os.umask(0o077)
    directory = ETC / 'accounts'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    indexer_id, inside_id, owner_id = register(origin, directory, indexer, token), register(origin, directory, inside, token), f'@{owner}:{server_name}'
    manifest = directory / 'rooms.json'
    rooms = json.loads(manifest.read_text()) if manifest.exists() else {}
    with administrator(origin) as bearer:
        target = '/_synapse/admin/v2/users/' + quote(owner_id, safe='')
        status, body = call(origin, 'GET', target, bearer=bearer)
        if status == 404:
            password = directory / (owner + '.password')
            write(password, secrets.token_urlsafe(48))
            status, body = call(origin, 'PUT', target, {'password': password.read_text()}, bearer)
            if status != 201:
                raise SystemExit(f'Owner account was not created: {status} {body.get("errcode")}')
        elif status != 200:
            raise SystemExit(f'Owner account could not be checked: {status} {body.get("errcode")}')
        for key, name in (('self_room', 'self'), ('owner_room', 'owner')):
            if key in rooms:
                continue
            room = must(call(origin, 'POST', CLIENT + '/createRoom', {'visibility': 'private', 'preset': 'private_chat',
                'creation_content': {'m.federate': False}, 'invite': [owner_id], 'name': f'{inside} {name}'}, bearer),
                'Room creation')['room_id']
            at = CLIENT + '/rooms/' + quote(room, safe='')
            # The server joins its own local user; the administrator then hands the room over and leaves.
            must(call(origin, 'POST', '/_synapse/admin/v1/join/' + quote(room, safe=''), {'user_id': inside_id}, bearer), 'Join of the inside')
            powers = must(call(origin, 'GET', at + '/state/m.room.power_levels', bearer=bearer), 'Power levels')
            powers['users'][inside_id] = 100
            must(call(origin, 'PUT', at + '/state/m.room.power_levels', powers, bearer), 'Handing the room over')
            must(call(origin, 'POST', at + '/leave', {}, bearer), 'Leaving the room')
            rooms[key] = room
            save(manifest, rooms)
        # Synapse's sync positions are the server's, not one account's, so the administrator's serves the inside.
        position = must(call(origin, 'GET', CLIENT + '/sync?timeout=0', bearer=bearer), 'Sync position')['next_batch']
    print(json.dumps({'inside': inside_id, 'indexer': indexer_id, 'owner': owner_id,
                      **rooms, 'initial_matrix_cursor': position, 'credentials': str(directory)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', required=True)
    parser.add_argument('--server-name', required=True)
    parser.add_argument('--registration-token', type=Path, required=True)
    parser.add_argument('--inside', required=True, help='localpart of the first being')
    parser.add_argument('--indexer', required=True, help='localpart of the memory indexer')
    parser.add_argument('--owner', required=True, help="localpart of the owner's account")
    args = parser.parse_args()
    create(args.origin, args.server_name, args.registration_token.read_text().strip(), args.inside, args.indexer, args.owner)
