"""HTTP contract offline; the same cases run against disposable Tuwunel."""
from tests.being_registry_fixture import StaticRegistry
from contextlib import asynccontextmanager
from types import SimpleNamespace
import json
from urllib.parse import unquote

import httpx
import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import Principal
from api.dialogue import Dialogue, Pair, Settings
from api.problems import Failure


@asynccontextmanager
async def startup(app):
    yield


class Auth:
    revoked = False
    async def authenticate(self, request):
        if self.revoked:
            raise Failure(401, 'revoked', 'Revoked fixture identity', cause='revoked_token')
        being = request.headers.get('authorization', 'prime')
        return Principal('inside' if being == 'inside' else 'outside', being, being, 'fixture')


class MatrixFixture:
    def __init__(self):
        self.events, self.transactions, self.requests = [], {}, []
        self.pairs = {b: Pair(inside=f'@{b}:pair.test', outside=f'@zaum-outside-{b}:pair.test', room=f'!{b}:pair.test', indexer='@memory:pair.test') for b in ('prime', 'other')}
        self.extra_member = False

    def handle(self, request):
        self.requests.append(request)
        pair = next(p for p in self.pairs.values() if p.outside == request.url.params['user_id'])
        path = unquote(request.url.path).split('/v3')[1]
        if path == '/joined_rooms':
            value = {'joined_rooms': [pair.room]}
        elif path.endswith('/joined_members'):
            value = {'joined': dict.fromkeys([pair.inside, pair.outside, pair.indexer] + (['@intruder:pair.test'] if self.extra_member else []), {})}
        elif '/send/' in path:
            key = (pair.outside, path.rsplit('/', 1)[1])
            if key not in self.transactions:
                self.transactions[key] = self.add(pair, pair.outside, json.loads(request.content))
            value = {'event_id': self.transactions[key]}
        elif '/event/' in path or '/context/' in path:
            item = next(e for e in self.events if e['event_id'] == path.rsplit('/', 1)[1])
            if item['room_id'] != pair.room:
                return httpx.Response(404, json={'error': 'fixture private upstream error'})
            value = {'event': item, 'end': str(self.events.index(item) + 1)} if '/context/' in path else item
        elif path.endswith('/messages'):
            start = int(request.url.params.get('from', 0))
            events = [e for e in self.events[start:] if e['sender'] in (pair.inside, pair.outside) and e['room_id'] == pair.room]
            value = {'chunk': events[:int(request.url.params['limit'])]}
        else:
            raise AssertionError(path)
        return httpx.Response(200, json=value)

    def add(self, pair, sender, content):
        event_id = '$' + str(len(self.events))
        self.events.append(dict(event_id=event_id, sender=sender, content=content, room_id=pair.room,
                                type='m.room.message', origin_server_ts=1))
        return event_id


@pytest.fixture
def service():
    matrix = MatrixFixture()
    app = create_app(startup=startup)
    app.state.origin = 'http://testserver'
    app.state.auth = Auth()
    app.state.beings = StaticRegistry({p.inside: b for b, p in matrix.pairs.items()}, matrix.pairs)
    app.state.dialogue = Dialogue(httpx.AsyncClient(transport=httpx.MockTransport(matrix.handle)),
        'https://matrix.pair.test', 'secret-as-token', Settings(timeout_s=2, page_size=2,
        poll_interval_s=.01, max_wait_s=1, pairs=matrix.pairs), app.state.beings)
    with TestClient(app, client=("127.0.0.1", 2345), raise_server_exceptions=False) as client:
        yield SimpleNamespace(app=app, client=client, matrix=matrix)


def test_send_once_conflict_and_no_identity_override(service):
    c = service.client
    body = {'transaction_id': 'one', 'body': 'private dialogue'}
    first = c.post('/v1/dialogue', json=body)
    assert first.status_code == 200
    assert c.post('/v1/dialogue', json=body).json() == first.json()
    assert len(service.matrix.events) == 1
    assert c.post('/v1/dialogue', json={**body, 'body': 'changed'}).status_code == 409
    for field in ('room', 'sender', 'being', 'user_id'):
        assert c.post('/v1/dialogue', json={**body, field: 'other'}).status_code == 422
    other = c.post('/v1/dialogue', headers={'Authorization': 'other'}, json=body)
    assert other.status_code == 200 and other.json() != first.json()
    assert len(service.matrix.events) == 2
    assert c.post('/v1/dialogue', headers={'Authorization': 'inside'}, json=body).status_code == 403


