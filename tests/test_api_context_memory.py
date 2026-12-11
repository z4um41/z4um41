"""Inside identity, scope, failure and client cutover tests at the real HTTP boundary."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from api.auth import Principal
from api.problems import Failure
from api.context_store import ContextStore
from client.zaum_memory import ZaumMemoryClient
from client.client import ModelCallStopped
from inside.run import memory_client
from tests.test_zaum_api import application, client, AUTH, problem
from tests.test_memory_scope import Pool

BODY = {'query': 'private query', 'count': 2, 'scope': {'room_id': '!own:example'},
        'operation': 'memory:one', 'work_ref': 'work:7'}


def configured(tmp_path):
    folder = tmp_path / 'prime'
    folder.mkdir()
    (folder / 'memory-access.json').write_text(json.dumps({'inside': {
        'matrix_id': '@prime:example.test', 'rooms': ['!own:example']}}))
    memory = SimpleNamespace(cfg={'search_count_most': 20, 'search_count': 8, 'query_instruction': 'Search: '},
        beings=tmp_path, rooms_of=AsyncMock(return_value={'!own:example': 'Own'}), pool=Pool(), close=AsyncMock())
    async def embed(*, complete, **kwargs):
        return await complete(memory.pool.connection, [[.1]]), False
    memory.run_embedding = AsyncMock(side_effect=embed)
    app = application()
    app.state.reads = SimpleNamespace(memory=AsyncMock(return_value=memory),
        configuration=lambda person: {'being': person.being, 'dialogue': {'transport': 'store'}}, pool=AsyncMock(return_value='own-pool'))
    async def resources(person):
        return app.state.reads.configuration(person), await app.state.reads.pool(person.being), None, None
    app.state.reads.context_resources = resources
    return app, memory


def test_search_uses_verified_identity_and_logs_only_ids(tmp_path, capsys):
    app, memory = configured(tmp_path)
    with client(app) as c:
        result = c.post('/v1/memory/search', headers=AUTH, json=BODY)
    assert result.status_code == 200, result.text
    assert result.json()['as'] == '@prime:example.test'
    call = memory.run_embedding.await_args.kwargs
    assert (call['being'], call['side'], call['operation']) == ('prime', 'inside', 'memory:one')
    log = capsys.readouterr().err
    assert 'memory-search-completed' in log and 'work:7' in log
    assert BODY['query'] not in log and 'matrix-secret' not in log


def test_membership_and_grants_checked_before_search_and_access(tmp_path):
    app, memory = configured(tmp_path)
    with client(app) as c:
        assert c.get('/v1/context', headers=AUTH, params={'room_id': '!own:example'}).status_code == 200
        memory.rooms_of.return_value = {}
        problem(c.post('/v1/memory/search', headers=AUTH, json=BODY), 403)
        problem(c.get('/v1/context', headers=AUTH, params={'room_id': '!own:example'}), 403)
    memory.run_embedding.assert_not_awaited()


def test_inside_only_and_no_identity_override(tmp_path):
    app, memory = configured(tmp_path)
    with client(app, owner=True) as c:
        problem(c.post('/v1/memory/search', json=BODY), 403)
        problem(c.get('/v1/context', params={'work_id': 7}), 403)
        problem(c.get('/v1/context', headers=AUTH, params={'work_id': 7, 'being': 'other'}), 422)
        problem(c.post('/v1/memory/search', headers={'Authorization': 'Bearer hs-secret'}, json=BODY), 403)
        problem(c.post('/v1/memory/search', headers=AUTH, json={**BODY, 'being': 'other'}), 422)
    memory.run_embedding.assert_not_awaited()


def test_context_binds_registered_being_and_work(tmp_path):
    app, memory = configured(tmp_path)
    answer = {'as': '@prime:example.test', 'work_id': 7, 'situation': {'incoming': []}}
    with patch('api.context.assemble', new=AsyncMock(return_value=answer)) as assemble, client(app) as c:
        result = c.get('/v1/context', headers=AUTH, params=[('work_id', '7'), ('source_key', 'matrix:$one')])
        assert result.json() == answer
        assert assemble.await_args.args[1] == Principal('inside', '@prime:example.test', 'prime')
        assert assemble.await_args.args[5:7] == (7, ['matrix:$one'])
        problem(c.get('/v1/context', headers=AUTH, params={'work_id': 7, 'room_id': '!own:example'}), 422)
    app.state.reads.pool.assert_awaited_once_with('prime')


def test_backend_failure_is_problem_not_empty_success(tmp_path):
    app, memory = configured(tmp_path)
    memory.run_embedding.side_effect = RuntimeError('private content must not escape')
    with client(app) as c:
        result = c.post('/v1/memory/search', headers=AUTH, json=BODY)
        problem(result, 500)
        assert 'private content' not in result.text
    memory.close.assert_awaited_once()


def test_new_client_uses_only_zaum_routes_and_stops_on_failure():
    seen = []
    def handler(request):
        seen.append((request.method, request.url.path))
        assert request.headers['authorization'] == 'Bearer token'
        return httpx.Response(503, headers={'content-type': 'application/problem+json'}, json={
            'type': 'urn:zaum:problem:memory', 'title': 'Unavailable', 'status': 503,
            'detail': 'Failed', 'instance': request.url.path})
    with_client = ZaumMemoryClient('http://api', matrix_token='token', timeout_s=1, transport=httpx.MockTransport(handler))
    with_client.bind_work(7)
    try:
        with pytest.raises(ModelCallStopped):
            with_client.context(7, ['matrix:$one'])
        with pytest.raises(ModelCallStopped):
            with_client.search('query', 2, {}, operation='op')
        assert seen == [('GET', '/v1/context'), ('POST', '/v1/memory/search')]
    finally:
        with_client.close()


def test_factory_refuses_mixed_legacy_and_new_configuration(tmp_path):
    cfg = {'zaum_api': 'http://api', 'memory_api': 'http://legacy'}
    with pytest.raises(ValueError, match='without a legacy'):
        memory_client(cfg, tmp_path)


def test_grant_cannot_substitute_another_matrix_identity(tmp_path):
    app, memory = configured(tmp_path)
    (tmp_path / 'prime/memory-access.json').write_text(json.dumps({'inside': {
        'matrix_id': '@other:example.test', 'rooms': ['!own:example']}}))
    with client(app) as c:
        problem(c.post('/v1/memory/search', headers=AUTH, json=BODY), 403)
        problem(c.get('/v1/context', headers=AUTH, params={'room_id': '!own:example'}), 403)
    memory.run_embedding.assert_not_awaited()
    memory.rooms_of.assert_not_awaited()


def test_migrated_inside_never_assembles_context_locally():
    import asyncio
    from unittest.mock import Mock
    from inside.runtime import Inside
    inside = object.__new__(Inside)
    events = [{'kind': 'matrix', 'source_key': 'matrix:$one'}]
    inside.cfg = {'zaum_api': 'http://api'}
    inside.state = {}
    inside.memory = SimpleNamespace(context=Mock(return_value={
        'situation': {'incoming': events, 'rooms': {}, 'conversations': []}}))
    inside._context = AsyncMock(side_effect=AssertionError('legacy facts must not run'))
    inside._input = AsyncMock(side_effect=AssertionError('legacy history must not run'))
    inside._available_tools = AsyncMock(return_value=[])
    inside.self_description = SimpleNamespace(read=lambda: '')
    inside.output_limits = {'chat': 1024, 'summary': 2048}
    result = asyncio.run(inside._assemble(events, [], 7))
    assert result['situation']['incoming'] == events
    inside.memory.context.assert_called_once_with(7, ['matrix:$one'], None, None)
    inside.memory.context.side_effect = ModelCallStopped('API unavailable')
    with pytest.raises(ModelCallStopped):
        asyncio.run(inside._assemble(events, [], 7))
    inside._context.assert_not_awaited()
    inside._input.assert_not_awaited()


def test_memory_funding_refusal_keeps_typed_stop(tmp_path):
    from apis.model.allowances import Refused
    app, memory = configured(tmp_path)
    memory.run_embedding.side_effect = Refused('fixture stopped')
    with client(app) as c:
        response = c.post('/v1/memory/search', headers=AUTH, json=BODY)
        problem(response, 402)
        assert response.json()['type'] == 'urn:zaum:problem:funding-refused'


def test_context_summary_funding_refusal_keeps_typed_stop(tmp_path):
    from client.client import AllowanceRefused
    app, memory = configured(tmp_path)
    with patch('api.context.assemble', new=AsyncMock(side_effect=AllowanceRefused('stopped', {}))), client(app) as c:
        response = c.get('/v1/context', headers=AUTH, params={'work_id': 7, 'source_key': 'matrix:$one'})
        problem(response, 402)
        assert response.json()['type'] == 'urn:zaum:problem:funding-refused'


def test_api_passive_recall_propagates_failure_instead_of_returning_error_context():
    from history.recall import retrieve
    from unittest.mock import Mock
    memory = SimpleNamespace(search=Mock(side_effect=Failure(402, 'funding-refused', 'Stopped')))
    config = {'query_chars': 100, 'count': 1, 'scopes': [{'room_id': '!own:example'}]}
    with pytest.raises(Failure):
        retrieve(memory, [], config, operation='fixture', strict=True)
