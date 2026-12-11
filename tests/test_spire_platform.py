"""Offline evidence validation; real process attestation is integration_spire.py."""
import base64
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from deploy.spire.bootstrap import bootstrap, selectors
from tools.e2e.outside_identity import check, acceptance

SETTINGS = json.loads(Path('deploy/spire/settings.json').read_text())
SUBJECT = SETTINGS['workloads']['e2e_inside']['subject']


def token(**changes):
    claims = dict(iss=SETTINGS['issuer'], sub=SUBJECT, aud=[SETTINGS['audience']], exp=1300)
    claims.update(changes)
    return 'header.' + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode() + '.signature'


def test_issuance_evidence_omits_token():
    evidence = check(token(), SETTINGS, SUBJECT, 1000)
    assert evidence == dict(issuer=SETTINGS['issuer'], subject=SUBJECT, audience=['zaum-api'], expires_at=1300)


@pytest.mark.parametrize('change', [dict(iss='spiffe://other'), dict(sub='spiffe://zaum.local/outside/prime'),
    dict(aud=['another-api']), dict(exp=999), dict(exp=1301)])
def test_wrong_issuance_evidence_fails(change):
    with pytest.raises(ValueError):
        check(token(**change), SETTINGS, SUBJECT, 1000)


def test_bootstrap_never_overwrites_existing_state(tmp_path):
    sentinel = tmp_path / 'keys'; sentinel.write_text('existing key')
    with patch('deploy.spire.bootstrap.os.geteuid', return_value=0), \
            patch('deploy.spire.bootstrap.selectors', return_value=['test:selector']), \
            patch('deploy.spire.bootstrap.run', side_effect=AssertionError('must not touch Docker')):
        with pytest.raises(FileExistsError):
            bootstrap(tmp_path, 'test')
    assert sentinel.read_text() == 'existing key'


def test_identity_uses_dedicated_uid():
    from types import SimpleNamespace
    with patch('deploy.spire.bootstrap.pwd.getpwnam', return_value=SimpleNamespace(pw_uid=1234)):
        assert selectors(SETTINGS['workloads']['prime']) == ['unix:uid:1234']


def test_failed_issuance_stops_acceptance_without_substitute(tmp_path):
    import subprocess
    from types import SimpleNamespace
    with patch('tools.e2e.outside_identity.pwd.getpwnam', return_value=SimpleNamespace(pw_uid=1234, pw_gid=1234)), \
            patch('tools.e2e.outside_identity.subprocess.run', side_effect=subprocess.CalledProcessError(1, 'systemd-run')):
        with pytest.raises(subprocess.CalledProcessError):
            acceptance(Path.cwd(), tmp_path)
