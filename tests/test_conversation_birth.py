"""Conversation birth against real PostgreSQL and a stateful Matrix transport."""
import asyncio
import copy
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import unquote

import asyncpg
import httpx
import pytest

from api.auth import Principal
from api.birth import Birth, Conversation, create, provenance, resolve_identity, inspect
from api.dialogue import Dialogue, Pair, Settings
from api.problems import Failure
from tests.being_registry_fixture import StaticRegistry

ROOT = Path(__file__).resolve().parents[1]
PARENT = Pair(inside='@prime:test', outside='@zaum-outside-prime:test', room='!parent:test', indexer='@memory:test')
BODY = {'operation': 'birth-one', 'being': 'child', 'parent': 'prime',
        'conversation': {'room_id': PARENT.room, 'event_id': '$source'},
        'outside_identity': {'issuer': 'spiffe://zaum.local', 'subject': 'spiffe://zaum.local/outside/child'}}


class Matrix:
    def __init__(self):
        self.accounts, self.rooms, self.aliases = set(), {}, {}
        self.source = dict(event_id='$source', room_id=PARENT.room, sender=PARENT.outside,
            type='m.room.message', origin_server_ts=1000, content={'body': 'Please create a child', 'msgtype': 'm.text'})
        self.lose_ack = False
        self.creations = 0

    def handle(self, request):
        user = request.url.params['user_id']
        path = unquote(request.url.path).split('/v3')[1]
        body = json.loads(request.content) if request.content else None
        if path == '/joined_rooms':
            rooms = [PARENT.room] if user == PARENT.outside else [r for r,m in self.rooms.items() if m.get(user) == 'join']
            return httpx.Response(200, json={'joined_rooms': rooms})
        if path == '/rooms/!parent:test/joined_members':
            return httpx.Response(200, json={'joined': dict.fromkeys([PARENT.inside,PARENT.outside,PARENT.indexer], {})})
        if path == '/rooms/!parent:test/event/$source':
            return httpx.Response(200, json=self.source)
        if path == '/register':
            if user in self.accounts:
                return httpx.Response(400, json={'errcode': 'M_USER_IN_USE'})
            self.accounts.add(user)
            return httpx.Response(200, json={'user_id': user})
        if path == '/account/whoami':
            return httpx.Response(200, json={'user_id': user})
        if path.startswith('/directory/room/'):
            room = self.aliases.get(path.split('/room/')[1])
            return httpx.Response(200 if room else 404, json={'room_id': room})
        if path == '/createRoom':
            self.creations += 1
            room = f'!created{self.creations}:test'
            self.aliases['#' + body['room_alias_name'] + ':test'] = room
            self.rooms[room] = {user:'join', **{m:'invite' for m in body['invite']}}
            if self.lose_ack:
                self.lose_ack = False
                raise httpx.ReadError('lost create response')
            return httpx.Response(200, json={'room_id': room})
        if path.endswith('/joined_members'):
            room = self.rooms[path.split('/')[2]]
            return httpx.Response(200, json={'joined': {m: {} for m, state in room.items() if state == 'join'}})
        if path.endswith('/state/m.room.power_levels'):
            return httpx.Response(200, json={'users':{}})
        if path.endswith('/leave'):
            self.rooms[path.split('/')[2]][user] = 'leave'
            return httpx.Response(200, json={})
        if path.startswith('/join/'):
            self.rooms[path[6:]][user] = 'join'
            return httpx.Response(200, json={'room_id': path[6:]})
        if path.endswith('/members'):
            room = path.split('/')[2]
            return httpx.Response(200, json={'chunk': [{'type':'m.room.member', 'state_key':m,
                'content':{'membership':state}} for m,state in self.rooms[room].items()]})
        raise AssertionError(path)


def dialogue(matrix):
    registry = StaticRegistry({PARENT.inside:'prime'}, {'prime':PARENT})
    return Dialogue(httpx.AsyncClient(transport=httpx.MockTransport(matrix.handle)), 'https://matrix.test',
        'fixture', Settings(timeout_s=1,page_size=10,poll_interval_s=.01,max_wait_s=1,pairs={'prime':PARENT}), registry)


def test_provenance_is_homeserver_evidence_not_submitted_sender_or_text():
    async def run():
        matrix = Matrix()
        d = dialogue(matrix)
        try:
            origin = await provenance(d, 'prime', Conversation.model_validate(BODY['conversation']))
            assert origin['sender'] == PARENT.outside
            assert origin['origin_server_ts'] == 1000
            assert 'body' not in origin and len(origin['content_sha256']) == 64
            matrix.source['content'] = {}
            with pytest.raises(Failure) as error:
                await provenance(d, 'prime', Conversation.model_validate(BODY['conversation']))
            assert error.value.status == 422
            with pytest.raises(Failure) as error:
                await provenance(d, 'prime', Conversation(room_id='!other:test',event_id='$source'))
            assert error.value.status == 403
        finally:
            await d.http.aclose()
    asyncio.run(run())


