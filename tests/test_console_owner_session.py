"""Exercise console → Face → API verification without a live model or credentials."""
from unittest.mock import AsyncMock
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from api.sso import SESSION_COOKIE
from outsides.face.app import create_face_app
from outsides.face.brain import BrainReply, PersonalFaceBrain
from tests.test_sso import _make_sso_test_app

ORIGIN = 'https://console.example.com'


@pytest.mark.parametrize('mode', ['sso', 'bearer'])
def test_chat_keeps_verified_owner_across_internal_hosts(tmp_path, monkeypatch, mode):
    api = _make_sso_test_app()
    config = tmp_path / 'api.json'
    config.write_text(json.dumps({'origin': ORIGIN}))
    monkeypatch.setenv('ZAUM_API_CONFIG', str(config))
    monkeypatch.setenv('ZAUM_API_URL', 'http://zaum-api:8000')
    monkeypatch.setenv('ZAUM_FACE_INTERNAL_URL', 'http://face-outside:8090')
    brain = PersonalFaceBrain(memory_dir=tmp_path)
    brain.respond = AsyncMock(return_value=BrainReply(text='Verified owner reply', provider='test', model='mock', rung=1))
    face = create_face_app(brain=brain)

    # Exercise the actual Host boundary, cookie validation and Face session signing.
    real_client = httpx.AsyncClient
    async def dispatch(request):
        target = {'face-outside': face, 'zaum-api': api}[request.url.host]
        assert 'unrelated' not in request.headers.get('cookie', '')
        return await httpx.ASGITransport(app=target).handle_async_request(request)

    with TestClient(api, base_url=ORIGIN, client=('127.0.0.1', 50000)) as browser:
        monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real_client(
            transport=httpx.MockTransport(dispatch), **kw))
        browser.cookies.set('unrelated', 'keep-local')
        if mode == 'sso':
            browser.cookies.set(SESSION_COOKIE, api.state.sso.mint_session_cookie('owner@example.com'))
        else:
            browser.headers['Authorization'] = 'Bearer test-owner-token'
        response = browser.post('/v1/console/chat', json={'message': 'What changed?'})
        assert response.status_code == 200, response.text
        assert response.json() == {'reply': 'Verified owner reply'}
        assert response.headers['cache-control'] == 'no-store'
        brain.respond.assert_awaited_once_with('What changed?')
        assert not face.state.visitor_brains


def test_console_never_submits_owner_text_to_visitor_session(monkeypatch):
    api = _make_sso_test_app()
    seen = []
    def visitor(request):
        seen.append(request.url.path)
        return httpx.Response(200, json={'subject': 'visitor:anonymous', 'token': 'unusable'})

    real_client = httpx.AsyncClient
    with TestClient(api, base_url=ORIGIN, client=('127.0.0.1', 50000)) as browser:
        monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real_client(
            transport=httpx.MockTransport(visitor), **kw))
        result = browser.post('/v1/console/chat', headers={'Authorization': 'Bearer test-owner-token'},
                              json={'message': 'private question'})
        assert seen == ['/v1/face/voice-session']
        assert result.status_code == 502 and 'private question' not in result.text
        assert 'owner' in result.json()['detail']


def test_owner_check_does_not_return_identity_or_trust_other_principals():
    api = _make_sso_test_app()
    with TestClient(api, base_url=ORIGIN, client=('127.0.0.1', 50000)) as browser:
        assert browser.get('/v1/auth/me').status_code == 401
        assert browser.get('/v1/auth/me', headers={'Authorization': 'Bearer hs-test-token'}).status_code == 403
        browser.cookies.set(SESSION_COOKIE, api.state.sso.mint_session_cookie('owner@example.com'))
        result = browser.get('/v1/auth/me')
        assert result.json() == {'is_owner': True}
        assert result.headers['cache-control'] == 'no-store'
        assert browser.get('/v1/auth/me', headers={'Host': 'wrong.example'}).status_code == 400
