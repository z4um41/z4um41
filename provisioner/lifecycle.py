"""Root boot/deploy reconciliation and explicit child stop intent; no supervisor."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time
from urllib.request import urlopen

from provisioner.main import Host, atomic
from provisioner.state import locked, name

LOCK = Path('/var/lib/zaum-deployment-state/zaum.lock')
CONFIG = Path('/etc/zaum/provisioner/config.json')


def private(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as source:
        info = os.fstat(source.fileno())
        if info.st_uid != 0 or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
            raise PermissionError('Lifecycle record/configuration must be root-owned and private')
        return json.load(source)


def sql(statement):
    result = subprocess.run(['/usr/sbin/runuser', '-u', 'postgres', '--', '/usr/bin/psql',
        '-XqAt', '-v', 'ON_ERROR_STOP=1', '-h', '/var/run/postgresql', '-p', '5432', '-d', 'zaum_models'],
        input=statement, text=True, capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError('Child registry operation failed; inspect PostgreSQL')
    return result.stdout.strip()


def records():
    return json.loads(sql("SELECT coalesce(json_agg(r ORDER BY being),'[]') FROM "
        "(SELECT p.being,p.run_mode,b.inside,r.operation FROM api.child_processes p "
        "JOIN api.beings b USING(being) LEFT JOIN api.births r USING(being) WHERE p.run_mode='always') r"))


def process_record(being, process):
    name(being)
    payload = json.dumps(process).replace("'", "''")
    sql("UPDATE api.child_processes SET process='"+payload+"'::jsonb, "
        "started_at=coalesce(started_at,clock_timestamp()) WHERE being='"+being+"'")


def inspect(host, container):
    rows = json.loads(host.run('docker', 'inspect', '--type', 'container', container))
    if len(rows) != 1:
        raise ValueError('Expected one container')
    return rows[0]


def api_image(host):
    row = inspect(host, 'zaum-api')
    image = row['Config']['Image']
    if (not row['State']['Running'] or row['State'].get('Paused', False)
            or not re.fullmatch(r'zaum-api:[0-9a-f]{40}', image)):
        raise ValueError('API must run a reviewed release image')
    with urlopen(host.cfg['zaum_api']+'/healthz', timeout=host.cfg['request_timeout_s']) as response:
        if response.status != 200 or json.load(response) != {'status':'alive'}:
            raise RuntimeError('API is not healthy')
    return image, row['Image']


def load(host, record, *, require_intent=True):
    being = name(record['being'])
    if record['run_mode'] != 'always':
        raise ValueError('Lifecycle operation only handles always-running children')
    directory = host.root / being
    job = private(directory/'job.json')
    if (job['being'] != being or job['inside'] != record['inside'] or job['operation'] != record['operation']
            or job['phase'] not in ('registered', 'started')
            or any(type(job[k]) is not int or job[k] <= 0 for k in ('uid','gid'))):
        raise ValueError('Child registry and confirmed provisioner identity differ')
    if require_intent and job.get('desired_state') not in ('running', 'stopped'):
        raise ValueError(being+': explicit root running/stopped intent is required; no inference from Docker state')
    compose = private(directory/'compose.json')
    old_image = compose['services']['inside']['image']
    if not re.fullmatch(r'zaum-api:[0-9a-f]{40}', old_image) or compose != host.compose(being, job, old_image):
        raise ValueError('Recorded child Compose configuration differs from its identity boundary')
    return job


def child_container(host, being, job):
    row = inspect(host, 'zaum-inside-'+being)
    labels = row['Config']['Labels']
    binds = [m for m in row['Mounts'] if m['Type'] == 'bind']
    if (row['Config']['User'] != f"{job['uid']}:{job['gid']}"
            or row['Config']['Entrypoint'] != ['python','-m','inside.child']
            or row['Config']['Cmd'] != ['/run/inside/config.json']
            or labels.get('com.docker.compose.project') != 'zaum-child-'+being
            or labels.get('com.docker.compose.service') != 'inside'
            or row['HostConfig']['RestartPolicy']['Name'] != 'no'
            or len(binds) != 1 or binds[0]['Source'] != str(host.root/being/'secret')
            or binds[0]['Destination'] != '/run/inside' or binds[0]['RW']
            or row['State'].get('Paused', False)):
        raise ValueError('Child container differs from its recorded identity boundary')
    return row


def set_state(host, record, state, reason):
    if state not in ('running','stopped') or not reason.strip():
        raise ValueError('Explicit state and nonempty reason required')
    being = name(record['being'])
    with locked(host.root, being):
        job = load(host, record, require_intent=False)
        container = child_container(host, being, job)
        job['desired_state'] = state
        job.setdefault('intent_history', []).append({'state':state,'actor':'root',
            'reason':reason,'at':datetime.now(timezone.utc).isoformat()})
        # Persist before stopping: interruption cannot turn an intentional stop into a restart.
        atomic(host.root/being/'job.json', json.dumps(job))
        if state == 'stopped' and container['State']['Running']:
            host.run('docker','stop',container['Id'])
            if child_container(host, being, job)['State']['Running']:
                raise RuntimeError('Child remains running after recorded stop')
    print('zaum-children: '+being+' intent='+state, flush=True)


def reconcile(host, rows, boundary):
    image, image_id = api_image(host)
    # Refuse ambiguous old records before starting any child.
    for record in rows:
        with locked(host.root, record['being']):
            job = load(host, record)
            child_container(host, record['being'], job)
    for record in rows:
        being = record['being']
        with locked(host.root, being):
            job = load(host, record)  # A root stop may have happened since preflight.
            container = child_container(host, being, job)
            if job['desired_state'] == 'stopped':
                if container['State']['Running']:
                    host.run('docker','stop',container['Id'])
                    if child_container(host, being, job)['State']['Running']:
                        raise RuntimeError('Child remains running against recorded stop intent')
                print('zaum-children: '+being+' kept stopped by recorded intent', flush=True)
                continue
            if api_image(host) != (image, image_id):
                raise RuntimeError('API image changed during child reconciliation')
            path = host.root/being/'compose.json'
            atomic(path, json.dumps(host.compose(being, job, image)))
            # A previously connected process may exit late after API replacement.
            # Every explicit boot/deploy boundary gives it a new process; never a timer/restart policy.
            host.run('docker','compose','-f',str(path),'up','-d','--no-build','--pull','never','--force-recreate','inside')
            time.sleep(1)
            current = child_container(host, being, job)
            if not current['State']['Running'] or current['Image'] != image_id or current['Config']['Image'] != image:
                raise RuntimeError(being+': child failed to start on the running API image; inspect its journal')
            process = {'inside':job['inside'],'container_id':current['Id'],'image':image,'image_id':image_id,
                       'boundary':boundary,'at':datetime.now(timezone.utc).isoformat()}
            job.update(phase='started', image=image, container_id=current['Id'], last_start=process)
            atomic(host.root/being/'job.json', json.dumps(job))
            process_record(being, process)
            print('zaum-children: '+being+' running '+image+' at '+boundary, flush=True)


@contextmanager
def deployment_lock(inherited=None):
    if inherited is None:
        fd = os.open(LOCK, os.O_RDWR | os.O_NOFOLLOW)
    else:
        fd = os.dup(inherited)
    try:
        actual, expected = os.fstat(fd), LOCK.stat()
        if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino) or actual.st_uid != 0:
            raise PermissionError('Not the root deployment lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def main():
    if os.geteuid() != 0:
        raise PermissionError('Child lifecycle requires root')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=CONFIG)
    commands = parser.add_subparsers(dest='command', required=True)
    start = commands.add_parser('reconcile')
    start.add_argument('--boundary', choices=('boot','deploy','operator'), required=True)
    start.add_argument('--deploy-lock-fd', type=int)
    state = commands.add_parser('set-state')
    state.add_argument('being', type=name)
    state.add_argument('state', choices=('running','stopped'))
    state.add_argument('--reason', required=True)
    args = parser.parse_args()
    os.umask(0o077)
    host = Host(private(args.config))
    with deployment_lock(getattr(args, 'deploy_lock_fd', None)):
        rows = records()
        if args.command == 'reconcile':
            reconcile(host, rows, args.boundary)
        else:
            selected = [r for r in rows if r['being'] == args.being]
            if len(selected) != 1:
                raise ValueError('No unique always-running child registration')
            set_state(host, selected[0], args.state, args.reason)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('zaum-children: failed ('+type(error).__name__+'): '+str(error), flush=True)
        raise SystemExit(1)
