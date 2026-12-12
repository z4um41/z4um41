"""Pair bootstrap must not send duplicate Matrix invitations."""
import importlib.util
import json
from pathlib import Path

import httpx
import pytest


@pytest.mark.parametrize('existing_room', [False, True])
def test_pending_indexer_invitation_is_not_sent_again(tmp_path, monkeypatch, existing_room):
    spec = importlib.util.spec_from_file_location('pair_setup',
        Path(__file__).resolve().parents[1] / 'deploy/matrix-pair/setup.py')
    setup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup)
    inside, outside, indexer, room = '@prime:test', '@zaum-outside-prime:test', '@memory:test', '!pair:test'
    state = {'room': existing_room, 'invited': False, 'invites': 0, 'created': 0}
    def handle(request):
        path = request.url.path.split('/v3')[1]
        if path == '/register':
            result = {}
        elif path == '/account/whoami':
            result = {'user_id': outside}
        elif path == '/joined_rooms':
            result = {'joined_rooms': [room] if state['room'] else []}
        elif path == '/createRoom':
            body = json.loads(request.content)
            assert body['invite'] == [inside, indexer]
            state.update(room=True, invited=True, created=state['created'] + 1)
            result = {'room_id': room}
        elif path.startswith('/join/'):
            result = {}
        elif path.endswith('/joined_members'):
            result = {'joined': {inside: {}, outside: {}}}
        elif path.endswith('/members'):
            result = {'chunk': [{'type': 'm.room.member', 'state_key': indexer,
                                'content': {'membership': 'invite'}}] if state['invited'] else []}
        elif path.endswith('/invite'):
            state['invites'] += 1
            if state['invited']:
                return httpx.Response(403, json={'errcode': 'M_FORBIDDEN'})
            state['invited'] = True
            result = {}
        else:
            raise AssertionError(path)
        return httpx.Response(200, json=result)
    client = httpx.Client
    monkeypatch.setattr(setup.httpx, 'Client', lambda **kwargs: client(
        **kwargs, transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(setup, 'private', lambda path: path.read_text())
    (tmp_path / 'config.json').write_text(json.dumps({'homeserver': 'https://matrix.test', 'insides': {inside: 'prime'}}))
    (tmp_path / 'as-token').write_text('fixture')
    account = tmp_path / 'inside.json'
    account.write_text(json.dumps({'user_id': inside, 'access_token': 'fixture'}))
    setup.pair(tmp_path, 'prime', account, 'test', indexer)
    setup.pair(tmp_path, 'prime', account, 'test', indexer)
    assert state['invited']
    assert state['created'] == (0 if existing_room else 1)
    assert state['invites'] == (1 if existing_room else 0)
