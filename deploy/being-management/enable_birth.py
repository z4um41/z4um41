"""Extend the existing AS registration to its new inside and room-alias namespace."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat


def update(path, server):
    info = path.lstat()
    if info.st_uid != 0 or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
        raise ValueError('AS registration must be a root-only regular file')
    original = path.read_text()
    doc = json.loads(original)
    users = [{'regex': '^@zaum-outside-[a-z][a-z0-9_]*:' + re.escape(server) + '$', 'exclusive': True}]
    updated = users + [{'regex': '^@zaum-inside-[a-z][a-z0-9_]*:' + re.escape(server) + '$', 'exclusive': True}]
    aliases = [{'regex': '^#zaum-(pair|parent)-[a-z][a-z0-9_]*:' + re.escape(server) + '$', 'exclusive': True}]
    namespaces = doc['namespaces']
    if namespaces['users'] == updated and namespaces['aliases'] == aliases and namespaces['rooms'] == []:
        print('Birth AS namespaces already installed')
        return
    if doc['id'] != 'zaum-pair' or namespaces != {'users': users, 'aliases': [], 'rooms': []}:
        raise ValueError('Existing AS namespaces differ; do not replace another registration')
    backup = path.with_name(path.name + '.before-birth-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    for target, text in ((backup, original), (path.with_suffix('.birth.tmp'), json.dumps(
            {**doc, 'namespaces': {'users': updated, 'aliases': aliases, 'rooms': []}}, indent=2) + '\n')):
        with target.open('x') as out:
            os.chmod(target, 0o600)
            out.write(text)
    path.with_suffix('.birth.tmp').replace(path)
    print('Birth namespaces installed; tokens unchanged and not printed. Backup:', backup)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registration', type=Path, required=True)
    parser.add_argument('--server', required=True)
    args = parser.parse_args()
    update(args.registration, args.server)
