"""Shared memory search with verified Matrix identity, existing grants and metering."""
import asyncio
import json
from types import SimpleNamespace

import httpx
from apis.memory.app import Memory, authorized_rooms, execute_search
from apis.memory import embedding
from .problems import Failure, event


class SearchMemory(Memory):
    def __init__(self, *, cfg, beings, pool, ledger_pool, matrix_token, pairs):
        self.cfg, self.beings, self.pool, self.ledger_pool = cfg, beings, pool, ledger_pool
        self.pair_rooms = pairs
        embedding.validate(cfg['embedding_limits'])
        self.matrix = httpx.AsyncClient(base_url=cfg['homeserver'] + '/_matrix/client/v3',
            headers={'Authorization': 'Bearer ' + matrix_token}, timeout=90, trust_env=False)
        self.embedder = httpx.AsyncClient(timeout=cfg['embedding_limits']['timeout_s'], trust_env=False)

    async def close(self):
        await self.matrix.aclose()
        await self.embedder.aclose()


async def access(memory, person, room_id):
    granted = await authorized_rooms(memory, person.being, 'inside', matrix_id=person.subject)
    if not isinstance(granted, tuple):
        raise Failure(granted.status_code, 'memory-access', 'Memory authorization failed',
                      cause='no_grant' if granted.status_code == 403 else None)
    matrix_id, rooms = granted
    if matrix_id != person.subject or room_id not in rooms:
        raise Failure(403, 'memory-access', 'Room is not granted and currently joined', cause='no_grant')
    return {'as': matrix_id, 'room_id': room_id}


async def search(memory, person, payload, work_ref):
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(memory=memory)))
    result = await execute_search(request, person.being, 'inside', payload, matrix_id=person.subject, work_ref=work_ref)
    if result.status_code != 200:
        raise Failure(result.status_code, 'funding-refused' if result.status_code == 402 else 'memory-search',
                      'Memory search funding was refused' if result.status_code == 402 else
                      'Memory search failed; inspect its operational record',
                      cause='no_grant' if result.status_code == 403 else None)
    value = json.loads(result.body)
    if value['as'] != person.subject:
        raise Failure(500, 'memory-identity', 'Memory response identity differs from the caller')
    event('memory-search-completed', status=200, actor=person.subject, work_ref=work_ref)
    return value


class ContextMemory:
    """Bridge the synchronous context retrieval code to this request's API service."""
    def __init__(self, memory, person, work_ref):
        self.memory, self.person, self.work_ref = memory, person, work_ref
        self.loop = asyncio.get_running_loop()

    def wait(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result()

    def access(self, room_id):
        return self.wait(access(self.memory, self.person, room_id))

    def search(self, query, count, scope, *, operation):
        return self.wait(search(self.memory, self.person,
            {'query': query, 'count': count, 'scope': scope, 'operation': operation}, self.work_ref))
