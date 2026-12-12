"""A disposable Synapse on Postgres for integration runs. Nothing here touches an installation."""
from contextlib import contextmanager
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import urllib.request
import uuid

SYNAPSE = 'matrixdotorg/synapse:v1.166.0@sha256:b425a347880b59350e76cee66da0a0aa68476b564c356952a9597f2e3fc2cfcc'
POSTGRES = 'pgvector/pgvector:pg16@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f'


def docker(*args, **kwargs):
    return subprocess.run(['docker', *args], check=True, capture_output=True, text=True, **kwargs)


@contextmanager
def server(server_name, registration, extra=''):
    """Yield (origin, directory, container). `registration` is the application service registration, or None."""
    name = 'zaum-matrix-test-' + uuid.uuid4().hex[:12]
    password = secrets.token_hex(24)
    with tempfile.TemporaryDirectory(prefix=name) as directory:
        root = Path(directory)
        data = root / 'data'
        data.mkdir()
        services = ''
        if registration is not None:
            (data / 'service.yaml').write_text(json.dumps(registration))
            services = 'app_service_config_files: ["/data/service.yaml"]\n'
        (data / 'homeserver.yaml').write_text(
            f'server_name: "{server_name}"\npid_file: /data/homeserver.pid\nreport_stats: false\n'
            'trusted_key_servers: []\nmedia_store_path: /data/media\nsigning_key_path: /data/signing.key\n'
            f'registration_shared_secret: "{secrets.token_hex(32)}"\n'
            f'macaroon_secret_key: "{secrets.token_hex(32)}"\nform_secret: "{secrets.token_hex(32)}"\n'
            'listeners:\n  - port: 8008\n    type: http\n    tls: false\n    bind_addresses: ["0.0.0.0"]\n'
            '    resources: [{names: [client]}]\n'
            'database:\n  name: psycopg2\n'
            f'  args: {{user: postgres, password: "{password}", database: matrix, host: {name}-db, cp_min: 1, cp_max: 5}}\n'
            + services + extra)
        try:
            docker('network', 'create', name)
            docker('run', '-d', '--name', name + '-db', '--network', name, '--tmpfs', '/var/lib/postgresql/data',
                   '-e', 'POSTGRES_PASSWORD=' + password, '-e', 'POSTGRES_DB=matrix',
                   '-e', 'POSTGRES_INITDB_ARGS=--encoding=UTF8 --lc-collate=C --lc-ctype=C', POSTGRES)
            docker('run', '--rm', '--user', '0:0', '-v', f'{data}:/data', '--entrypoint', 'sh', SYNAPSE, '-c',
                   'python -m synapse.app.homeserver -c /data/homeserver.yaml --generate-keys && chown -R 991:991 /data')
            for _ in range(150):
                if subprocess.run(['docker', 'exec', name + '-db', 'psql', '-U', 'postgres', '-d', 'matrix', '-c', 'select 1'],
                                  capture_output=True).returncode == 0:
                    break
                time.sleep(.2)
            else:
                raise RuntimeError('Disposable Postgres did not start')
            docker('run', '-d', '--name', name, '--network', name, '-p', '127.0.0.1::8008', '-v', f'{data}:/data',
                   '-e', 'SYNAPSE_CONFIG_PATH=/data/homeserver.yaml', SYNAPSE)
            port = docker('port', name, '8008').stdout.strip().split(':')[-1]
            origin = 'http://127.0.0.1:' + port
            for _ in range(300):
                try:
                    with urllib.request.urlopen(origin + '/_matrix/client/versions', timeout=1) as response:
                        assert response.status == 200
                    break
                except OSError:
                    time.sleep(.2)
            else:
                raise RuntimeError('Disposable homeserver did not start:\n' + docker('logs', '--tail', '40', name).stderr)
            yield origin, root, name
        finally:
            for container in (name, name + '-db'):
                subprocess.run(['docker', 'rm', '-f', container], capture_output=True)
            subprocess.run(['docker', 'network', 'rm', name], capture_output=True)
            subprocess.run(['docker', 'run', '--rm', '--user', '0:0', '-v', f'{root}:/work', '--entrypoint', 'sh', SYNAPSE,
                            '-c', 'chown -R %d /work' % __import__('os').getuid()], capture_output=True)


def registration_token(origin, container, value):
    """Make `value` a registration token, as the installation's administrator would."""
    password = secrets.token_hex(24)
    docker('exec', container, 'register_new_matrix_user', '-c', '/data/homeserver.yaml', '-u', 'administrator',
           '-p', password, '-a', 'http://localhost:8008')

    def call(path, body, token=None):
        request = urllib.request.Request(origin + path, data=json.dumps(body).encode(), method='POST',
            headers={'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + token} if token else {})})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())
    login = call('/_matrix/client/v3/login', {'type': 'm.login.password', 'password': password,
        'identifier': {'type': 'm.id.user', 'user': 'administrator'}})
    call('/_synapse/admin/v1/registration_tokens/new', {'token': value}, login['access_token'])


OPEN_LIMITS = ''.join(f'{name}: {{per_second: 1000, burst_count: 1000}}\n' for name in ('rc_message', 'rc_registration')) + (
    'rc_login:\n' + ''.join(f'  {name}: {{per_second: 1000, burst_count: 1000}}\n' for name in ('address', 'account', 'failed_attempts')))
