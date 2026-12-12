"""Install Synapse on the host's Postgres, beside the running homeserver. Run as root. Safe to repeat.

It creates the `matrix` database and its role, writes Synapse's configuration with generated secrets,
copies the existing application service registration, starts the container on a spare local port, and
makes the installation's existing child registration token valid there.
It changes nothing the running installation uses.
"""
import argparse
import contextlib
import hashlib
import hmac
import json
import os
from pathlib import Path
import pwd
import secrets
import subprocess
import sys
import time
import urllib.error
from urllib.parse import quote
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from disposable import SYNAPSE

ETC, DATA, NAME = Path('/etc/zaum/matrix'), Path('/var/lib/zaum/matrix'), 'zaum-matrix'


def psql(sql, database='postgres'):
    return subprocess.run(['sudo', '-u', 'postgres', 'psql', '-X', '-At', '-v', 'ON_ERROR_STOP=1', '-d', database],
                          input=sql, text=True, check=True, capture_output=True).stdout.strip()


def write(path, text):
    """Write a file that is private from its first byte, whatever the caller's umask."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as handle:
        os.fchmod(descriptor, 0o600)
        handle.write(text)


def secret(name):
    path = ETC / name
    if not path.exists():
        write(path, secrets.token_urlsafe(48))
    return path.read_text()


def account():
    """The host identity Synapse runs as. It is this server's alone, so its files are no other account's."""
    try:
        return pwd.getpwnam(NAME)
    except KeyError:
        subprocess.run(['useradd', '--system', '--no-create-home', '--shell', '/usr/sbin/nologin', NAME], check=True)
        return pwd.getpwnam(NAME)


def install(server_name, port, registration, token, limits):
    if os.geteuid() != 0:
        raise SystemExit('Run as root')
    os.umask(0o077)
    owner = account()
    ETC.mkdir(mode=0o700, parents=True, exist_ok=True)
    (DATA / 'appservices').mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(DATA, 0o700)
    password = secret('database-password')
    if psql("SELECT 1 FROM pg_roles WHERE rolname='synapse'") != '1':
        psql('CREATE ROLE synapse LOGIN')
    psql("ALTER ROLE synapse PASSWORD '" + password + "'")
    if psql("SELECT 1 FROM pg_database WHERE datname='matrix'") != '1':
        psql("CREATE DATABASE matrix OWNER synapse ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0")
    service = DATA / 'appservices' / registration.name
    document = json.loads(registration.read_text()) if registration.read_text().lstrip().startswith('{') else None
    if document is None:
        import yaml
        document = yaml.safe_load(registration.read_text())
    # Synapse limits application service users unless the registration says otherwise.
    document['rate_limited'] = False
    write(service, json.dumps(document))
    config = DATA / 'homeserver.yaml'
    write(config,
        f'server_name: "{server_name}"\npid_file: /data/homeserver.pid\nreport_stats: false\n'
        'trusted_key_servers: []\nmedia_store_path: /data/media\nsigning_key_path: /data/signing.key\n'
        f'registration_shared_secret: "{secret("registration-shared-secret")}"\n'
        f'macaroon_secret_key: "{secret("macaroon-secret")}"\nform_secret: "{secret("form-secret")}"\n'
        'enable_registration: true\nregistration_requires_token: true\n'
        f'listeners:\n  - port: {port}\n    type: http\n    tls: false\n    x_forwarded: true\n'
        '    bind_addresses: ["127.0.0.1"]\n    resources: [{names: [client]}]\n'
        'database:\n  name: psycopg2\n'
        f'  args: {{user: synapse, password: "{password}", database: matrix, host: 127.0.0.1, cp_min: 2, cp_max: 10}}\n'
        f'app_service_config_files: ["/data/appservices/{registration.name}"]\n' + limits)
    if not (DATA / 'signing.key').exists():
        subprocess.run(['docker', 'run', '--rm', '--user', '0:0', '--network', 'none', '-v', f'{DATA}:/data', '--entrypoint',
                        'python', SYNAPSE, '-m', 'synapse.app.homeserver', '-c', '/data/homeserver.yaml', '--generate-keys'], check=True)
    os.chmod(DATA / 'signing.key', 0o600)
    subprocess.run(['chown', '-R', f'{owner.pw_uid}:{owner.pw_gid}', str(DATA)], check=True)
    subprocess.run(['docker', 'rm', '-f', NAME], capture_output=True)
    origin = f'http://127.0.0.1:{port}'
    # The image's own health check probes port 8008, which here is another server.
    subprocess.run(['docker', 'run', '-d', '--name', NAME, '--network', 'host', '--restart', 'no', '-v', f'{DATA}:/data',
                    '-e', 'SYNAPSE_CONFIG_PATH=/data/homeserver.yaml', '-e', f'UID={owner.pw_uid}', '-e', f'GID={owner.pw_gid}', '--log-driver', 'journald', '--log-opt', 'tag=' + NAME,
                    '--health-cmd', f'curl -fSs {origin}/health', SYNAPSE], check=True, capture_output=True)
    # Ready means it answers. It is given no deadline: it either answers or its container stops.
    while True:
        try:
            with urllib.request.urlopen(origin + '/_matrix/client/versions', timeout=1) as response:
                assert response.status == 200
            break
        except OSError:
            state = subprocess.run(['docker', 'inspect', '-f', '{{.State.Running}}', NAME], capture_output=True, text=True)
            if state.stdout.strip() != 'true':
                raise SystemExit('Synapse stopped while starting; see journalctl -t ' + NAME)
            time.sleep(.2)
    allow(origin, token.read_text().strip())
    print(json.dumps({'origin': origin, 'server_name': server_name, 'database': 'matrix', 'container': NAME}))


def call(origin, method, path, body=None, bearer=None):
    request = urllib.request.Request(origin + path, data=None if body is None else json.dumps(body).encode(), method=method,
        headers={'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + bearer} if bearer else {})})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


@contextlib.contextmanager
def administrator(origin):
    """A session as the installation's administrator, created on first use and ended on exit."""
    password, login = secret('administrator-password'), {'type': 'm.login.password',
        'identifier': {'type': 'm.id.user', 'user': 'zaum-administrator'}}
    status, session = call(origin, 'POST', '/_matrix/client/v3/login', {**login, 'password': password})
    if status == 403:
        # Registered with the server's shared secret over its API, so the password is never a command argument.
        _, nonce = call(origin, 'GET', '/_synapse/admin/v1/register')
        mac = hmac.new(secret('registration-shared-secret').encode(), digestmod=hashlib.sha1)
        mac.update(b'\x00'.join(part.encode() for part in (nonce['nonce'], 'zaum-administrator', password, 'admin')))
        status, session = call(origin, 'POST', '/_synapse/admin/v1/register', {'nonce': nonce['nonce'],
            'username': 'zaum-administrator', 'password': password, 'admin': True, 'mac': mac.hexdigest()})
    if status != 200:
        raise SystemExit(f'Administrator sign-in failed: {status} {session.get("errcode")}')
    try:
        yield session['access_token']
    finally:
        call(origin, 'POST', '/_matrix/client/v3/logout', {}, session['access_token'])


def allow(origin, value):
    """Make the installation's existing child registration token valid here."""
    with administrator(origin) as bearer:
        status, _ = call(origin, 'GET', '/_synapse/admin/v1/registration_tokens/' + quote(value, safe=''), bearer=bearer)
        if status == 404:
            status, _ = call(origin, 'POST', '/_synapse/admin/v1/registration_tokens/new', {'token': value}, bearer)
        if status != 200:
            raise SystemExit(f'Registration token was not accepted: {status}')


if __name__ == '__main__':
    from disposable import OPEN_LIMITS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server-name', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--registration', type=Path, required=True, help='existing application service registration')
    parser.add_argument('--registration-token', type=Path, required=True, help='file holding the child registration token')
    args = parser.parse_args()
    install(args.server_name, args.port, args.registration, args.registration_token, OPEN_LIMITS)
