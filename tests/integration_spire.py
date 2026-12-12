"""Real disposable SPIRE test on Linux+Docker; no Zaum API requests.

Run as root: python3 tests/integration_spire.py
Uses a separate loopback port, state and Compose project; always removes them.
"""
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile
import uuid

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from deploy.spire.bootstrap import wait_ready, wait_registered
from tools.e2e.outside_identity import acceptance


def run(*args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=90, **kwargs)


def main(api_image=None):
    if os.geteuid() != 0:
        raise SystemExit('Run as root on the Docker host')
    project = 'zaum-identity-test-' + uuid.uuid4().hex[:10]
    with tempfile.TemporaryDirectory(prefix='zaum-identity-test-') as temporary:
        tree = Path(temporary)
        tree.chmod(0o755)
        shutil.copytree(REPO / 'deploy/spire', tree / 'deploy/spire')
        (tree / 'tools/e2e').mkdir(parents=True)
        shutil.copyfile(REPO / 'tools/e2e/outside_identity.py', tree / 'tools/e2e/outside_identity.py')
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        for name in ('server', 'agent'):
            path = tree / 'deploy/spire' / (name + '.conf')
            path.write_text(path.read_text().replace('8081', str(port)))
        settings_path = tree / 'deploy/spire/settings.json'
        settings = json.loads(settings_path.read_text())
        users = []
        for key, suffix in [('prime', 'p'), ('e2e_inside', 'e')]:
            user = 'zspire_' + project[-10:] + suffix
            run('useradd', '--system', '--user-group', '--no-create-home', '--shell', '/usr/sbin/nologin', user)
            users.append(user)
            settings['workloads'][key]['user'] = user
        settings_path.write_text(json.dumps(settings))
        state = tree / 'state'
        os.environ['ZAUM_SPIRE_ROOT'] = str(state)
        compose = ['docker', 'compose', '-p', project, '-f', str(tree / 'deploy/spire/compose.yaml')]
        try:
            run(sys.executable, str(tree / 'deploy/spire/bootstrap.py'), '--root', str(state), '--project', project)
            first = acceptance(tree, state)
            print('PASS registered outside: ' + json.dumps(first), flush=True)
            settings = json.loads((tree / 'deploy/spire/settings.json').read_text())
            container_id = run(*compose, 'ps', '-q', 'agent').stdout.strip()
            container = json.loads(run('docker', 'inspect', container_id).stdout)[0]
            assert container['AppArmorProfile'] == 'docker-default', container['AppArmorProfile']
            print('PASS agent confined by docker-default', flush=True)
            if api_image is not None:
                # Fetch as the attested outside; pass the token only through pipes.
                account = pwd.getpwnam(settings['workloads']['e2e_inside']['user'])
                fetched = run(str(state / 'bin/spire-agent'), 'api', 'fetch', 'jwt',
                    '-socketPath', str(state / 'workload/agent.sock'), '-audience', settings['audience'],
                    '-spiffeID', settings['workloads']['e2e_inside']['subject'], '-output', 'json',
                    user=account.pw_uid, group=account.pw_gid, extra_groups=[])
                token = json.loads(fetched.stdout)[0]['svids'][0]['svid']
                payload = {'token': token, 'subject': settings['workloads']['e2e_inside']['subject'], 'settings': {
                    'socket':'unix:///run/zaum-spire/agent.sock', 'issuer':settings['issuer'],
                    'trust_domain':'zaum.local', 'audience':settings['audience'], 'max_remaining_s':settings['jwt_ttl_s'],
                    'timeout_s':float(settings['timeout_s'])}}
                api_user = pwd.getpwnam('zaum_api')
                checked = run('docker', 'run', '--rm', '-i', '--userns=host', '--user',
                    str(api_user.pw_uid) + ':' + str(api_user.pw_gid), '--entrypoint', 'python',
                    '-v', str(state / 'workload') + ':/run/zaum-spire:ro',
                    '-v', str(REPO / 'tests/spire_api_probe.py') + ':/probe.py:ro',
                    '-e', 'PYTHONPATH=/app', api_image, '/probe.py', input=json.dumps(payload))
                print(checked.stdout.strip(), flush=True)

            # Unregistered root and the test outside asking for Prime must fail.
            e2e = pwd.getpwnam(settings['workloads']['e2e_inside']['user'])
            for uid, gid, subject in [(0, 0, settings['workloads']['e2e_inside']['subject']),
                                     (e2e.pw_uid, e2e.pw_gid, settings['workloads']['prime']['subject'])]:
                refused = subprocess.run([str(state / 'bin/spire-agent'),
                    'api', 'fetch', 'jwt', '-socketPath', str(state / 'workload/agent.sock'), '-audience', settings['audience'],
                    '-spiffeID', subject, '-timeout', '10s', '-output', 'json'], user=uid, group=gid, extra_groups=[],
                    capture_output=True, text=True, timeout=30)
                if refused.returncode == 0 or 'PermissionDenied' not in refused.stderr:
                    raise AssertionError('Expected attestation denial, not success or infrastructure failure: ' + refused.stderr)
            print('PASS wrong user and cross-outside issuance denied (SPIRE only)', flush=True)
            run(*compose, 'restart', 'agent')
            wait_ready(compose, 'agent', '/run/zaum-spire/agent.sock')
            wait_registered(compose, len(settings['workloads']) + 1)
            acceptance(tree, state)
            print('PASS agent restart with persisted credentials', flush=True)
            before = (state / 'server/keys.json').read_bytes()
            second = subprocess.run([sys.executable, str(tree / 'deploy/spire/bootstrap.py'),
                '--root', str(state), '--project', project], capture_output=True, text=True, timeout=10)
            if second.returncode == 0 or 'FileExistsError' not in second.stderr:
                raise AssertionError('Bootstrap accepted existing state')
            assert (state / 'server/keys.json').read_bytes() == before
            print('PASS bootstrap refuses existing state without changing keys', flush=True)
        except Exception:
            logs = run(*compose, 'logs', '--no-color', '--tail', '30')
            print(logs.stdout + logs.stderr, file=sys.stderr)
            raise
        finally:
            run(*compose, 'down')
            for user in users:
                run('userdel', user)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api-image')
    main(parser.parse_args().api_image)