def test_creator_hands_a_birth_room_over_only_once_a_member_has_joined_and_never_waits():
    from api.birth import MatrixBirth
    async def run():
        matrix = Matrix()
        d = dialogue(matrix)
        try:
            birth, sender = MatrixBirth(d), '@zaum-pair:test'
            room = await birth.room(sender, 'zaum-parent-child', 'test', ['@child:test', PARENT.inside, PARENT.indexer])
            with pytest.raises(Failure) as error:
                await birth.handoff(sender, room, ['@child:test', PARENT.inside])
            assert error.value.status == 409 and matrix.rooms[room][sender] == 'join'
            matrix.rooms[room]['@child:test'] = 'join'
            await birth.handoff(sender, room, ['@child:test', PARENT.inside])
            assert matrix.rooms[room] == {sender: 'leave', '@child:test': 'join', PARENT.inside: 'invite', PARENT.indexer: 'invite'}
            await birth.handoff(sender, room, ['@child:test', PARENT.inside])
        finally:
            await d.http.aclose()
    asyncio.run(run())


@pytest.mark.skipif(not all(shutil.which(x) for x in ('initdb','pg_ctl','psql')), reason='Postgres tools required')
def test_birth_lost_room_ack_replays_once_and_preserves_provenance(monkeypatch):
    from rehearsal.cluster import Cluster
    c = Cluster()
    try:
        c.models()
        for name in ('001_service_role','005_outside_identity','006_being_registry','007_conversation_birth','009_shared_inside_store','010_child_processes'):
            c.psql((ROOT/'api/db'/f'{name}.sql').read_text(), database='zaum_models')
        c.psql("INSERT INTO api.beings (being,inside,outside,room,indexer,registered_by) VALUES "
               "('prime','@prime:test','@zaum-outside-prime:test','!parent:test','@memory:test','fixture')", database='zaum_models')
        async def initialize(request, conn, body, result, actor):
            await conn.execute("INSERT INTO api.child_processes(being,run_mode,settings,origin) VALUES ($1,'always','{}',$2::jsonb)", body.being,json.dumps(result))
        monkeypatch.setattr('api.inside_birth.initialize', initialize)
        async def dispatch(action, being, operation):
            return {'inside':'@zaum-child-child:test', **({'container_id':'independent'} if action=='start' else {})}
        async def run():
            matrix = Matrix()
            matrix.lose_ack = True
            d = dialogue(matrix)
            try:
                async with asyncpg.create_pool(c.dsn('zaum_api','zaum_models'), min_size=1,max_size=2) as pool:
                    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(pool=pool,dialogue=d,provisioner=SimpleNamespace(call=dispatch),
                        auth=SimpleNamespace(outside=SimpleNamespace(settings=SimpleNamespace(
                            issuer='spiffe://zaum.local',trust_domain='zaum.local'))))))
                    person = Principal('owner','test-owner')
                    body = Birth.model_validate(BODY)
                    with pytest.raises(Failure) as error:
                        await create(request,person,body)
                    assert error.value.status == 503
                    result = await create(request,person,body)
                    assert result['state'] == 'registered'
                    assert result['outside_identity'] == BODY['outside_identity']
                    assert result['actor'] == 'owner:test-owner'
                    assert result['provenance']['event_id'] == '$source'
                    assert await create(request,person,body) == result
                    # A #245 receipt has no outside_identity field, but its immutable
                    # request already holds the canonical identity. Omitted input
                    # must replay it without rewriting the request or provisioning.
                    async with pool.acquire() as conn:
                        await conn.execute("UPDATE api.births SET result=result-'outside_identity' WHERE being='child'")
                    implicit = Birth.model_validate({k:v for k,v in BODY.items() if k != 'outside_identity'})
                    assert await create(request,person,implicit) == result
                    record = await inspect(request,person,'child')
                    assert record['result'] == result and record['request'] == {**BODY, 'run_mode':'always'}
                    assert await pool.fetchval("SELECT inside_id FROM api.births WHERE being='child'")=='@zaum-child-child:test'
                    # An actual pre-change receipt remains a replay, with no process dispatch.
                    c.psql("UPDATE api.births SET request=request-'run_mode',inside_id=NULL WHERE being='child'",database='zaum_models')
                    assert await create(request,person,implicit)==result
                    assert matrix.creations == 2
                    assert len(matrix.accounts) == 1
                    async with pool.acquire() as conn:
                        assert await conn.fetchval("SELECT count(*) FROM api.beings WHERE being='child'") == 1
                        assert await conn.fetchval("SELECT count(*) FROM api.outside_identities WHERE being='child'") == 1
                        assert await conn.fetchval("SELECT completed_at IS NOT NULL FROM api.births WHERE being='child'")
                        with pytest.raises(asyncpg.InsufficientPrivilegeError):
                            await conn.execute("UPDATE api.births SET actor='forged'")
                    changed = copy.deepcopy(BODY)
                    changed['operation'] = 'another'
                    with pytest.raises(Failure) as error:
                        await create(request,person,Birth.model_validate(changed))
                    assert error.value.status == 409
            finally:
                await d.http.aclose()
        asyncio.run(run())
    finally:
        c.stop()


