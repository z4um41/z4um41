"""Registration import and live API reads, against disposable PostgreSQL."""
import asyncio
import importlib.util
from pathlib import Path
import shutil

import asyncpg
import httpx
import pytest

from api.auth import Principal
from api.beings import Registry
from tests.test_zaum_api import application, client, AUTH, problem

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('registry_import', ROOT / 'deploy/being-management/import_registry.py')
importer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(importer)


def configuration():
    pairs = {b: dict(inside=f'@{b}:example.test', outside=f'@zaum-outside-{b}:example.test',
                    room=f'!{b}:example.test', indexer='@memory:example.test') for b in ('prime', 'child')}
    return {'insides': {p['inside']: b for b, p in pairs.items()}, 'dialogue': {
        'timeout_s': 2, 'page_size': 10, 'poll_interval_s': 1, 'max_wait_s': 5, 'pairs': pairs}}


def test_import_requires_complete_unambiguous_registration():
    cfg = configuration()
    del cfg['dialogue']['pairs']['child']
    with pytest.raises(ValueError, match='Every configured inside'):
        importer.statement(cfg, 'owner:test')
    cfg = configuration()
    cfg['dialogue']['pairs']['child']['room'] = cfg['dialogue']['pairs']['prime']['room']
    with pytest.raises(ValueError, match='Each pair'):
        importer.statement(cfg, 'owner:test')


class Rows(Registry):
    def __init__(self):
        self.current = [{'being': b, **pair, 'registered_by': 'owner:test',
                         'registered_at': '2026-11-30T00:00:00+00:00'}
                        for b, pair in configuration()['dialogue']['pairs'].items()]

    async def rows(self):
        return self.current


def test_http_owner_lists_all_inside_only_self_and_changes_are_not_cached():
    app = application()
    app.state.beings = app.state.auth.insides = registry = Rows()
    with client(app, owner=True) as c:
        assert len(c.get('/v1/beings').json()) == 2
        result = c.get('/v1/beings', headers=AUTH)
        assert result.status_code == 200, result.text
        assert [r['being'] for r in result.json()] == ['prime']
        registry.current = [r for r in registry.current if r['being'] != 'prime']
        problem(c.get('/v1/beings', headers=AUTH), 403)
        assert len(c.get('/v1/beings').json()) == 1
        problem(c.get('/v1/beings', headers={'Authorization': 'Bearer hs-secret'}), 403)


def test_new_inside_is_accepted_without_restarting_the_api():
    app = application(matrix=lambda request: httpx.Response(200, json={'user_id': '@child:example.test'}))
    app.state.beings = app.state.auth.insides = registry = Rows()
    child = registry.current.pop()
    with client(app) as c:
        problem(c.get('/v1/beings', headers=AUTH), 403)
        registry.current.append(child)
        response = c.get('/v1/beings', headers=AUTH)
        assert response.status_code == 200, response.text
        assert [r['being'] for r in response.json()] == ['child']


@pytest.mark.skipif(not all(shutil.which(x) for x in ('initdb', 'pg_ctl', 'psql')), reason='Postgres tools required')
def test_import_atomic_replay_preserves_actor_and_api_reads_current_rows():
    from rehearsal.cluster import Cluster
    cluster = Cluster()
    try:
        cluster.models()
        for migration in ('001_service_role', '005_outside_identity', '006_being_registry'):
            cluster.psql((ROOT / 'api/db' / (migration + '.sql')).read_text(), database='zaum_models')
        cfg = configuration()
        cluster.psql(importer.statement(cfg, 'owner:first'), database='zaum_models')
        before = cluster.psql('SELECT row_to_json(b) FROM api.beings b ORDER BY being', database='zaum_models')
        cluster.psql(importer.statement(cfg, 'owner:retry'), database='zaum_models')
        assert cluster.psql('SELECT row_to_json(b) FROM api.beings b ORDER BY being', database='zaum_models') == before
        cfg['dialogue']['pairs']['child']['room'] = '!changed:example.test'
        with pytest.raises(RuntimeError, match='differs from the recorded'):
            cluster.psql(importer.statement(cfg, 'owner:conflict'), database='zaum_models')
        assert cluster.psql('SELECT row_to_json(b) FROM api.beings b ORDER BY being', database='zaum_models') == before

        async def check():
            async with asyncpg.create_pool(cluster.dsn('zaum_api', 'zaum_models'), min_size=1, max_size=1) as pool:
                registry = Registry(pool)
                assert await registry.identities() == configuration()['insides']
                assert (await registry.pair('child')).room == '!child:example.test'
                assert len(await registry.visible(Principal('inside', '@prime:example.test', 'prime'))) == 1
                assert len(await registry.visible(Principal('owner', 'owner'))) == 2
                async with pool.acquire() as conn:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute('DELETE FROM api.beings')
                cluster.psql("UPDATE api.beings SET room='!new:example.test' WHERE being='child'", database='zaum_models')
                assert (await registry.pair('child')).room == '!new:example.test'
        asyncio.run(check())
    finally:
        cluster.stop()
