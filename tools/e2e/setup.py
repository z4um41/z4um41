"""Explicit one-time host setup: sudo python -m tools.e2e.setup.

Creates only acceptance-test identities/data. Config backup is adjacent to the
live API config; recreate the existing Compose container to load that mapping.
No installation envelope is created or changed.
"""
import json
import os
import secrets
import shutil
import subprocess
import tomllib
from datetime import datetime, timezone

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption
from client.signing import public_b64, load_private_key
from tools.e2e.common import BEING, INSIDE, PERSON, ROOT, REPO, ROUTE, sql, write_json


def register(client, username, registration_token):
    path = ROOT / (username + '.json')
    if path.exists():
        account = json.loads(path.read_text())
    else:
        account = {'username': username, 'password': secrets.token_urlsafe(48)}
        write_json(path, account)
    if 'access_token' in account:
        response = client.get('/account/whoami', headers={'Authorization': 'Bearer ' + account['access_token']})
        response.raise_for_status()
        if response.json()['user_id'] != '@' + username + ':zaum.ai':
            raise ValueError('Stored Matrix identity differs')
        return account
    payload = {'username': username, 'password': account['password'], 'inhibit_login': False}
    response = client.post('/register', json=payload)
    if response.status_code == 400 and response.json().get('errcode') == 'M_USER_IN_USE':
        response = client.post('/login', json={'type': 'm.login.password',
            'identifier': {'type': 'm.id.user', 'user': username}, 'password': account['password']})
    elif response.status_code == 401:
        challenge = response.json()
        for _ in range(4):
            pending = [s for s in challenge['flows'][0]['stages'] if s not in challenge.get('completed', [])]
            if not pending or pending[0] not in ('m.login.registration_token', 'm.login.dummy'):
                raise ValueError('Unsupported registration authentication stage')
            auth = {'type': pending[0], 'session': challenge['session']}
            if pending[0] == 'm.login.registration_token':
                auth['token'] = registration_token
            response = client.post('/register', json={**payload, 'auth': auth})
            if response.status_code != 401:
                break
            challenge = response.json()
    if response.status_code != 200:
        raise RuntimeError(f'Matrix registration/login failed: HTTP {response.status_code}')
    account.update(response.json())
    write_json(path, account)
    return account


def main():
    if os.geteuid() != 0:
        raise SystemExit('Run setup as root on primary-host')
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = tomllib.loads(open('/etc/tuwunel/tuwunel.toml').read())['global']
    from pathlib import Path
    token = Path(config['registration_token_file']).read_text().strip()
    with httpx.Client(base_url='http://127.0.0.1:8008/_matrix/client/v3', timeout=30) as client:
        inside = register(client, 'zaum-e2e-inside', token)
        person = register(client, 'zaum-e2e-person', token)
        manifest = ROOT / 'fixture.json'
        if not manifest.exists():
            response = client.post('/createRoom', headers={'Authorization': 'Bearer ' + person['access_token']},
                json={'visibility': 'private', 'preset': 'private_chat',
                      'creation_content': {'m.federate': False}, 'invite': [INSIDE],
                      'name': 'ZAUM installation acceptance test'})
            response.raise_for_status()
            write_json(manifest, {'room_id': response.json()['room_id']})
        room = json.loads(manifest.read_text())['room_id']
        response = client.post('/join/' + room, json={},
                               headers={'Authorization': 'Bearer ' + inside['access_token']})
        response.raise_for_status()
    key_path = ROOT / 'inside-key'
    if not key_path.exists():
        key_path.write_bytes(Ed25519PrivateKey.generate().private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    public = public_b64(load_private_key(key_path.read_bytes()))
    write_json(ROOT / 'keys.json', {'being': BEING, 'sides': {'inside': {'public_key_b64': public}}})
    if subprocess.run(['id', BEING + '_api'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        subprocess.run(['useradd', '--system', '--no-create-home', '--shell', '/usr/sbin/nologin', BEING + '_api'], check=True)
    exists = sql('postgres', "SELECT 1 FROM pg_database WHERE datname='e2e_inside'")
    if not exists:
        sql('postgres', (REPO / 'beings/prime/db/000_birth.sql').read_text().replace('prime', BEING))
    for migration in sorted((REPO / 'beings/prime/db').glob('*.sql')):
        if migration.name.startswith('000'):
            continue
        table = sql(BEING, "SELECT to_regclass('being.migrations')")
        if table and sql(BEING, f"SELECT 1 FROM being.migrations WHERE name='{migration.stem}'"):
            continue
        sql(BEING, 'BEGIN;\n' + migration.read_text().replace('prime', BEING) + '\nCOMMIT;')
    sql('zaum_models', f"""BEGIN;
        INSERT INTO models.allowances (being,side,scope,budget_usd,set_by,reason,owned_calls_per_hour,owned_seconds_per_hour,tool_limits)
        SELECT '{BEING}','inside','standing',0,'e2e setup','Approved e2e-inside-turn #225/#226',100,36000,
        '{{"embedding":{{"calls_per_hour":100,"seconds_per_hour":36000}}}}'::jsonb
        WHERE NOT EXISTS (SELECT 1 FROM models.allowances WHERE being='{BEING}' AND side='inside' AND scope='standing');
        INSERT INTO models.pointers (being,side,kind,route,fallbacks,set_by,reason)
        SELECT '{BEING}','inside',kind,'{ROUTE}',ARRAY[]::text[],'e2e setup','Approved e2e-inside-turn'
        FROM (VALUES ('chat'),('summary')) AS k(kind)
        WHERE NOT EXISTS (SELECT 1 FROM models.pointers p WHERE p.being='{BEING}' AND p.side='inside' AND p.kind=k.kind);
        COMMIT;""")
    api_path = Path('/etc/zaum/api/config.json')
    api = json.loads(api_path.read_text())
    if INSIDE in api['insides'] and api['insides'][INSIDE] != BEING:
        raise ValueError('API test identity already maps to another being')
    if INSIDE not in api['insides']:
        shutil.copy2(api_path, api_path.with_name('config.json.before-e2e-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')))
        api['insides'][INSIDE] = BEING
        write_json(api_path, api)
    print('Setup complete: two test users, private room, dedicated store, mock pointers and API mapping.')
    print('Recreate the existing API Compose container to load its updated config; keep its image unchanged.')


if __name__ == '__main__':
    main()
