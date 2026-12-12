"""Positive outside API acceptance, run under the dedicated test outside UID."""
import json
from pathlib import Path
import pwd
import subprocess
import sys
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

from tools.e2e.outside_identity import fetch


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def prove(root, settings, origin):
    token, issuance = fetch(root, settings)
    request = Request(origin + '/v1/identity', headers={'Authorization': 'SPIFFE ' + token})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=settings['timeout_s']) as response:
            identity = json.load(response)
    except HTTPError as error:
        raise RuntimeError('Outside identity acceptance failed: HTTP ' + str(error.code)) from None
    expected = {'kind': 'outside', 'issuer': settings['issuer'],
                'subject': settings['workloads']['e2e_inside']['subject'], 'being': 'e2e_inside'}
    if identity != expected:
        raise ValueError('Zaum API returned a different outside registration')
    print(json.dumps({'outside_api_identity': identity, 'outside_identity_issuance': issuance}), flush=True)


def acceptance(repo, root, origin):
    settings_path = repo / 'deploy/spire/settings.json'
    settings = json.loads(settings_path.read_text())
    user = pwd.getpwnam(settings['workloads']['e2e_inside']['user'])
    result = subprocess.run(['/usr/bin/python3', '-m', 'tools.e2e.outside_api', str(root), str(settings_path), origin],
        cwd=repo, user=user.pw_uid, group=user.pw_gid, extra_groups=[], capture_output=True, text=True, timeout=40)
    if result.returncode:
        raise RuntimeError('Outside API acceptance failed: ' + result.stderr.strip())
    return json.loads(result.stdout)


if __name__ == '__main__':
    prove(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text()), sys.argv[3])
