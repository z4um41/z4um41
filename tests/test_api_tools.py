import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from inside.memory_tool import SEARCH_MEMORY
from inside.extensions import definition_sha256
from client.client import ModelCallStopped, memory_operation_id
from client.zaum_memory import ZaumMemoryClient
from tests.test_api_context_memory import configured, BODY
from tests.test_zaum_api import client, AUTH, problem


class Store:
    def __init__(self):
        self.grants = [{'tool': 'search_memory', 'definition_sha256': definition_sha256(SEARCH_MEMORY)}]
        self.work = 7

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def transaction(self, **kwargs):
        yield

    async def fetch(self, sql, installation, being):
        assert being == 'prime'
        return self.grants

    async def fetchval(self, sql, work):
        assert work == 7 and "side='inside'" in sql
        return self.work


def fixture(tmp_path):
    app, memory = configured(tmp_path)
    store = Store()
    app.state.reads.pool = AsyncMock(return_value=store)
    app.state.reads.configuration = lambda person: {'matrix_id': person.subject}
    return app, memory, store


def test_broker_binds_work_identity_operation_and_keeps_metering(tmp_path, capsys):
    app, memory, store = fixture(tmp_path)
    with client(app) as c:
        response = c.post('/v1/tools/search_memory/calls', headers=AUTH, json=BODY)
    assert response.status_code == 200, response.text
    call = memory.run_embedding.await_args.kwargs
    assert call['work_ref'] == 'work:7'
    assert call['operation'] == BODY['operation']
    assert call['being'] == 'prime' and call['side'] == 'inside'
    log = capsys.readouterr().err
    assert 'tool-call-completed' in log and BODY['query'] not in log


@pytest.mark.parametrize('denial', ['revoked', 'changed', 'work'])
def test_broker_denies_before_embedding(tmp_path, denial):
    app, memory, store = fixture(tmp_path)
    if denial == 'revoked':
        store.grants = []
    elif denial == 'changed':
        store.grants[0]['definition_sha256'] = '0' * 64
    else:
        store.work = None
    with client(app) as c:
        problem(c.post('/v1/tools/search_memory/calls', headers=AUTH, json=BODY), 403)
    memory.run_embedding.assert_not_awaited()


def test_unknown_tools_and_other_principals_refused(tmp_path):
    app, memory, _ = fixture(tmp_path)
    with client(app, owner=True) as c:
        problem(c.post('/v1/tools/reply/calls', headers=AUTH, json=BODY), 404)
        problem(c.post('/v1/tools/search_memory/calls', json=BODY), 403)
        problem(c.post('/v1/tools/search_memory/calls', headers=AUTH, json={**BODY, 'being': 'other'}), 422)
    memory.run_embedding.assert_not_awaited()


def test_broker_client_never_retries_legacy():
    seen = []
    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(503, headers={'content-type': 'application/problem+json'}, json={
            'type': 'urn:zaum:problem:tool', 'title': 'Unavailable', 'status': 503,
            'detail': 'Unavailable', 'instance': request.url.path})
    c = ZaumMemoryClient('http://api', matrix_token='token', timeout_s=1, transport=httpx.MockTransport(handler))
    c.bind_work(7)
    try:
        with pytest.raises(ModelCallStopped):
            c.tool_search('question', 1, {}, operation='one')
    finally:
        c.close()
    assert seen == ['/v1/tools/search_memory/calls']


def test_mock_tool_endpoint_only_and_result_ends_loop():
    from services.mock_chat.app import app
    from starlette.testclient import TestClient
    body = {'model': 'openai/gpt-oss-120b', 'tools': [SEARCH_MEMORY],
            'messages': [{'role': 'user', 'content': json.dumps({'results': [], 'situation': {'incoming': [{'kind': 'dialogue', 'room_id': '!pair:test', 'body': 'indexed pair message'}]}})}]}
    with TestClient(app) as c:
        ordinary = c.post('/v1/chat/completions', json=body).json()
        assert ordinary['choices'][0]['finish_reason'] == 'stop'
        first = c.post('/e2e/chat/completions', json=body).json()
        function = first['choices'][0]['message']['tool_calls'][0]['function']
        assert function['name'] == 'search_memory'
        assert json.loads(function['arguments'])['scope'] == {'room_id': '!pair:test'}
        body['messages'][0]['content'] = json.dumps({'results': [{'tool': 'search_memory', 'output': 'done'}]})
        assert c.post('/e2e/chat/completions', json=body).json()['choices'][0]['finish_reason'] == 'stop'


