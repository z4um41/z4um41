"""Prove real SPIRE issuance to the test outside; never print or persist its SVID.

This first platform slice does not claim Zaum API acceptance. Run in the
dedicated system user; API acceptance is added with JWT-SVID verification.
"""
import base64
import json
from pathlib import Path
import pwd
import subprocess
import sys
import time


def check(token, settings, subject, now):
    claims = json.loads(base64.urlsafe_b64decode(token.split('.')[1] + '==='))
    if claims['iss'] != settings['issuer'] or claims['sub'] != subject:
        raise ValueError('SPIRE issued a different identity')
    if claims['aud'] != [settings['audience']]:
        raise ValueError('SPIRE issued a different audience')
    remaining = claims['exp'] - now
    if not 0 < remaining <= settings['jwt_ttl_s']:
        raise ValueError('SPIRE token lifetime differs from the registration')
    return {'issuer': claims['iss'], 'subject': claims['sub'], 'audience': claims['aud'],
            'expires_at': claims['exp']}


def fetch(root, settings):
    subject = settings['workloads']['e2e_inside']['subject']
    result = subprocess.run([str(root / 'bin/spire-agent'), 'api', 'fetch', 'jwt',
        '-socketPath', str(root / 'workload/agent.sock'), '-audience', settings['audience'],
        '-spiffeID', subject, '-timeout', str(settings['timeout_s']) + 's', '-output', 'json'],
        text=True, capture_output=True, timeout=settings['timeout_s'] + 5)
    if result.returncode:
        raise RuntimeError('SPIRE issuance failed: ' + result.stderr.strip())
    data = json.loads(result.stdout)[0]
    if len(data['svids']) != 1:
        raise ValueError('Expected exactly the test outside SVID')
    evidence = check(data['svids'][0]['svid'], settings, subject, time.time())
    return data['svids'][0]['svid'], evidence


def prove(root, settings):
    _, evidence = fetch(root, settings)
    print(json.dumps({'outside_identity_issuance': evidence}), flush=True)
    return evidence


def acceptance(repo, root):
    settings_path = repo / 'deploy/spire/settings.json'
    settings = json.loads(settings_path.read_text())
    workload = settings['workloads']['e2e_inside']
    user = pwd.getpwnam(workload['user'])
    result = subprocess.run(['/usr/bin/python3', str(repo / 'tools/e2e/outside_identity.py'),
        str(root), str(settings_path)], user=user.pw_uid, group=user.pw_gid, extra_groups=[],
        capture_output=True, text=True, timeout=40)
    if result.returncode:
        raise RuntimeError('Test outside issuance failed: ' + result.stderr.strip())
    return json.loads(result.stdout)['outside_identity_issuance']


if __name__ == '__main__':
    prove(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text()))
