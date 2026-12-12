"""Remove only the obsolete inside AS namespace; preserve credentials and aliases."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat


def update(path, server):
    info = path.lstat()
    if info.st_uid != 0 or info.st_mode & 0o037 or not stat.S_ISREG(info.st_mode):
        raise ValueError('AS registration must be root-owned and regular, with at most group read access')
    old = path.read_text()
    document = json.loads(old)
    outside = {'regex': '^@zaum-outside-[a-z][a-z0-9_]*:'+re.escape(server)+'$', 'exclusive': True}
    inside = {'regex': '^@zaum-inside-[a-z][a-z0-9_]*:'+re.escape(server)+'$', 'exclusive': True}
    users = document['namespaces']['users']
    if document['id'] != 'zaum-pair' or users not in ([outside,inside], [outside]):
        raise ValueError('Unexpected AS user namespaces; do not replace this registration')
    if users == [outside]:
        print('AS already reserves only outside identities')
        return
    backup = path.with_name(path.name+'.before-child-process-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    document['namespaces']['users'] = [outside]
    temporary = path.with_suffix('.child.tmp')
    for target, text in ((backup,old),(temporary,json.dumps(document,indent=2)+'\n')):
        with target.open('x') as out:
            os.fchown(out.fileno(), info.st_uid, info.st_gid)
            os.fchmod(out.fileno(), stat.S_IMODE(info.st_mode))
            out.write(text)
    temporary.replace(path)
    print('Removed inside namespace; credentials unchanged. Backup:',backup)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registration',type=Path,required=True)
    parser.add_argument('--server',required=True)
    args=parser.parse_args()
    update(args.registration,args.server)
