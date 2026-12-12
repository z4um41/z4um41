"""Actual migration and API role against disposable PostgreSQL."""
import asyncio
from pathlib import Path
import shutil
import asyncpg
import pytest
from rehearsal.cluster import Cluster
from api.outside_identity import OutsideAuthentication, Settings
from api.problems import Failure

pytestmark = pytest.mark.skipif(not all(shutil.which(x) for x in ('initdb','pg_ctl','psql')), reason='Postgres tools required')


def test_registry_migration_and_revocation(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    cluster = Cluster()
    try:
        cluster.models()
        cluster.psql((root / 'api/db/001_service_role.sql').read_text(), database='zaum_models')
        cluster.psql((root / 'api/db/005_outside_identity.sql').read_text(), database='zaum_models')
        assert cluster.psql("SELECT name FROM models.migrations WHERE name='005_outside_identity'", database='zaum_models').strip() == '005_outside_identity'
        async def check():
            import jwt, time
            pool = await asyncpg.create_pool(cluster.dsn('zaum_api','zaum_models'), min_size=1, max_size=1)
            try:
                settings = Settings(socket='unix:///unused', issuer='spiffe://zaum.local', trust_domain='zaum.local',
                                    audience='zaum-api', max_remaining_s=300, timeout_s=2.0)
                auth = OutsideAuthentication(settings, pool)
                subject = 'spiffe://zaum.local/outside/prime'
                monkeypatch.setattr(auth, 'verify', lambda token: subject)  # RPC/crypto covered by HTTP tests.
                token = jwt.encode(dict(iss=settings.issuer, sub=subject, aud=['zaum-api'], exp=time.time()+60), 'fixture', algorithm='HS256')
                assert (await auth.authenticate(token)).being == 'prime'
                async with pool.acquire() as conn:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute("DELETE FROM api.outside_identities")
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute("UPDATE api.outside_identities SET being='other'")
                cluster.psql("UPDATE api.outside_identities SET revoked_at=clock_timestamp(), revoked_by='fixture', "
                             "revocation_reason='test' WHERE being='prime'", database='zaum_models')
                with pytest.raises(Failure) as failure:
                    await auth.authenticate(token)
                assert failure.value.cause == 'revoked_token'
            finally:
                await pool.close()
        asyncio.run(check())
    finally:
        cluster.stop()
