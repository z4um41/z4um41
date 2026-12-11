"""API-owned pools and caller-bound context/memory resources."""
import asyncio
import json
import re
from pathlib import Path

import asyncpg
import runtime_config
from .memory import SearchMemory
from .problems import Failure


class Reads:
    def __init__(self, dsn, ledger_pool, size):
        self.dsn, self.ledger_pool, self.size = dsn, ledger_pool, size
        self.pools = {}
        self.lock = asyncio.Lock()

    async def pool(self, database):
        async with self.lock:
            if database not in self.pools:
                self.pools[database] = await asyncpg.create_pool(self.dsn, database=database,
                                                               min_size=1, max_size=self.size)
            return self.pools[database]

    async def memory(self, request):
        async with self.ledger_pool.acquire() as conn:
            children = await conn.fetch('SELECT c.being,c.settings,b.parent,c.origin FROM api.child_processes c JOIN api.births b USING(being)')

        memory = SearchMemory(cfg=runtime_config.installation()['memory'],
            beings=Path('/run/zaum-beings'), pool=await self.pool('zaum_memory'),
            ledger_pool=self.ledger_pool, matrix_token=request.headers['authorization'].split(' ', 1)[1],
            pairs=await request.app.state.beings.pairs())

        memory.shared_rooms = {}
        memory.parent_rooms = {}
        for row in children:
            settings = json.loads(row['settings'])
            memory.shared_rooms[row['being']] = settings['memory_grant']
            memory.parent_rooms.setdefault(row['parent'], []).append(json.loads(row['origin'])['parent_room'])
        return memory

    async def store_resources(self, being):
        async with self.ledger_pool.acquire() as conn:
            shared = await conn.fetchval("SELECT 1 FROM api.child_processes WHERE being=$1", being)
        return (self.ledger_pool, being) if shared else (await self.pool(being), None)

    async def context_resources(self, person):
        async with self.ledger_pool.acquire() as conn:
            row = await conn.fetchrow('SELECT settings FROM api.child_processes WHERE being=$1', person.being)
        if row is None:
            return self.configuration(person), await self.pool(person.being), None, None
        settings = json.loads(row['settings'])
        cfg = settings['inside_config']
        cfg['installation_file'] = str(runtime_config.installation_path())
        return cfg, self.ledger_pool, person.being, settings['runtime']

    def configuration(self, person):
        if not re.fullmatch(r'[a-z][a-z0-9_]*', person.being):
            raise Failure(500, 'context-registration', 'Inside registration is not a store identity')
        path = runtime_config.REPO / 'beings' / person.being / 'inside.json'
        if not path.is_file():
            raise Failure(503, 'context-configuration', 'Inside context configuration is not installed')
        cfg = json.loads(path.read_text())
        cfg['installation_file'] = str(runtime_config.installation_path())
        return cfg

    async def close(self):
        for pool in self.pools.values():
            await pool.close()
