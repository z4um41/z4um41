"""Prepare the dedicated, non-login outside accounts before SPIRE registration."""
import json
import os
from pathlib import Path
import pwd
import subprocess


def prepare(user):
    try:
        account = pwd.getpwnam(user)
    except KeyError:
        subprocess.run(['useradd', '--system', '--user-group', '--no-create-home',
                        '--shell', '/usr/sbin/nologin', user], check=True)
        account = pwd.getpwnam(user)
    if account.pw_uid == 0 or account.pw_shell not in ('/usr/sbin/nologin', '/sbin/nologin'):
        raise ValueError('Outside account must be a dedicated non-root, non-login user: ' + user)
    return account.pw_uid


if __name__ == '__main__':
    if os.geteuid() != 0:
        raise SystemExit('Run as root')
    settings = json.loads(Path(__file__).with_name('settings.json').read_text())
    print(json.dumps({w['user']: prepare(w['user']) for w in settings['workloads'].values()}))
