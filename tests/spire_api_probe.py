"""Image-side real SPIRE verification and HTTP boundary probe; stdin token stays private.

Registration is a test fixture here. Actual migration/role/revocation is checked
against PostgreSQL in test_api_outside_registry.py; deploy e2e uses the live DB.
"""
from tests.being_registry_fixture import StaticRegistry
import json
import sys
from contextlib import asynccontextmanager

import httpx
from fastapi.testclient import TestClient
from api.app import create_app
from api.auth import Authentication
from api.outside_identity import OutsideAuthentication, Settings


@asynccontextmanager
async def startup(app):
    yield


class Registry:
    def __init__(self, issuer, subject):
        self.identity = (issuer, subject)

    @asynccontextmanager
    async def acquire(self, **kwargs):
        yield self

    async def fetchrow(self, query, issuer, subject, **kwargs):
        assert (issuer, subject) == self.identity
        return {'being': 'e2e_inside', 'revoked_at': None}


def main():
    data = json.load(sys.stdin)
    settings = Settings.model_validate(data['settings'])
    auth = Authentication(matrix_http=httpx.AsyncClient(), tailscale_http=httpx.AsyncClient(),
        homeserver='https://unused.invalid', insides=StaticRegistry({'@fixture:unused.invalid':'fixture'}),
        owner_login='fixture', owner_nodes=['fixture'], hs_token='fixture', timeout_s=2,
        outside=OutsideAuthentication(settings, Registry(settings.issuer, data['subject'])))
    app = create_app(startup=startup)
    app.state.origin, app.state.auth = 'http://testserver', auth
    with TestClient(app, client=('127.0.0.1', 1234)) as client:
        response = client.get('/v1/identity', headers={'Authorization': 'SPIFFE ' + data['token']})
        assert response.status_code == 200, response.text
        assert response.json() == {'kind':'outside','issuer':settings.issuer,'subject':data['subject'],'being':'e2e_inside'}
    print('PASS real SPIRE verification through API image HTTP boundary (fixture registry)')


if __name__ == '__main__':
    main()
