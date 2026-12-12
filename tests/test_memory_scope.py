"""Offline HTTP authorization and SQL-binding checks; no embedder or database calls."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from apis.memory.app import access, search
from client.client import MemoryClient, memory_operation_id


class Pool:
    def __init__(self):
        self.connection = SimpleNamespace(fetch=AsyncMock(return_value=[]), fetchval=AsyncMock(return_value=0),
                                          execute=AsyncMock())
    def acquire(self):
        return self
    async def __aenter__(self):
        return self.connection
    async def __aexit__(self, *args):
        pass


def fixture(tmp_path, side="inside"):
    directory = tmp_path / "skywatch"
    directory.mkdir(exist_ok=True)
    (directory / "memory-access.json").write_text(json.dumps({
        "inside": {"matrix_id": "@skywatch:example", "rooms": ["!own:example", "!shared:example"]},
        "outside": {"matrix_id": "@skywatch-outside:example", "rooms": ["!own:example"]}}))
    memory = SimpleNamespace(cfg={'search_count_most': 20, 'search_count': 8, 'query_instruction': 'Search: ',
                                 'embedding_model': 'fixture-vector'},
        beings=tmp_path,
        callers=SimpleNamespace(verify=lambda *args: ('skywatch', side)),
        rooms_of=AsyncMock(return_value={'!own:example': 'Own', '!shared:example': 'Shared'}),
        embed=AsyncMock(return_value=[[0.1, 0.2]]), pool=Pool())
    async def run_embedding(*, texts, complete, **kwargs):
        vectors = await memory.embed(texts)
        async with memory.pool.acquire() as conn:
            return await complete(conn, vectors), False
    memory.run_embedding = AsyncMock(side_effect=run_embedding)
    app = Starlette(routes=[Route('/search', search, methods=['POST']), Route('/access', access, methods=['POST'])])
    app.state.memory = memory
    return TestClient(app, client=('127.0.0.1', 50000)), memory


def post_search(client, payload, operation='memory:v1:test'):
    return client.post('/search', json={'operation': operation, **payload})


def test_scope_is_applied_before_embedding_and_cannot_grant_access(tmp_path):
    client, memory = fixture(tmp_path)
    for room in ('!private:example', '!previous:example'):
        response = post_search(client, {'query': 'aircraft', 'scope': {'room_id': room}})
        assert response.status_code == 403
    memory.embed.assert_not_awaited()
    memory.pool.connection.fetch.assert_not_awaited()


def test_thread_sender_and_unthreaded_scopes_are_bound_not_interpolated(tmp_path):
    client, memory = fixture(tmp_path)
    for index, thread in enumerate(('$thread', None)):
        scope = {'room_id': '!own:example', 'thread': thread, 'sender': '@human:example'}
        response = post_search(client, {'query': 'aircraft', 'scope': scope}, operation=f'thread:{index}')
        assert response.status_code == 200
        assert response.json()['scope'] == scope
        assert response.json()['rooms'] == {'!own:example': 'Own'}
        sql, vector, rooms, count, filter_thread, bound_thread, sender = memory.pool.connection.fetch.await_args.args
        assert rooms == ['!own:example'] and filter_thread is True
        assert bound_thread == thread and sender == '@human:example'
        assert 'thread IS NOT DISTINCT FROM $5::text' in sql
        assert 'sender = $6' in sql
        assert '@human:example' not in sql


def test_membership_is_rechecked_after_revocation(tmp_path):
    client, memory = fixture(tmp_path)
    payload = {'query': 'aircraft', 'scope': {'room_id': '!own:example'}}
    assert post_search(client, payload).status_code == 200
    memory.rooms_of.return_value = {}
    assert post_search(client, payload, operation='search:revoked-retry').status_code == 403
    assert memory.embed.await_count == 1


def test_invalid_scopes_fail_before_embedding(tmp_path):
    client, memory = fixture(tmp_path)
    for scope in ([], {'thread': '$t'}, {'room_id': None}, {'unknown': 'x'}, {'sender': 'not-an-id'}):
        assert post_search(client, {'query': 'aircraft', 'scope': scope}).status_code == 400
    assert post_search(client, {'query': 'aircraft', 'count': True}).status_code == 400
    memory.embed.assert_not_awaited()


def test_client_preserves_null_thread_and_does_not_replace_invalid_count():
    client = object.__new__(MemoryClient)
    sent = []
    client._call = lambda *args: sent.append(args)
    client.search('aircraft', 0, {'room_id': '!own:example', 'thread': None}, operation='memory:v1:test')
    assert sent == [('POST', '/search', {'query': 'aircraft', 'count': 0,
                                         'scope': {'room_id': '!own:example', 'thread': None},
                                         'operation': 'memory:v1:test'})]


def test_memory_operation_identity_is_stable_and_separates_invocations():
    first = memory_operation_id('inside-tool', 41, 'call-abc')
    assert first == memory_operation_id('inside-tool', 41, 'call-abc')
    assert first != memory_operation_id('inside-tool', 42, 'call-abc')
    assert first.startswith('memory:v1:') and len(first) == len('memory:v1:') + 64


def test_outside_does_not_inherit_inside_rooms_or_identity(tmp_path):
    client, memory = fixture(tmp_path, 'outside')
    assert post_search(client, {'query': 'secret', 'scope': {'room_id': '!shared:example'}}).status_code == 403
    memory.embed.assert_not_awaited()
    response = post_search(client, {'query': 'aircraft'}, operation='memory:v1:outside')
    assert response.status_code == 200
    assert response.json()['as'] == '@skywatch-outside:example'
    assert response.json()['rooms'] == {'!own:example': 'Own'}
    memory.rooms_of.assert_awaited_with('@skywatch-outside:example')
    assert memory.pool.connection.fetch.await_args.args[2] == ['!own:example']


def test_grant_revocation_is_read_on_each_request(tmp_path):
    client, memory = fixture(tmp_path)
    payload = {'query': 'aircraft', 'scope': {'room_id': '!own:example'}}
    assert post_search(client, payload).status_code == 200
    path = tmp_path / 'skywatch' / 'memory-access.json'
    document = json.loads(path.read_text())
    document['inside']['rooms'] = []
    path.write_text(json.dumps(document))
    assert post_search(client, payload, operation='search:after-revocation').status_code == 403
    assert memory.embed.await_count == 1
    path.unlink()
    assert post_search(client, {'query': 'aircraft'}, operation='search:missing-grant').status_code == 403
    assert memory.embed.await_count == 1


def test_missing_side_or_invalid_grant_refuses_before_any_data_access(tmp_path):
    client, memory = fixture(tmp_path, 'outside')
    path = tmp_path / 'skywatch' / 'memory-access.json'
    for document, status in [
        ({'inside': {'matrix_id': '@inside:example', 'rooms': ['!own:example']}}, 403),
        ({'outside': {'matrix_id': '@outside:example', 'rooms': '*'}}, 503),
        ({'outside': {'matrix_id': '@outside:example', 'rooms': ['!own:example'], 'extra': True}}, 503),
        ([], 503),
    ]:
        path.write_text(json.dumps(document))
        response = post_search(client, {'query': 'private'})
        assert response.status_code == status
    path.write_text('{')
    assert post_search(client, {'query': 'private'}).status_code == 503
    memory.rooms_of.assert_not_awaited()
    memory.embed.assert_not_awaited()
    memory.pool.connection.fetch.assert_not_awaited()


def test_current_membership_is_required_even_with_explicit_grant(tmp_path):
    client, memory = fixture(tmp_path, 'outside')
    memory.rooms_of.return_value = {'!shared:example': 'Shared'}
    response = post_search(client, {'query': 'aircraft'})
    assert response.status_code == 200
    assert response.json()['rooms'] == {}
    memory.embed.assert_not_awaited()


def test_unreadable_grant_is_reported_as_configuration_failure(tmp_path, monkeypatch):
    client, memory = fixture(tmp_path)
    from pathlib import Path
    def unreadable(*args, **kwargs):
        raise PermissionError('operator file is unreadable')
    monkeypatch.setattr(Path, 'read_text', unreadable)
    assert post_search(client, {'query': 'private'}).status_code == 503
    memory.rooms_of.assert_not_awaited()
    memory.embed.assert_not_awaited()


def test_source_access_uses_the_same_side_grant_without_embedding(tmp_path):
    client, memory = fixture(tmp_path, 'outside')
    assert client.post('/access', json={'room_id': '!shared:example'}).status_code == 403
    response = client.post('/access', json={'room_id': '!own:example'})
    assert response.json() == {'as': '@skywatch-outside:example', 'room_id': '!own:example'}
    memory.rooms_of.return_value = {}
    assert client.post('/access', json={'room_id': '!own:example'}).status_code == 403
    assert client.post('/access', json={'room_id': '!own:example', 'side': 'inside'}).status_code == 400
    memory.embed.assert_not_awaited()
    memory.pool.connection.fetch.assert_not_awaited()


def test_notebook_alias_grant_is_inside_only_and_not_a_shared_scope(tmp_path):
    client, memory = fixture(tmp_path)
    path = tmp_path/'skywatch/memory-access.json'
    grants = json.loads(path.read_text())
    grants['inside']['rooms'].append('#notebook:example')
    path.write_text(json.dumps(grants))
    memory.get = AsyncMock(return_value={'room_id':'!notebook:example'})
    memory.rooms_of.return_value['!notebook:example']='Private notebook'
    response = post_search(client, {'query':'my private observation','scope':{'room_id':'!notebook:example'}})
    assert response.status_code==200
    assert memory.pool.connection.fetch.await_args.args[2]==['!notebook:example']
    # Even if accidentally joined, the outside and another being have no grant.
    memory.callers.verify=lambda *args:('skywatch','outside')
    assert post_search(client,{'query':'private','scope':{'room_id':'!notebook:example'}}).status_code==403
    response=post_search(client,{'query':'private'})
    assert '!notebook:example' not in response.json()['rooms']
    other=tmp_path/'other';other.mkdir()
    (other/'memory-access.json').write_text(json.dumps({'inside':{'matrix_id':'@other:example','rooms':['!shared:example']}}))
    memory.callers.verify=lambda *args:('other','inside')
    assert post_search(client,{'query':'private','scope':{'room_id':'!notebook:example'}}).status_code==403
    assert '!notebook:example' not in post_search(client,{'query':'private'}).json()['rooms']