def test_resume_pages_and_room_isolation(service):
    m, c = service.matrix, service.client
    pair = m.pairs['prime']
    ids = [m.add(pair, pair.inside, {'body': str(i)}) for i in range(5)]
    m.add(m.pairs['other'], m.pairs['other'].inside, {'body': 'other private'})
    result = c.get('/v1/dialogue/events', params={'wait_s': 0}).json()
    assert [e['event_id'] for e in result['events']] == ids[:2]
    result = c.get('/v1/dialogue/events', params={'wait_s': 0, 'after': result['next_event_id']}).json()
    assert [e['event_id'] for e in result['events']] == ids[2:4]
    result = c.get('/v1/dialogue/events', params={'wait_s': 0, 'after': ids[-1]})
    assert result.json() == {'events': [], 'next_event_id': ids[-1]}
    assert result.headers['cache-control'] == 'no-store'
    assert c.get('/v1/dialogue/events', params={'wait_s': 0, 'after': '$5'}).status_code == 502
    assert c.get('/v1/dialogue/events', params={'wait_s': 0, 'room': pair.room}).status_code == 422


def test_membership_revocation_and_unavailability_are_problems(service):
    c = service.client
    service.matrix.extra_member = True
    result = c.get('/v1/dialogue/events', params={'wait_s': 0})
    assert result.status_code == 409 and result.headers['content-type'] == 'application/problem+json'
    service.matrix.extra_member = False
    service.app.state.auth.revoked = True
    assert c.get('/v1/dialogue/events', params={'wait_s': 0}).status_code == 401


def test_reauthenticate_before_delivering_long_poll(service):
    pair = service.matrix.pairs['prime']
    service.matrix.add(pair, pair.inside, {'body': 'new message'})
    original = service.app.state.dialogue.page
    async def revoked(*args):
        result = await original(*args)
        service.app.state.auth.revoked = True
        return result
    service.app.state.dialogue.page = revoked
    assert service.client.get('/v1/dialogue/events', params={'wait_s': .1}).status_code == 401


def test_long_poll_waits_and_rejects_invalid_wait(service):
    import time
    start = time.monotonic()
    assert service.client.get('/v1/dialogue/events', params={'wait_s': .03}).status_code == 200
    assert time.monotonic() - start >= .03
    for value in ('nan', 'inf', '-1', '2'):
        assert service.client.get('/v1/dialogue/events', params={'wait_s': value}).status_code == 422


def test_matrix_timeout_and_error_never_echo_secrets(service, capsys):
    def unavailable(request):
        raise httpx.ConnectError('private-token-and-body')
    service.app.state.dialogue.http = httpx.AsyncClient(transport=httpx.MockTransport(unavailable))
    response = service.client.post('/v1/dialogue', json={'transaction_id': 'x', 'body': 'private text'})
    assert response.status_code == 503
    assert response.headers['content-type'] == 'application/problem+json'
    assert 'private-token' not in response.text + capsys.readouterr().err


def test_concurrent_retry_publishes_once(service):
    from concurrent.futures import ThreadPoolExecutor
    def send(_):
        return service.client.post('/v1/dialogue', json={'transaction_id': 'concurrent', 'body': 'same'}).json()
    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(send, range(4)))
    assert all(r == receipts[0] for r in receipts)
    assert len(service.matrix.events) == 1


def test_both_members_and_outside_cursor(service):
    pair = service.matrix.pairs['prime']
    own = service.client.post('/v1/dialogue', json={'transaction_id': 'own', 'body': 'own'}).json()['event_id']
    reply = service.matrix.add(pair, pair.inside, {'body': 'reply'})
    page = service.client.get('/v1/dialogue/events', params={'wait_s': 0}).json()
    assert [e['event_id'] for e in page['events']] == [own, reply]
    assert service.client.get('/v1/dialogue/events', params={'wait_s': 0, 'after': own}).json()['next_event_id'] == reply


def test_idle_poll_checks_membership_once_and_does_not_reauthenticate(service):
    from unittest.mock import AsyncMock
    auth = service.app.state.auth
    auth.authenticate = AsyncMock(wraps=auth.authenticate)
    assert service.client.get('/v1/dialogue/events', params={'wait_s': .04}).status_code == 200
    assert auth.authenticate.await_count == 1
    assert sum(r.url.path.endswith('/joined_members') for r in service.matrix.requests) == 1


def test_configuration_exposes_only_pair_and_indexer(service):
    pair = service.matrix.pairs['prime']
    result = service.client.get('/v1/dialogue')
    assert result.status_code == 200
    assert set(result.json()['allowed_members']) == {pair.inside, pair.outside, pair.indexer}
    service.matrix.add(pair, pair.indexer, {'body': 'indexer is not a dialogue speaker'})
    assert service.client.get('/v1/dialogue/events', params={'wait_s': 0}).json()['events'] == []
