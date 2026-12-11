"""Disposable Synapse on Postgres proof. No live homeserver, account or installation config."""
import argparse
from pathlib import Path
import secrets
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'matrix-server'))
from disposable import OPEN_LIMITS, registration_token, server


def run(image, repo):
    token, registration = secrets.token_hex(32), secrets.token_hex(32)
    service = {'id': 'zaum-pair', 'url': None, 'as_token': token, 'hs_token': secrets.token_hex(32),
        'sender_localpart': 'zaum-pair', 'rate_limited': False,
        'namespaces': {'users': [{'regex': '^@zaum-outside-[a-z][a-z0-9_]*:child.test$', 'exclusive': True}],
            'aliases': [{'regex': '^#zaum-(pair|parent)-[a-z][a-z0-9_]*:child.test$', 'exclusive': True}], 'rooms': []}}
    extra = 'enable_registration: true\nregistration_requires_token: true\n' + OPEN_LIMITS
    with server('child.test', service, extra) as (origin, root, container):
        registration_token(origin, container, registration)
        env = root / 'test.env'
        env.write_text('ZAUM_CHILD_TEST_ORIGIN=http://127.0.0.1:8008\nZAUM_CHILD_AS_TOKEN=' + token
            + '\nZAUM_CHILD_REGISTRATION_TOKEN=' + registration + '\n')
        subprocess.run(['docker', 'run', '--rm', '--network', 'container:' + container, '--entrypoint', 'sh', '--env-file', str(env),
            '-v', str(repo / 'tests') + ':/review/tests:ro', '-v', str(repo / 'provisioner') + ':/review/provisioner:ro', image, '-c',
            'pip install --quiet --root-user-action=ignore --target /tmp/test-deps pytest && '
            'PYTHONPATH=/tmp/test-deps:/app:/review python -m pytest -q -p no:cacheprovider /review/tests/test_child_matrix.py'], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', required=True)
    parser.add_argument('--repo', type=Path, required=True)
    args = parser.parse_args()
    run(args.image, args.repo.resolve())