def test_real_inside_tool_dispatch_uses_broker_not_passive_search():
    import asyncio
    from inside.runtime import Inside
    from unittest.mock import Mock
    side = object.__new__(Inside)
    side.cfg = {'zaum_api': 'http://api'}
    side.dialogue = SimpleNamespace(check_membership=AsyncMock())
    side._available_tools = AsyncMock(return_value=[SEARCH_MEMORY])
    side.rehearsal = None
    side.extension_handlers = {}
    side.memory = SimpleNamespace(tool_search=Mock(return_value={'found': []}),
                                  search=Mock(side_effect=AssertionError('passive path used')))
    result = asyncio.run(side._tool('search_memory', {'query': 'question'}, [], memory_operation='one'))
    assert json.loads(result) == {'found': []}
    side.memory.tool_search.assert_called_once_with('question', None, None, operation='one')


def test_prime_config_has_no_legacy_model_service_or_extra_metered_tools():
    from pathlib import Path
    cfg = json.loads((Path(__file__).resolve().parents[1] / 'beings/prime/inside.json').read_text())
    assert 'zaum_api' in cfg and 'model_api' not in cfg and 'memory_api' not in cfg
    assert 'github' not in cfg


def test_inside_client_reads_its_pair_configuration():
    pair = {'transport': 'matrix', 'room_id': '!pair:example', 'inside_id': '@inside:example',
            'outside_id': '@zaum-outside-fixture:example',
            'allowed_members': ['@inside:example', '@zaum-outside-fixture:example', '@memory:example']}
    def handler(request):
        assert (request.method, request.url.path) == ('GET', '/v1/dialogue')
        return httpx.Response(200, json=pair)
    c = ZaumMemoryClient('http://api', matrix_token='token', timeout_s=1, transport=httpx.MockTransport(handler))
    assert c.dialogue() == pair


def test_exact_modes_cross_real_http_and_client_boundary(tmp_path,monkeypatch):
    from types import SimpleNamespace
    app,memory,store=fixture(tmp_path)
    room=BODY['scope']['room_id']
    class Matrix:
        def __init__(self,homeserver,token,subject):
            self.user_id=subject;self.http=SimpleNamespace(aclose=AsyncMock())
        async def joined_members(self,target):return [self.user_id]
        async def event(self,target,event):
            return {'event_id':event,'room_id':target,'sender':self.user_id,'body':'exact needle','ts':1}
        async def page(self,target,before,count):
            return {'messages':[await self.event(target,'$one')],'earlier':'next'}
    monkeypatch.setattr('inside.matrix.Matrix',Matrix)
    with client(app) as c:
        def transport(request):
            return c.request(request.method,str(request.url).replace('http://testserver',''),
                headers=dict(request.headers),content=request.content)
        caller=ZaumMemoryClient('http://testserver',matrix_token='matrix-secret',timeout_s=1,
            transport=httpx.MockTransport(transport))
        caller.bind_work(7)
        try:
            exact=caller.remember({'mode':'span','count':1,'scope':{'room_id':room},'event_id':'$one'},operation='exact')
            assert exact['found'][0]['event_id']=='$one' and exact['rooms']=={room:None}
            literal=caller.remember({'mode':'literal','count':1,'scope':{'room_id':room},'query':'needle'},operation='literal')
            assert literal['matches'][0]['event_id']=='$one' and literal['earlier']=='next'
            memory.run_embedding.assert_not_awaited()
            memory.rooms_of.return_value={}
            with pytest.raises(ModelCallStopped):
                caller.remember({'mode':'span','count':1,'scope':{'room_id':room},'event_id':'$one'},operation='denied')
        finally:caller.close()
