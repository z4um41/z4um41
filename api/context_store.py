"""Narrow context reads and summary writes in one authenticated being's store."""
import asyncio
from contextlib import asynccontextmanager
import json

from apis.being.app import _event, _message, _session, _turn
from .problems import Failure


class ContextStore:
    def __init__(self, pool, tenant=None):
        self.pool = pool
        self.tenant = tenant
        self.loop = asyncio.get_running_loop()

    def sync(self, operation):
        return asyncio.run_coroutine_threadsafe(operation, self.loop).result()

    @asynccontextmanager
    async def connection(self,readonly=False):
        async with self.pool.acquire() as conn, conn.transaction(isolation='repeatable_read',readonly=readonly):
            if self.tenant is not None:
                await conn.execute('SET LOCAL ROLE zaum_inside_store')
                await conn.execute("SELECT set_config('zaum.being',$1,true)",self.tenant)
            yield conn

    async def rows(self, query, *args):
        async with self.connection() as conn:
            return await conn.fetch(query, *args)

    async def work(self, work_id, sources):
        async with self.connection(readonly=True) as conn:
            work = await conn.fetchrow("SELECT * FROM being.work WHERE id=$1 AND side='inside'", work_id)
            if work is None:
                raise Failure(404, 'context-work', 'No inside work with this ID')
            rows = await conn.fetch("SELECT * FROM being.queue WHERE work_id=$1 AND side='inside' ORDER BY id", work_id)
        events = [_event(row) for row in rows]
        if not sources or len(set(sources)) != len(sources) or any(
                sum(e['source_key'] == key for e in events) != 1 for key in sources):
            raise Failure(422, 'context-input', 'Context sources must name assigned work inputs exactly once')
        return [e for e in events if e['source_key'] in sources]

    def read_dialogue(self, after, limit):
        return [_message(row) for row in self.sync(self.rows(
            'SELECT * FROM being.dialogue WHERE session_id IS NULL AND seq>$1 ORDER BY seq LIMIT $2', after, limit))]

    def dialogue_message(self, message_id):
        rows = self.sync(self.rows('SELECT * FROM being.dialogue WHERE id=$1 AND session_id IS NULL', message_id))
        if not rows:
            raise Failure(404, 'context-dialogue', 'No dialogue message with this ID')
        return _message(rows[0])

    def session(self, session_id):
        rows = self.sync(self.rows('SELECT * FROM being.sessions WHERE id=$1', session_id))
        if not rows:
            raise Failure(404, 'context-session', 'No session with this ID')
        turns = self.sync(self.rows('SELECT * FROM being.dialogue WHERE session_id=$1 ORDER BY seq', session_id))
        return {'session': _session(rows[0]), 'turns': [_turn(row) for row in turns]}

    def summaries(self, scope):
        rows = self.sync(self.rows("SELECT * FROM being.summaries WHERE side='inside' AND scope=$1 ORDER BY level,id", scope))
        return [{'id': r['id'], 'level': r['level'], 'covers': json.loads(r['covers']), 'text': r['text'],
                 'route': r['route'], 'call_id': r['call_id'], 'created_at': r['created_at'].isoformat()} for r in rows]

    def add_summary(self, scope, level, covers, text, route=None, call_id=None):
        rows = self.sync(self.rows("INSERT INTO being.summaries (side,scope,level,covers,text,route,call_id) "
            "VALUES ('inside',$1,$2,$3::jsonb,$4,$5,$6) ON CONFLICT DO NOTHING RETURNING id",
            scope, level, json.dumps(covers), text, route, call_id))
        return {'id': rows[0]['id'] if rows else None, 'stored': bool(rows)}
