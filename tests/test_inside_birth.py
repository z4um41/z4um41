"""The granted birth tool crosses the authenticated API boundary in a saved inside turn."""
import asyncio
import copy
import json

import httpx
import pytest

from client.zaum_memory import ZaumMemoryClient
from inside.birth import DEFINITION
from inside.runtime import tools_for
from tests import test_inside_turns as turns
from tests.harness.grants import provision_inside

BODY = {'operation': 'birth-from-conversation', 'being': 'child', 'parent': turns.CFG['being'],
        'conversation': {'room_id': turns.DIALOGUE_ROOM, 'event_id': '$birth'}}
RECEIPT = {'being': 'child', 'parent': BODY['parent'], 'state': 'registered',
           'outside_identity': {'issuer': 'spiffe://zaum.local', 'subject': 'spiffe://zaum.local/outside/child'},
           'inside': '@child:test', 'outside': '@outside-child:test', 'room': '!child:test',
           'parent_room': '!report:test', 'run_mode': None, 'actor': 'inside:' + turns.FakeMatrix.user_id,
           'provenance': {**BODY['conversation'], 'sender': turns.OUTSIDE_ID,
                          'origin_server_ts': 1000, 'content_sha256': 'a' * 64}}


def fixture(tmp_path, answers, status=200):
    cfg = copy.deepcopy(turns.CFG)
    cfg.update(zaum_api='http://api', tool_grants=['birth_being'])
    matrix, being, model, posts = turns.FakeMatrix(), turns.FakeBeing(), turns.FakeModel(answers), []
    async def request(method,path,**kwargs):
        if method == 'POST' and path == '/join/%21report%3Atest':
            matrix.birth_joined = True
            return {'room_id':'!report:test'}
        raise AssertionError((method,path))
    matrix._req = request
    def handle(request):
        assert request.headers['authorization'] == 'Bearer fixture'
        if request.url.path == '/v1/context':
            # Work inputs are exactly the claimed queue events, including bookkeeping.
            events = [dict(e) for e in being.queue]
            return httpx.Response(200, json={'as': matrix.user_id, 'work_id': 1, 'situation': {'incoming': events, 'rooms': {}, 'conversations': []}})
        assert (request.method, request.url.path) == ('POST', '/v1/beings')
        posts.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, headers={'content-type': 'application/problem+json'}, json={
                'type': 'urn:zaum:problem:birth-matrix', 'status': status, 'title': 'Birth failed',
                'detail': 'Matrix unavailable', 'instance': '/v1/beings'})
        return httpx.Response(200, json=RECEIPT)
    memory = ZaumMemoryClient('http://api', matrix_token='fixture', timeout_s=1,
                              transport=httpx.MockTransport(handle))
    side = provision_inside(cfg, matrix, being, model, tmp_path / 'state.json', memory=memory)
    return side, being, model, posts


def test_turn_records_receipt_and_replays_without_posting_again(tmp_path):
    side, being, model, posts = fixture(tmp_path, [turns.call('birth_being', **BODY), turns.DONE, turns.DONE])
    event = {'kind': 'dialogue', 'event_id': '$birth', 'room_id': turns.DIALOGUE_ROOM,
             'sender': turns.OUTSIDE_ID, 'body': 'Connect this source'}
    try:
        assert turns.take(side, being, event) == 'ended', being.recorded
        assert posts == [BODY]
        assert side.matrix.birth_joined is True
        saved = being.work[1]
        tool = next(m for m in saved['messages'] if m['role'] == 'tool')
        assert tool['status'] == 'ok' and json.loads(tool['content']) == RECEIPT
        # Simulate the worker dying after the result was saved but before work completion.
        saved['state'] = 'retrying'
        assert asyncio.run(side.turn(being.claim(side.owner, 0)))[0] == 'ended'
        assert posts == [BODY]
        assert 'birth_being' in model.offered_tools[0]
    finally:
        side.memory.close()


@pytest.mark.parametrize('change', ['revoked', 'digest', 'parent', 'room'])
def test_revocation_and_scope_stop_before_http(tmp_path, change):
    side, being, _, posts = fixture(tmp_path, [])
    args = copy.deepcopy(BODY)
    if change == 'revoked':
        being.grants = []
    elif change == 'digest':
        being.grants[0]['definition_sha256'] = 'b' * 64
    elif change == 'parent':
        args['parent'] = 'prime'
    else:
        args['conversation']['room_id'] = '!someone-else:test'
    try:
        with pytest.raises(PermissionError):
            asyncio.run(side._tool('birth_being', args, []))
        assert not posts
    finally:
        side.memory.close()


def test_failed_birth_is_recorded_without_another_route(tmp_path):
    side, being, _, posts = fixture(tmp_path, [turns.call('birth_being', **BODY), turns.DONE], status=503)
    try:
        turns.take(side, being, {'kind': 'dialogue', 'event_id': '$birth', 'room_id': turns.DIALOGUE_ROOM,
                                'sender': turns.OUTSIDE_ID, 'body': 'Connect this source'})
        assert posts == [BODY]
        tool = next(m for m in being.work[1]['messages'] if m['role'] == 'tool')
        assert tool['status'] == 'error'
        assert 'birth-matrix' in tool['content']
    finally:
        side.memory.close()


def test_definition_is_opt_in_and_requires_api():
    from types import SimpleNamespace
    cfg = copy.deepcopy(turns.CFG)
    about = SimpleNamespace(CODE="fixture")
    assert DEFINITION not in tools_for(cfg, about)
    cfg['tool_grants'].append('birth_being')
    with pytest.raises(ValueError, match='Zaum API'):
        tools_for(cfg, about)


def test_release_grants_current_definition_without_expiry():
    from pathlib import Path
    from inside.extensions import definition_sha256
    sql = (Path(__file__).resolve().parents[1] / 'deploy/being-management/grant_prime_birth.sql').read_text()
    assert definition_sha256(DEFINITION) in sql
    assert 'NULL, true' in sql
    assert 'SET LOCAL ROLE prime_owner' in sql


def test_invalid_birth_receipt_fails_loud():
    from client.client import ModelCallStopped
    client = ZaumMemoryClient('http://api', matrix_token='fixture', timeout_s=1,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={'state': 'running'})))
    try:
        with pytest.raises(ModelCallStopped, match='invalid success'):
            client.birth(BODY)
    finally:
        client.close()
