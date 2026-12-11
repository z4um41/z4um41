"""Real birth/store routes and clients, PostgreSQL, and the installed provisioner settings.

Only external Matrix/Docker and authentication are fixtures. No route result or
client validator is mocked. The provisioner runs with the unit's actual umask.
"""
import asyncio
import configparser
import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
from urllib.parse import unquote

import asyncpg
import httpx
import pytest

from api.app import create_app
from api.auth import Principal
from api.beings import Registry
from client.zaum_being import ZaumBeingClient
from client.zaum_memory import ZaumMemoryClient
from inside.remote_state import RemoteState
from provisioner.main import Host
from rehearsal.cluster import Cluster
from tests.test_conversation_birth import BODY, Matrix, dialogue
from tests.test_zaum_api import no_startup

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not all(shutil.which(t) for t in ('initdb', 'pg_ctl', 'psql')), reason='PostgreSQL required')
def test_birth_to_child_clients_under_installed_provisioner_settings(tmp_path, monkeypatch):
    cfg = json.loads((ROOT/'deploy/child-process/config.example.json').read_text())
    origin = 'http://zaum-api:8000'
    unit = configparser.ConfigParser()
    unit.read(ROOT/'deploy/child-process/zaum-provisioner.service')
    mask = int(unit['Service']['UMask'], 8)
    assert mask == 0o077
    credential = tmp_path/'registration-token'
    credential.write_text('fixture-registration')
    cfg.update(state_directory=str(tmp_path/'state'), registration_token_file=str(credential),
               server_name='test', homeserver='https://matrix.test')
    Path(cfg['state_directory']).mkdir()
    host = Host(cfg)
    monkeypatch.setattr(host, 'account', lambda being: (1234, 1234))
    if os.geteuid() != 0:
        # macOS cannot chown to root; chmod/umask and the real file I/O still run.
        monkeypatch.setattr(os, 'chown', lambda *args: None)
        monkeypatch.setattr(os, 'fchown', lambda *args: None)
    image = 'zaum-api:' + 'a'*40
    commands = []
    def docker(*args):
        commands.append(args)
        if args[:2] == ('docker', 'inspect'):
            return json.dumps([{'Id':'fixture-container', 'Config':{'Image':image, 'User':'1234:1234'},
                                'State':{'Running':True}}])
        assert args[:2] == ('docker', 'compose')
        return ''
    monkeypatch.setattr(host, 'run', docker)
    registration_calls = []
    def registration(request):
        body = json.loads(request.content)
        registration_calls.append(body)
        if 'auth' not in body:
            return httpx.Response(401, json={'session':'uia', 'flows':[{'stages':['m.login.registration_token']}]})
        assert body['auth']['token'] == 'fixture-registration'
        return httpx.Response(200, json={'user_id':'@zaum-child-child:test', 'access_token':'fixture-child-token'})
    real_client = httpx.Client
    def client_factory(**kwargs):
        if kwargs.get('base_url') == cfg['homeserver']+'/_matrix/client/v3':
            kwargs['transport'] = httpx.MockTransport(registration)
        return real_client(**kwargs)
    monkeypatch.setattr(httpx, 'Client', client_factory)
    cluster = Cluster()
    try:
        cluster.models()
        cluster.being('prime')
        import runtime_config
        grant = (ROOT/'deploy/child-process/grant_e2e_basic.sql').read_text().replace('e2e_inside', 'prime').replace('ЗАУМ', runtime_config.installation()['name'])
        cluster.psql(grant, database='prime')
        for name in ('001_service_role', '005_outside_identity', '006_being_registry',
                     '007_conversation_birth', '009_shared_inside_store', '010_child_processes'):
            cluster.psql((ROOT/'api/db'/f'{name}.sql').read_text(), database='zaum_models')
        cluster.psql("INSERT INTO api.beings(being,inside,outside,room,indexer,registered_by) VALUES "
            "('prime','@prime:test','@zaum-outside-prime:test','!parent:test','@memory:test','test');"
            "INSERT INTO models.allowances(being,side,scope,budget_usd,set_by,reason,owned_calls_per_hour,owned_seconds_per_hour) "
            "VALUES ('prime','inside','standing',0,'test','test',100,36000);"
            "INSERT INTO models.pointers(being,side,kind,route,fallbacks,set_by,reason) "
            "SELECT 'prime','inside',kind,'mock/openai/gpt-oss-120b',ARRAY[]::text[],'test','test' "
            "FROM (VALUES ('chat'),('summary')) k(kind);", database='zaum_models')

        class Homeserver(Matrix):
            def handle(self, request):
                path = unquote(request.url.path)
                if path.endswith('/sync'):
                    return httpx.Response(200, json={'next_batch':'birth-cursor'})
                return super().handle(request)

        async def run():
            homeserver = Homeserver()
            d = dialogue(homeserver)
            try:
                async with asyncpg.create_pool(cluster.dsn('zaum_api','zaum_models'), min_size=1,max_size=3) as pool, \
                        asyncpg.create_pool(cluster.dsn('prime','prime')) as parent_pool:
                    app = create_app(startup=no_startup)
                    async def authenticate(request):
                        if request.headers['authorization'] == 'Bearer fixture-owner':
                            return Principal('owner', 'fixture-owner')
                        assert request.headers['authorization'] == 'Bearer fixture-child-token'
                        return Principal('inside', '@zaum-child-child:test', 'child')
                    async def parent(name):
                        assert name == 'prime'
                        return parent_pool
                    async def dispatch(action, being, operation):
                        # No await while the process umask is changed.
                        previous = os.umask(mask)
                        try:
                            result = getattr(host, action)(being, operation)
                            if action == "start":
                                # Simulate the child/indexer accepting their Matrix invitations.
                                for members in homeserver.rooms.values():
                                    for user in list(members):
                                        if members[user] == "invite":
                                            members[user] = "join"
                            return result
                        finally:
                            os.umask(previous)
                    app.state.pool, app.state.dialogue = pool, d
                    app.state.beings, app.state.origin = Registry(pool), origin
                    app.state.auth = SimpleNamespace(authenticate=authenticate, homeserver=cfg['homeserver'],
                        outside=SimpleNamespace(settings=SimpleNamespace(issuer='spiffe://zaum.local', trust_domain='zaum.local')))
                    app.state.reads = SimpleNamespace(pool=parent, configuration=lambda p: {
                        'max_output_tokens':{'chat':1024,'summary':2048}, 'notebook':{'join_timeout_s':60},
                        'passive_memory':{'query_chars':2000,'count':4,'scopes':[]}})
                    app.state.provisioner = SimpleNamespace(call=dispatch)
                    loop = asyncio.get_running_loop()
                    seen = set()
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as http:
                        def bridge(request):
                            seen.add((request.method, request.url.path))
                            future = asyncio.run_coroutine_threadsafe(http.request(request.method, str(request.url),
                                headers=request.headers, content=request.content), loop)
                            result = future.result(timeout=20)
                            return httpx.Response(result.status_code, headers=result.headers, content=result.content)
                        def connect(client, url, token):
                            field = '_http' if isinstance(client, ZaumBeingClient) else 'http'
                            getattr(client, field).close()
                            setattr(client, field, real_client(base_url=url, headers={'Authorization':'Bearer '+token},
                                                              transport=httpx.MockTransport(bridge)))
                            return client
                        def exercise():
                            parent_client = connect(ZaumMemoryClient(origin, matrix_token='fixture-owner', timeout_s=20), origin, 'fixture-owner')
                            try:
                                born = parent_client.birth(BODY)  # Actual BirthReceipt validation, not a handcrafted document.
                                assert born['run_mode'] == 'always'
                                assert parent_client.birth(BODY) == born
                            finally:
                                parent_client.close()
                            secret = host.root/'child/secret'
                            assert secret.stat().st_mode & 0o777 == 0o750
                            for name in ('config.json', 'matrix-token'):
                                assert (secret/name).stat().st_mode & 0o777 == 0o640
                            child_config = json.loads((secret/'config.json').read_text())
                            token = (secret/'matrix-token').read_text().strip()
                            url = child_config['zaum_api']
                            child = connect(ZaumBeingClient(url, matrix_token=token, timeout=20), url, token)
                            memory = connect(ZaumMemoryClient(url, matrix_token=token, timeout_s=20), url, token)
                            try:
                                configured = child.configuration()
                                assert configured['config']['matrix_id'] == born['inside']
                                # The creator stays until the joined child claims its parent room, then leaves at once.
                                creator = '@zaum-pair:' + born['inside'].split(':', 1)[1]
                                assert homeserver.rooms[born['parent_room']][creator] == 'join'
                                assert child.claim_birth_room() == {'parent_room': born['parent_room']}
                                assert homeserver.rooms[born['parent_room']][creator] == 'leave'
                                assert child.claim_birth_room() == {'parent_room': born['parent_room']}
                                assert configured['config']['zaum_api'] == origin
                                assert memory.dialogue()['room_id'] == born['room']  # Configuration schema.
                                assert memory.pointers()['being'] == 'child'  # Pointers schema.
                                state = RemoteState(child)
                                state.state['since'] = 'checked'
                                state.flush()
                                assert RemoteState(child).state['since'] == 'checked'
                                assert {g['tool'] for g in child.tool_grants()} == {'send_matrix', 'update_gate'}
                                child.enqueue('matrix:$wake','matrix',{'room_id':born['parent_room'],'event_id':'$wake','body':'wake'})
                                work = child.claim('fixture-child', 0)
                                assert work['events'][0]['body'] == 'wake'
                                child.append_work(work['id'],'fixture-child',[{'role':'assistant','content':'note'}],[])
                                assert child.read_work(work['id'])['messages'][0]['content'] == 'note'
                                child.finish_work(work['id'],'fixture-child','ended')
                                assert child.claim('fixture-child',0) is None
                                child.add_summary('matrix:test',0,['$wake'],'summary')
                                assert child.summaries('matrix:test')[0]['text'] == 'summary'
                                scheduled = child.schedule('wake',born['parent_room'],'2026-01-01T00:00:00Z')
                                assert child.due_schedule()[0]['id'] == scheduled['id']
                                child.cancel_schedule(scheduled['id'])
                                assert child.due_schedule() == []
                            finally:
                                child.close()
                                memory.close()
                        await asyncio.to_thread(exercise)
                    assert ('POST','/v1/beings') in seen and ('GET','/v1/inside-store/configuration') in seen
                    assert len(registration_calls) == 2  # Birth replay did not issue another identity.
                    assert sum(command[:2] == ('docker','compose') for command in commands) == 1
            finally:
                await d.http.aclose()
        asyncio.run(run())
    finally:
        cluster.stop()
