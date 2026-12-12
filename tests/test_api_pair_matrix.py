"""Disposable homeserver proof, invoked by deploy/matrix-pair/integration.py."""
from tests.being_registry_fixture import StaticRegistry
import os
import json
import importlib.util
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.dialogue import Dialogue, Pair, Settings
from tests.test_api_dialogue import Auth, startup


@pytest.mark.skipif('ZAUM_PAIR_TEST_ORIGIN' not in os.environ, reason='requires disposable Tuwunel')
def test_real_matrix_once_resume_isolation_and_restart(tmp_path):
    origin, token = os.environ['ZAUM_PAIR_TEST_ORIGIN'], os.environ['ZAUM_PAIR_TEST_TOKEN']
    with httpx.Client(base_url=origin + '/_matrix/client/v3', headers={'Authorization': 'Bearer ' + token}, timeout=10) as matrix:
        def request(method, path, user=None, **kwargs):
            response = matrix.request(method, path, params={**kwargs.pop('params', {}), **({'user_id': user} if user else {})}, **kwargs)
            assert response.status_code == 200, (method, path, response.status_code)
            return response.json()
        module = importlib.util.spec_from_file_location('pair_setup', Path(__file__).resolve().parents[1] / 'deploy/matrix-pair/setup.py')
        setup = importlib.util.module_from_spec(module)
        module.loader.exec_module(setup)
        config_path = tmp_path / 'config.json'
        setup.write(tmp_path / 'as-token', token)
        setup.write(config_path, json.dumps({'homeserver': origin,
            'insides': {'@prime:pair.test': 'prime', '@other:pair.test': 'other'}}))
        indexer = '@memory:pair.test'
        request('POST', '/register', json={'type': 'm.login.application_service',
            'username': 'memory', 'inhibit_login': True})
        pairs = {}
        for being in ('prime', 'other'):
            inside, outside = f'@{being}:pair.test', f'@zaum-outside-{being}:pair.test'
            account = request('POST', '/register', json={'type': 'm.login.application_service',
                'username': inside.split(':')[0][1:], 'inhibit_login': False})
            account_path = tmp_path / (being + '.json')
            setup.write(account_path, json.dumps(account))
            setup.pair(tmp_path, being, account_path, 'pair.test', indexer)
            setup.pair(tmp_path, being, account_path, 'pair.test', indexer)
            pairs[being] = Pair.model_validate(json.loads(config_path.read_text())['dialogue']['pairs'][being])
        for p in pairs.values():
            request('POST', '/join/' + quote(p.room, safe=''), indexer, json={})
        settings = Settings(timeout_s=5, page_size=2, poll_interval_s=.01, max_wait_s=1, pairs=pairs)
        def application():
            app = create_app(startup=startup)
            app.state.origin = 'http://testserver'
            app.state.auth = Auth()
            app.state.beings = StaticRegistry({p.inside: b for b, p in pairs.items()}, pairs)
            app.state.dialogue = Dialogue(httpx.AsyncClient(), origin, token, settings, app.state.beings)
            return app
        body = {'transaction_id': 'same-id', 'body': 'outside text'}
        with TestClient(application(), client=('127.0.0.1', 42)) as c:
            first = c.post('/v1/dialogue', json=body)
            assert first.status_code == 200, first.text
            first = first.json()
            assert c.post('/v1/dialogue', json=body).json() == first
            other = c.post('/v1/dialogue', json=body, headers={'Authorization': 'other'})
            assert other.status_code == 200, other.text
            assert other.json() != first
            assert c.post('/v1/dialogue', json={**body, 'body': 'changed'}).status_code == 409
            pair = pairs['prime']
            inside_ids = []
            for n in range(5):
                inside_ids.append(request('PUT', '/rooms/' + quote(pair.room, safe='') + '/send/m.room.message/i' + str(n),
                    pair.inside, json={'msgtype': 'm.text', 'body': 'inside ' + str(n)})['event_id'])
            result = c.get('/v1/dialogue/events', params={'wait_s': 0})
            assert result.status_code == 200, result.text
            assert [e['event_id'] for e in result.json()['events']] == [first['event_id'], inside_ids[0]]
        # No API process state is needed to resume or deduplicate.
        with TestClient(application(), client=('127.0.0.1', 42)) as c:
            assert c.post('/v1/dialogue', json=body).json() == first
            result = c.get('/v1/dialogue/events', params={'wait_s': 0, 'after': inside_ids[1]})
            assert result.status_code == 200, result.text
            assert [e['event_id'] for e in result.json()['events']] == inside_ids[2:4]
            result = c.get('/v1/dialogue/events', params={'wait_s': 0, 'after': inside_ids[3]})
            assert [e['event_id'] for e in result.json()['events']] == inside_ids[4:]
            result = c.get('/v1/dialogue/events', params={'wait_s': .01, 'after': inside_ids[-1]})
            assert result.json() == {'events': [], 'next_event_id': inside_ids[-1]}
            result = c.get('/v1/dialogue/events', params={'wait_s': 0})
            assert {e['sender'] for e in result.json()['events']} == {pair.inside, pair.outside}
            result = c.get('/v1/dialogue/events', headers={'Authorization': 'other'}, params={'wait_s': 0, 'after': inside_ids[0]})
            assert result.status_code >= 400 and result.headers['content-type'] == 'application/problem+json'
            history = request('GET', '/rooms/' + quote(pair.room, safe='') + '/messages', pair.outside, params={'dir': 'b', 'limit': 100})
            assert sum(e['sender'] == pair.outside and e['type'] == 'm.room.message' for e in history['chunk']) == 1

        # Import includes both original speakers and resumes a lost receipt without duplicate sends.
        spec = importlib.util.spec_from_file_location('pair_importer', Path(__file__).resolve().parents[1] / 'deploy/matrix-pair/import_history.py')
        importer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(importer)
        rows = [dict(id=101, seq=1, speaker='outside', body='historical outside', created_at='2026-11-01T00:00:00+00:00'),
                dict(id=102, seq=2, speaker='inside', body='historical inside', created_at='2026-11-01T00:00:01+00:00', reply_to=101)]
        saved = {}
        def persist(mapping):
            if len(mapping) == 2:
                raise RuntimeError('simulated crash after Matrix accepted the second event')
            saved.update(mapping)
        import asyncio
        async def run():
            async with httpx.AsyncClient(timeout=5) as http:
                inside_token = json.loads((tmp_path / 'prime.json').read_text())['access_token']
                with pytest.raises(RuntimeError, match='simulated crash'):
                    await importer.import_rows(http, origin, pair.model_dump(), token, inside_token, rows, {}, persist)
                restored = dict(saved)
                await importer.import_rows(http, origin, pair.model_dump(), token, inside_token, rows, restored, lambda m: None)
                await importer.import_rows(http, origin, pair.model_dump(), token, inside_token, rows, restored, lambda m: None)
                assert set(restored) == {'$dialogue-101', '$dialogue-102'}
                return restored
        mapping = asyncio.run(run())
        history = request('GET', '/rooms/' + quote(pair.room, safe='') + '/messages', pair.outside, params={'dir': 'b', 'limit': 100})
        imported = [e for e in history['chunk'] if 'zaum.import' in e.get('content', {})]
        assert len(imported) == 2
        reply = next(e for e in imported if e['sender'] == pair.inside)
        assert reply['content']['m.relates_to']['m.in_reply_to']['event_id'] == mapping['$dialogue-101']
