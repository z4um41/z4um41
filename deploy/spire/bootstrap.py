"""One-time SPIRE installation. Run the reviewed file as root; never replace state."""
import argparse
import json
import os
from pathlib import Path
import pwd
import subprocess
import time

HERE = Path(__file__).resolve().parent


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=60, **kwargs).stdout


def selectors(workload):
    return ['unix:uid:' + str(pwd.getpwnam(workload['user']).pw_uid)]


def wait_ready(compose, service, socket):
    deadline = time.monotonic() + 30
    while True:
        result = subprocess.run([*compose, 'exec', '-T', service, '/opt/spire/bin/spire-' + service,
                                 'healthcheck', '-socketPath', socket],
                                capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(service + ' did not become healthy; inspect its Compose logs')
        time.sleep(0.25)


def wait_registered(compose, expected):
    """Health alone does not mean the first registration sync has completed."""
    deadline = time.monotonic() + 30
    while True:
        result = subprocess.run([*compose, 'exec', '-T', 'agent', '/opt/spire/bin/spire-agent',
            'debug', 'getinfo', '-socketPath', '/state/agent/admin.sock', '-output', 'json'],
            capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            info = json.loads(result.stdout)
            if int(info['last_sync_success']) > 0 and info['cached_x509_svids_count'] >= expected:
                return
        if time.monotonic() >= deadline:
            raise RuntimeError('SPIRE registrations did not reach the agent within 30 seconds')
        time.sleep(0.25)


def bootstrap(root, project):
    if os.geteuid() != 0 or not root.is_absolute():
        raise ValueError('Run as root with an absolute, new state directory')
    settings = json.loads((HERE / 'settings.json').read_text())
    entries = [(workload, selectors(workload)) for workload in settings['workloads'].values()]
    # No credentials are generated until every account and the destination are checked.
    root.mkdir(mode=0o755)
    os.chmod(root, 0o755)
    for name in ('server', 'agent', 'bootstrap', 'bin', 'workload'):
        mode = 0o755 if name in ('bin', 'workload') else 0o700
        (root / name).mkdir(mode=mode)
        os.chmod(root / name, mode)
    env = dict(os.environ, ZAUM_SPIRE_ROOT=str(root))
    compose = ['docker', 'compose', '-p', project, '-f', str(HERE / 'compose.yaml')]
    def dc(*args):
        return run(*compose, *args, env=env)
    # Supply the same explicit environment to health probes.
    os.environ['ZAUM_SPIRE_ROOT'] = str(root)
    dc('up', '-d', 'server')
    wait_ready(compose, 'server', '/state/server/api.sock')
    def server(*args):
        return dc('exec', '-T', 'server', '/opt/spire/bin/spire-server', *args,
                  '-socketPath', '/state/server/api.sock')
    bundle = server('bundle', 'show')
    (root / 'bootstrap/bundle.pem').write_text(bundle)
    token = json.loads(server('token', 'generate', '-spiffeID', settings['parent_id'], '-ttl', '600', '-output', 'json'))
    path = root / 'bootstrap/join-token'
    path.touch(mode=0o600)
    path.write_text(token['value'])
    for workload, selected in entries:
        args = ['entry', 'create', '-parentID', settings['parent_id'], '-spiffeID', workload['subject'],
                '-jwtSVIDTTL', str(settings['jwt_ttl_s'])]
        for selector in selected:
            args += ['-selector', selector]
        server(*args)
    dc('up', '-d', 'agent')
    # Agent healthcheck uses its Workload API socket, before any workload fetch.
    wait_ready(compose, 'agent', '/run/zaum-spire/agent.sock')
    wait_registered(compose, len(entries) + 1)  # workloads plus the node alias
    # Host workloads call the same pinned binary from their own process/unit.
    dc('cp', 'agent:/opt/spire/bin/spire-agent', str(root / 'bin/spire-agent'))
    os.chmod(root / 'bin/spire-agent', 0o755)
    # Keep the consumed, single-use bootstrap token root-only: SPIRE parses it
    # on each start, but the persisted agent SVID authenticates subsequent starts.
    print(json.dumps({'state': str(root), 'project': project, 'registered': [w['subject'] for w, _ in entries]}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--project', required=True)
    args = parser.parse_args()
    bootstrap(args.root, args.project)