def test_http_birth_requires_grant_and_rejects_forged_provenance(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from tests.test_zaum_api import application, client, AUTH, problem
    import lifecycle.tool_grants
    app = application()
    pool = MagicMock()
    pool.acquire.return_value.__aenter__.return_value.transaction = MagicMock()
    app.state.reads = SimpleNamespace(store_resources=AsyncMock(return_value=(pool,None)))
    monkeypatch.setattr(lifecycle.tool_grants, 'active', AsyncMock(return_value=[]))
    with client(app, owner=True) as http:
        problem(http.post('/v1/beings', headers=AUTH, json=BODY), 403)
        forged = copy.deepcopy(BODY)
        forged['conversation']['sender'] = '@owner:test'
        problem(http.post('/v1/beings', json=forged), 422)
        other = {**BODY, 'parent': 'other'}
        problem(http.post('/v1/beings', headers=AUTH, json=other), 403)
    assert app.state.reads.store_resources.await_count == 1


def test_test_grant_binds_the_current_birth_definition():
    from inside.birth import DEFINITION
    from inside.extensions import definition_sha256
    assert definition_sha256(DEFINITION) in (ROOT / 'deploy/being-management/grant_e2e_birth.sql').read_text()


def test_outside_identity_comes_from_platform_settings_except_owner_override():
    settings = SimpleNamespace(issuer='configured-issuer', trust_domain='installation.test')
    implicit = Birth.model_validate({k:v for k,v in BODY.items() if k != 'outside_identity'})
    inside = Principal('inside','@prime:test',being='prime')
    resolved = resolve_identity(implicit, inside, settings)
    assert resolved.outside_identity.model_dump() == {
        'issuer':'configured-issuer', 'subject':'spiffe://installation.test/outside/child'}
    assert resolve_identity(resolved, inside, settings) == resolved
    explicit = Birth.model_validate(BODY)
    assert resolve_identity(explicit, Principal('owner','owner'), settings) == explicit
    with pytest.raises(Failure) as failure:
        resolve_identity(explicit, inside, settings)
    assert failure.value.status == 403


def test_e2e_legacy_request_loses_only_platform_fields_for_tool_replay():
    from tools.e2e.birth import tool_request
    from inside.birth import DEFINITION
    request = tool_request(BODY)
    assert set(request) == set(DEFINITION['function']['parameters']['required'])
    assert request == {k:v for k,v in BODY.items() if k != 'outside_identity'}


def test_birth_authority_uses_verified_identity_and_grant_without_token_or_inside_config(monkeypatch):
    from unittest.mock import MagicMock
    from api.birth import authorize
    from inside.birth import DEFINITION
    from inside.extensions import definition_sha256
    import lifecycle.tool_grants
    pool = MagicMock()
    pool.acquire.return_value.__aenter__.return_value.transaction = MagicMock()
    reads = SimpleNamespace(store_resources=AsyncMock(return_value=(pool, None)))
    # No request headers, Matrix credential, or context configuration interface.
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(reads=reads)))
    granted = AsyncMock(return_value=[{'tool': 'birth_being',
                                     'definition_sha256': definition_sha256(DEFINITION)}])
    monkeypatch.setattr(lifecycle.tool_grants, 'active', granted)
    body = Birth.model_validate(BODY)
    asyncio.run(authorize(request, Principal('inside', PARENT.inside, 'prime'), body))
    reads.store_resources.assert_awaited_once_with('prime')
    assert granted.await_args.kwargs['being'] == 'prime'
    # The proposed internal outside receives no authority before approval.
    with pytest.raises(Failure) as denied:
        asyncio.run(authorize(request, Principal('outside', 'spiffe://zaum.local/outside/prime',
                                                'prime', 'spiffe://zaum.local'), body))
    assert denied.value.status == 403
    assert reads.store_resources.await_count == 1
