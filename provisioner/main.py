"""Root provisioner: ordinary registration, isolated secret, one Compose service."""
import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import struct
import subprocess
import sys
from datetime import datetime, timezone
from provisioner.state import serialized

import httpx

log = logging.getLogger('zaum.provisioner')


def atomic(path, value, *, gid=0, mode=0o600):
    temporary = path.with_suffix(path.suffix + '.new')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, 'w') as out:
        os.fchown(out.fileno(), 0, gid)
        # The unit runs with UMask=0077; the child reads these through its group.
        os.fchmod(out.fileno(), mode)
        out.write(value)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temporary, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Host:
    def __init__(self, cfg):
        self.cfg = cfg
        self.root = Path(cfg['state_directory'])
        self.locks = {}

    def run(self, *args):
        # Tool errors can contain secrets; return codes only, never echo output.
        result = subprocess.run(args, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f'{args[0]} failed with exit {result.returncode}')
        return result.stdout

    def account(self, being):
        name = 'zi_' + hashlib.sha256(being.encode()).hexdigest()[:24]
        try:
            entry = pwd.getpwnam(name)
        except KeyError:
            self.run('useradd', '--system', '--user-group', '--no-create-home', '--shell', '/usr/sbin/nologin', name)
            entry = pwd.getpwnam(name)
        if entry.pw_uid <= 0 or entry.pw_gid <= 0:
            raise ValueError("Child account must have a dedicated non-root UID and GID")
        return entry.pw_uid, entry.pw_gid

    @serialized
    def register(self, being, operation):
        directory = self.root / being
        directory.mkdir(mode=0o700, exist_ok=True)
        job_path = directory / 'job.json'
        job = json.loads(job_path.read_text()) if job_path.exists() else None
        inside = '@zaum-child-' + being + ':' + self.cfg['server_name']
        if job is not None:
            if job['operation'] != operation or job['inside'] != inside:
                raise ValueError('Conflicting birth operation')
            if job['phase'] == 'registering':
                # The server may have issued a token whose response was lost.
                # Never log in again, reset a password or overwrite that identity.
                raise RuntimeError('Ambiguous account issuance; operator repair required')
            if not (directory / 'secret/matrix-token').is_file():
                raise RuntimeError('Confirmed account secret is missing; operator repair required')
            return {'inside': inside}
        uid, gid = self.account(being)
        secret = directory / 'secret'
        secret.mkdir(mode=0o750)
        os.chown(secret, 0, gid)
        os.chmod(secret, 0o750)
        job = {'being': being, 'operation': operation, 'inside': inside, 'uid': uid, 'gid': gid, 'phase': 'registering',
               'desired_state': 'running', 'intent_history': [{'state': 'running', 'actor': 'birth',
               'reason': 'Approved birth with run_mode=always', 'at': datetime.now(timezone.utc).isoformat()}]}
        atomic(job_path, json.dumps(job))
        password = secrets.token_urlsafe(48)
        credential = Path(self.cfg['registration_token_file']).read_text().strip()
        with httpx.Client(base_url=self.cfg['homeserver']+'/_matrix/client/v3',
                          timeout=self.cfg['request_timeout_s'], trust_env=False) as http:
            body = {'username': inside[1:].split(':', 1)[0], 'password': password,
                    'device_id': 'zaum-inside', 'initial_device_display_name': being+' inside'}
            response = http.post('/register', json=body)
            if response.status_code != 401:
                raise RuntimeError('Registration did not request its token UIA; issuance needs repair')
            challenge = response.json()
            # Synapse follows the token stage with an empty one; Tuwunel asks for the token alone.
            accepted = (['m.login.registration_token'], ['m.login.registration_token', 'm.login.dummy'])
            stages = next((flow['stages'] for flow in challenge['flows'] if flow['stages'] in accepted), None)
            if stages is None:
                raise RuntimeError('Homeserver registration-token flow is unavailable')
            for stage in stages:
                auth = {'type': stage, 'session': challenge['session']}
                if stage == 'm.login.registration_token':
                    auth['token'] = credential
                response = http.post('/register', json={**body, 'auth': auth})
            if response.status_code != 200:
                raise RuntimeError(f'Registration failed HTTP {response.status_code}; inspect without reissuing')
            result = response.json()
        if result.get('user_id') != inside or not isinstance(result.get('access_token'), str) or not result['access_token']:
            raise RuntimeError('Invalid issued identity; repair required')
        atomic(secret / 'matrix-token', result['access_token']+'\n', gid=gid, mode=0o640)
        job['phase'] = 'registered'
        atomic(job_path, json.dumps(job))
        return {'inside': inside}

    @serialized
    def start(self, being, operation):
        directory = self.root / being
        job = json.loads((directory/'job.json').read_text())
        if job['operation'] != operation or job['phase'] not in ('registered', 'started'):
            raise ValueError('Birth has no confirmed registration')
        if job.get('desired_state') != 'running':
            raise RuntimeError('Child has no recorded running intent; root lifecycle decision required')
        if job['phase'] == 'started':
            image = job['image']
        else:
            api = json.loads(self.run('docker', 'inspect', 'zaum-api'))[0]
            image = api['Config']['Image']
            if not api['State']['Running'] or not re.fullmatch(r'zaum-api:[0-9a-f]{40}', image):
                raise ValueError('Expected a running reviewed API release image')
        # No request can choose the image, entrypoint, mount, UID or command.
        compose = self.compose(being, job, image)
        atomic(directory/'secret/config.json', json.dumps({'being': being, 'matrix_id': job['inside'],
            'homeserver': self.cfg['homeserver'], 'zaum_api': self.cfg['zaum_api'],
            'timeout_s': self.cfg['request_timeout_s']}), gid=job['gid'], mode=0o640)
        path = directory/'compose.json'
        atomic(path, json.dumps(compose))
        if job['phase'] != 'started':
            self.run('docker', 'compose', '-f', str(path), 'up', '-d', '--no-build', '--pull', 'never')
        state = json.loads(self.run('docker', 'inspect', 'zaum-inside-'+being))[0]
        if state['Config']['Image'] != image or state['Config']['User'] != f"{job['uid']}:{job['gid']}":
            raise RuntimeError('Existing child process differs from its birth configuration')
        if not state['State']['Running']:
            raise RuntimeError('Child process is stopped; inspect its journal')
        job.update(phase='started', container_id=state['Id'], image=image)
        atomic(directory/'job.json', json.dumps(job))
        return {'inside': job['inside'], 'container_id': state['Id']}

    def compose(self, being, job, image):
        directory = self.root / being
        compose = {'name': 'zaum-child-'+being, 'services': {'inside': {
            'image': image, 'container_name': 'zaum-inside-'+being,
            'entrypoint': ['python', '-m', 'inside.child'],
            'command': ['/run/inside/config.json'], 'user': f"{job['uid']}:{job['gid']}",
            'network_mode': 'host', 'userns_mode': 'host', 'restart': 'no',
            'read_only': True, 'cap_drop': ['ALL'], 'security_opt': ['no-new-privileges:true'],
            'tmpfs': ['/tmp:rw,nosuid,nodev,noexec,mode=1777'],
            'volumes': [str(directory/'secret')+':/run/inside:ro'],
            'logging': {'driver': 'journald', 'options': {'tag': 'zaum-inside-'+being}}}}}
        return compose

    async def handle(self, reader, writer):
        try:
            peer = writer.get_extra_info('socket').getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            _, uid, _ = struct.unpack('3i', peer)
            if uid != self.cfg['api_uid']:
                raise PermissionError('Only the API service UID may dispatch births')
            async with asyncio.timeout(self.cfg['request_timeout_s']):
                body = json.loads(await reader.readline())
            if (set(body) != {'action', 'being', 'operation'} or body['action'] not in ('register', 'start')
                    or not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', body['being'])
                    or not re.fullmatch(r'[A-Za-z0-9._:-]{1,200}', body['operation'])):
                raise ValueError('Invalid birth dispatch')
            lock = self.locks.setdefault(body['being'], asyncio.Lock())
            async with lock:
                value = await asyncio.to_thread(getattr(self, body['action']), body['being'], body['operation'])
            result = {'ok': True, 'result': value}
        except Exception as error:
            # Exceptions from HTTP clients may embed request bodies: only type is logged.
            reason = str(error) if type(error) in (RuntimeError, ValueError, PermissionError) else type(error).__name__
            log.error('birth provisioning failed: %s; inspect durable job phase', reason)
            result = {'ok': False, 'result': None}
        writer.write((json.dumps(result)+'\n').encode())
        await writer.drain()
        writer.close()
        await writer.wait_closed()


async def serve(cfg):
    host = Host(cfg)
    path = Path(cfg['socket'])
    if path.exists():
        path.unlink()
    server = await asyncio.start_unix_server(host.handle, path=path, limit=4096)
    os.chown(path, 0, cfg['api_gid'])
    os.chmod(path, 0o660)
    async with server:
        await server.serve_forever()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    if os.geteuid() != 0:
        raise SystemExit('Provisioner requires root')
    asyncio.run(serve(json.loads(Path(sys.argv[1]).read_text())))
