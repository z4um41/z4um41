"""Run a disposable Synapse on Postgres and the candidate API image. No production users or alerts."""
import argparse
from pathlib import Path
import secrets
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'matrix-server'))
from disposable import server


def run(image, repo):
    token = secrets.token_hex(32)
    registration = dict(id='zaum-pair', url=None, as_token=token, hs_token=secrets.token_hex(32),
        sender_localpart='zaum-pair', rate_limited=False,
        namespaces={'users': [{'regex': '^@.*:pair.test$', 'exclusive': True}], 'aliases': [{'regex': '^#zaum-(pair|parent)-[a-z][a-z0-9_]*:pair.test$', 'exclusive': True}], 'rooms': []})
    with server('pair.test', registration) as (origin, root, _):
        (root / 'test.env').write_text('ZAUM_PAIR_TEST_ORIGIN=' + origin + '\nZAUM_PAIR_TEST_TOKEN=' + token + '\n')
        subprocess.run(['docker', 'run', '--rm', '--network', 'host', '--entrypoint', '/bin/sh',
            '--env-file', str(root / 'test.env'), '-v', str(repo / 'tests') + ':/review/tests:ro', '-v', str(repo / 'deploy/matrix-pair') + ':/review/deploy/matrix-pair:ro', image, '-c',
            'python -m pip install --quiet --root-user-action=ignore --target /tmp/test-deps pytest && '
            'PYTHONPATH=/tmp/test-deps:/app:/review python -m pytest -q -p no:cacheprovider '
            '/review/tests/test_api_dialogue.py /review/tests/test_api_pair_matrix.py /review/tests/test_birth_matrix.py'], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--image', required=True)
    parser.add_argument('--repo', type=Path, required=True)
    args = parser.parse_args()
    run(args.image, args.repo.resolve())
