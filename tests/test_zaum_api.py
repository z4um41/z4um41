"""Real HTTP boundary with synthetic identity responses; no live calls or alerts."""
from tests.being_registry_fixture import StaticRegistry
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
import pytest
from starlette.responses import JSONResponse

from api.app import create_app
from api.auth import Authentication


@asynccontextmanager
async def no_startup(app):
    yield


def application(matrix=None, tail=None):
    app = create_app(startup=no_startup)
    app.state.origin = 'http://testserver'
    app.state.auth = Authentication(
        matrix_http=httpx.AsyncClient(transport=httpx.MockTransport(matrix or (
            lambda r: httpx.Response(200, json={'user_id': '@prime:example.test'})))),
        tailscale_http=httpx.AsyncClient(transport=httpx.MockTransport(tail or (
            lambda r: httpx.Response(200, json={'Node': {'StableID': 'nOwner'},
                                               'UserProfile': {'LoginName': 'owner@example.test'}})))),
        homeserver='https://matrix.example.test', insides=StaticRegistry({'@prime:example.test': 'prime'}),
        owner_login='owner@example.test', owner_nodes=['nOwner'], hs_token='hs-secret', timeout_s=5)
    app.state.beings = app.state.auth.insides
    return app


def client(app, owner=False):
    return TestClient(app, client=('100.90.80.70', 4567) if owner else ('127.0.0.1', 4567),
                      raise_server_exceptions=False)


AUTH = {'Authorization': 'Bearer matrix-secret'}
BODY = {'kind': 'chat', 'work_ref': 'work:21', 'messages': [{'role': 'user', 'content': 'private'}], 'max_tokens': 2048}


def problem(result, status):
    assert result.status_code == status, result.text
    assert result.headers['content-type'] == 'application/problem+json'
    assert result.json()['status'] == status
    assert result.json()['type'].startswith('urn:zaum:problem:')


def test_no_auth_including_docs_records_once(capsys):
    with client(application()) as c:
        assert c.get('/healthz').json() == {'status': 'alive'}
        for path in ('/v1/funding', '/docs', '/openapi.json', '/missing'):
            problem(c.get(path), 401)
            assert capsys.readouterr().err.count('zaum.refusal ') == 1


def test_matrix_is_verified_each_request_and_not_inferred_from_token(capsys):
    requests = []
    def verify(r):
        requests.append(r)
        assert str(r.url) == 'https://matrix.example.test/_matrix/client/v3/account/whoami'
        assert r.headers['authorization'] == 'Bearer matrix-secret'
        return httpx.Response(200 if len(requests) == 1 else 401, json={'user_id': '@prime:example.test'})
    with client(application(matrix=verify)) as c:
        assert c.get('/openapi.json', headers=AUTH).status_code == 200
        problem(c.get('/openapi.json', headers=AUTH), 401)
    assert len(requests) == 2
    assert 'matrix-secret' not in capsys.readouterr().err


@pytest.mark.parametrize('data', [{'user_id': '@stranger:example.test'},
                                  {'user_id': '@prime:example.test', 'is_guest': True}])
def test_unregistered_or_guest_matrix_user_refused(data):
    with client(application(matrix=lambda r: httpx.Response(200, json=data))) as c:
        problem(c.get('/docs', headers=AUTH), 403)


def test_identity_unavailable_does_not_try_owner():
    def broken(r):
        raise httpx.ConnectError('secret upstream address')
    with client(application(matrix=broken, tail=lambda r: pytest.fail('no fallback')), owner=True) as c:
        result = c.get('/docs', headers=AUTH)
        problem(result, 503)
        assert 'secret' not in result.text


def test_owner_checks_actual_peer_and_tags():
    seen = []
    def tail(r):
        seen.append(r.url.params['addr'])
        return httpx.Response(200, json={'Node': {'StableID': 'nOwner'}, 'UserProfile': {'LoginName': 'owner@example.test'}})
    with client(application(tail=tail), owner=True) as c:
        assert c.get('/docs').status_code == 200
    assert seen == ['100.90.80.70:4567']
    with client(application(tail=lambda r: pytest.fail('do not trust forwarded identity'))) as c:
        problem(c.get('/docs', headers={'X-Forwarded-For': '100.90.80.70', 'Tailscale-User-Login': 'owner@example.test'}), 401)
    with client(application(tail=lambda r: httpx.Response(200, json={
            'Node': {'StableID': 'nOwner', 'Tags': ['tag:server']},
            'UserProfile': {'LoginName': 'owner@example.test'}})), owner=True) as c:
        problem(c.get('/docs'), 403)


def test_homeserver_not_inside_or_owner_and_outside_not_enabled():
    with client(application()) as c:
        assert c.get('/docs', headers={'Authorization': 'Bearer hs-secret'}).status_code == 200
        problem(c.get('/v1/funding', headers={'Authorization': 'Bearer hs-secret'}), 403)
        problem(c.post('/v1/model-calls', headers={'Authorization': 'Bearer hs-secret'}, json=BODY), 403)
        problem(c.get('/docs', headers={'Authorization': 'DPoP outside-token'}), 401)


