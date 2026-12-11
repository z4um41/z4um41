"""Current Matrix registrations, shared by authentication, dialogue and management."""
import asyncpg

from .dialogue import Pair
from .problems import Failure


class Registration(Pair):
    being: str
    registered_by: str
    registered_at: str


class Registry:
    def __init__(self, pool):
        self.pool = pool

    async def rows(self):
        try:
            async with self.pool.acquire() as conn:
                rows = await conn.fetch('SELECT being, inside, outside, room, indexer, registered_by, registered_at '
                                        'FROM api.beings ORDER BY being')
        except (asyncpg.PostgresError, OSError, TimeoutError):
            raise Failure(503, 'being-registry', 'Being registration store is unavailable') from None
        return [{**dict(row), 'registered_at': row['registered_at'].isoformat()} for row in rows]

    async def identities(self):
        return {row['inside']: row['being'] for row in await self.rows()}

    async def pairs(self):
        return {row['being']: Pair.model_validate({k: row[k] for k in ('inside', 'outside', 'room', 'indexer')})
                for row in await self.rows()}

    async def pair(self, being):
        pairs = await self.pairs()
        if being not in pairs:
            raise Failure(409, 'dialogue-unconfigured', 'This being has no registered pair room')
        return pairs[being]

    async def visible(self, person):
        if person.kind not in ('owner', 'inside'):
            raise Failure(403, 'being-registration', 'Only the owner or an inside may read registrations', cause='no_grant')
        rows = await self.rows()
        return rows if person.kind == 'owner' else [r for r in rows if r['being'] == person.being]
