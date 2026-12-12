"""Reviewed root-only bootstrap; Matrix owns users and rooms, config holds their IDs."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import stat
import sys
from urllib.parse import quote

import httpx


def private(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise ValueError('Expected a root-only regular file: ' + str(path))
    return path.read_text()


def write(path, text):
    with path.open('x') as out:
        os.chmod(path, 0o600)
        out.write(text)


def registration(directory, destination, server):
    token_path = directory / 'as-token'
    if not token_path.exists():
        write(token_path, secrets.token_urlsafe(48) + '\n')
    token, hs = private(token_path).strip(), private(directory / 'hs-token').strip()
    # An outgoing/pull-only AS needs no transaction callback. No events are acked or discarded.
    import re
    document = dict(id='zaum-pair', url=None, as_token=token, hs_token=hs,
        sender_localpart='zaum-pair', rate_limited=False,
        namespaces={'users': [{'regex': '^@zaum-outside-[a-z][a-z0-9_]*:' + re.escape(server) + '$', 'exclusive': True}],
                    'aliases': [], 'rooms': []})
    text = json.dumps(document, indent=2) + '\n'  # JSON is also valid YAML.
    if destination.exists():
        if json.loads(private(destination)) != document:
            raise ValueError('Existing application-service registration differs')
    else:
        write(destination, text)
    print('Application-service registration prepared; no credentials printed')


def pair(directory, being, inside_account, server, indexer):
    path = directory / 'config.json'
    config = json.loads(private(path))
    account = json.loads(private(inside_account))
    inside = account['user_id']
    if config['insides'].get(inside) != being:
        raise ValueError('Inside account is not registered for this being')
    outside = '@zaum-outside-' + being + ':' + server
    token = private(directory / 'as-token').strip()
    with httpx.Client(base_url=config['homeserver'].rstrip('/') + '/_matrix/client/v3',
                      timeout=10, trust_env=False) as http:
        def request(method, route, *, as_inside=False, body=None):
            result = http.request(method, route, params={} if as_inside else {'user_id': outside},
                headers={'Authorization': 'Bearer ' + (account['access_token'] if as_inside else token)}, json=body)
            if result.status_code != 200:
                # A rerun after successful registration is the only accepted conflict.
                if route == '/register' and result.status_code == 400 and result.json().get('errcode') == 'M_USER_IN_USE':
                    return None
                raise RuntimeError(f'Matrix {method} {route}: HTTP {result.status_code}')
            return result.json()
        request('POST', '/register', body={'type': 'm.login.application_service',
            'username': outside[1:].split(':')[0], 'inhibit_login': True})
        if request('GET', '/account/whoami')['user_id'] != outside:
            raise ValueError('AS masquerade returned a different user')
        rooms = request('GET', '/joined_rooms')['joined_rooms']
        if len(rooms) > 1:
            raise ValueError('Outside has more than one room; do not guess which one is its pair')
        if rooms:
            room = rooms[0]
        else:
            room = request('POST', '/createRoom', body={'preset': 'private_chat',
                'creation_content': {'m.federate': False}, 'invite': [inside, indexer]})['room_id']
        request('POST', '/join/' + quote(room, safe=''), as_inside=True, body={})
        members = request('GET', '/rooms/' + quote(room, safe='') + '/joined_members')['joined']
        if not {inside, outside} <= set(members) <= {inside, outside, indexer}:
            raise ValueError('Pair room has unexpected members')
        if indexer not in members:
            states = request('GET', '/rooms/' + quote(room, safe='') + '/members')['chunk']
            membership = next((event['content']['membership'] for event in states
                if event['type'] == 'm.room.member' and event['state_key'] == indexer), None)
            if membership not in ('invite', 'join'):
                request('POST', '/rooms/' + quote(room, safe='') + '/invite', body={'user_id': indexer})
    from api.dialogue import Settings
    expected = {'inside': inside, 'outside': outside, 'room': room, 'indexer': indexer}
    # Explicit release settings; future being-management updates the registry.
    if 'dialogue' not in config:
        config['dialogue'] = dict(timeout_s=10, page_size=100, poll_interval_s=1, max_wait_s=30, pairs={})
    previous = config['dialogue']['pairs'].get(being)
    if previous is not None and {**previous, 'indexer': previous.get('indexer', indexer)} != expected:
        raise ValueError('Existing pair registration differs')
    config['dialogue']['pairs'][being] = expected
    Settings.model_validate(config['dialogue'])
    backup = path.with_name('config.before-pair-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    write(backup, private(path))
    temporary = path.with_suffix('.pair.tmp')
    write(temporary, json.dumps(config, indent=2) + '\n')
    temporary.replace(path)
    print(json.dumps({'being': being, **expected, 'backup': str(backup)}))


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    if os.geteuid() != 0:
        raise SystemExit('Run as root')
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('--api-directory', type=Path, required=True)
    parser.add_argument('--server', required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    reg = commands.add_parser('registration')
    reg.add_argument('--output', type=Path, required=True)
    create = commands.add_parser('pair')
    create.add_argument('--being', required=True)
    create.add_argument('--inside-account', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'registration':
        registration(args.api_directory, args.output, args.server)
    else:
        installation = json.loads((Path(__file__).resolve().parents[2] / 'installation.json').read_text())
        pair(args.api_directory, args.being, args.inside_account, args.server, installation['memory']['matrix_id'])