def test_every_failure_is_problem_without_echoing_input(capsys):
    with client(application()) as c:
        problem(c.get('/missing', headers=AUTH), 404)
        problem(c.put('/v1/model-calls', headers=AUTH), 405)
        invalid = c.post('/v1/model-calls', headers=AUTH, json={**BODY, 'secret': 'do-not-echo'})
        problem(invalid, 422)
        assert 'do-not-echo' not in invalid.text
        with patch('api.app.models.execute_chat', new=AsyncMock(side_effect=RuntimeError('do-not-echo'))):
            broken = c.post('/v1/model-calls', headers=AUTH, json=BODY)
            problem(broken, 500)
            assert 'do-not-echo' not in broken.text
    assert 'do-not-echo' not in capsys.readouterr().err


def test_model_identity_work_and_no_fallback():
    async def execute(request, being, side, payload, *, allow_fallbacks):
        assert (being, side, allow_fallbacks) == ('prime', 'inside', False)
        assert payload == BODY
        return JSONResponse({'call_id': 123, 'route': 'host/provider/model', 'fallback_used': False,
            'attempts': [], 'message': {'role': 'assistant', 'content': 'answer'}, 'finish_reason': 'stop',
            'usage': {}, 'cost_usd': 0.01})
    with client(application()) as c, patch('api.app.models.execute_chat', execute):
        assert c.post('/v1/model-calls', headers=AUTH, json=BODY).json()['call_id'] == 123
        for remove in ('kind', 'work_ref', 'max_tokens'):
            problem(c.post('/v1/model-calls', headers=AUTH, json={k: v for k, v in BODY.items() if k != remove}), 422)
        problem(c.post('/v1/model-calls', headers=AUTH, json={**BODY, 'being': 'someone-else'}), 422)


def test_provider_failure_names_model_without_provider_body():
    execute = AsyncMock(return_value=JSONResponse({'error': 'private provider body', 'call_id': 77,
        'attempts': [{'route': 'host/provider/model'}]}, status_code=502))
    with client(application()) as c, patch('api.app.models.execute_chat', execute):
        result = c.post('/v1/model-calls', headers=AUTH, json=BODY)
        problem(result, 502)
        assert 'host/provider/model' in result.text and '77' in result.text
        assert 'private provider body' not in result.text


def test_openapi_documents_routes_models_and_problem_types():
    with client(application()) as c:
        spec = c.get('/openapi.json', headers=AUTH).json()
    assert spec['openapi'].startswith('3.1')
    assert set(spec['paths']) == {'/', '/healthz', '/privacy', '/terms', '/sms-opt-in', '/docs', '/openapi.json', '/auth/login', '/auth/callback', '/auth/logout', '/v1/auth/me', '/v1/console', '/v1/console/activity', '/v1/console/activity/questions', '/v1/console/traces', '/v1/console/chat', '/v1/model-calls',
        '/v1/model-calls/quote', '/v1/model-calls/pointers', '/v1/funding/spend', '/v1/funding', '/v1/funding/envelopes', '/v1/funding/envelopes/{envelope_id}/notice', '/v1/funding/stop', '/v1/context', '/v1/memory/search', '/v1/tools/{tool}/calls', '/v1/status', '/status', '/v1/identity', '/v1/dialogue', '/v1/dialogue/events', '/v1/beings', '/v1/beings/{being}/birth',
        '/v1/credentials/{name}', '/v1/credentials', '/v1/credentials/{name}/releases', '/v1/outside/action-requests', '/v1/outside/action-requests/{request_id}/decision', '/v1/outside/actions', '/v1/beings/{being}/outside-state',
        '/v1/owner/factory-reset', '/v1/owner/memory/{kind}', '/v1/owner/memory/{kind}/{item_id}', '/v1/owner/export', '/v1/owner/import', '/v1/owner/pairing-qr',
        '/v1/owner/checkpoints', '/v1/owner/checkpoints/{label}/restore',
        '/v1/owner/inference', '/v1/owner/inference/active', '/v1/owner/inference/{provider}/key',
        '/v1/owner/experiments', '/v1/owner/experiments/{experiment_id}',
        '/v1/connectors', '/v1/connectors/{connector_id}/connect', '/v1/connectors/{connector_id}/disconnect', '/me/{connector_id}/callback',
        '/v1/soma/observations', '/v1/soma/state',
        '/v1/witness/records', '/v1/witness/disclose', '/v1/witness/pinch', '/v1/witness/receipts', '/v1/witness/artifacts'} | {
        '/v1/inside-store'+path for path in ('/queue','/work/claim','/work/{wid}',
            '/work/{wid}/append','/work/{wid}/finish','/loop_turns','/tool-grants',
            '/sessions/{sid}','/summaries','/schedule','/schedule/{sid}/sent',
            '/schedule/{sid}/cancel','/configuration','/birth-room','/state')}
    for path, operations in spec['paths'].items():
        for op in operations.values():
            assert 'security' in op
            assert set(op['responses']['422']['content']) == {'application/problem+json'}
    post = spec['paths']['/v1/model-calls']['post']
    assert {v['$ref'].split('/')[-1] for v in post['requestBody']['content']['application/json']['schema']['anyOf']} == {'ModelCall', 'WakeCall'}
    assert {v['$ref'].split('/')[-1] for v in post['responses']['200']['content']['application/json']['schema']['anyOf']} == {'CallResult', 'WakeResult'}


def test_owner_origin_and_host_are_not_caller_controlled():
    with client(application(), owner=True) as c:
        problem(c.get('/docs', headers={'Host': 'attacker.example'}), 400)
        problem(c.post('/v1/funding/stop', headers={'Origin': 'https://attacker.example'},
                       json={'operation': 'x', 'reason': 'x'}), 403)
