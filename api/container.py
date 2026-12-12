"""Copy root-only host inputs to private tmpfs, then run as the host DB peer UID."""
import os
from pathlib import Path
import stat
import sys

FILES = ('config.json', 'installation.json', 'fit_profiles.json', 'hs-token', 'as-token', 'huggingface', 'elevenlabs')


def prepare(source, destination, uid, gid):
    if uid <= 0 or gid <= 0:
        raise ValueError('API UID/GID must be explicit non-root host identities')
    info = source.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise ValueError('API source must be a root-only directory')
    # Destination is a fresh container tmpfs, never a host secret directory.
    for name in FILES:
        path = source / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            raise ValueError('API source files must be root-only regular files')
        target = destination / name
        with target.open('xb') as output:
            os.chmod(target, 0o400)
            output.write(path.read_bytes())
        os.chown(target, uid, gid)
    os.chown(destination, uid, gid)


def main():
    uid, gid = int(os.environ['ZAUM_API_UID']), int(os.environ['ZAUM_API_GID'])
    destination = Path('/run/zaum-api')
    prepare(Path('/run/zaum-api-source'), destination, uid, gid)
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    os.environ['ZAUM_API_CONFIG'] = str(destination / 'config.json')
    os.environ['CREDENTIALS_DIRECTORY'] = str(destination)
    host = os.environ.get('ZAUM_API_HOST', '0.0.0.0')
    port = os.environ.get('ZAUM_API_PORT', '8000')
    os.execv(sys.executable, [sys.executable, '-m', 'uvicorn', 'api.app:app',
             '--host', host, '--port', port, '--no-proxy-headers',
             '--no-access-log', '--no-server-header'])


if __name__ == '__main__':
    main()
