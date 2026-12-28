"""Pair dialogue backed only by Matrix; no outside receives an AS credential."""
import asyncio
import time
from urllib.parse import quote
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .problems import Failure


class Pair(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    inside: str = Field(pattern=r'^@[^:]+:.+$')
    outside: str = Field(pattern=r'^@zaum-outside-[^:]+:.+$')
    room: str = Field(pattern=r'^!.+$')
    indexer: str = Field(pattern=r'^@[^:]+:.+$')

    @model_validator(mode='after')
    def distinct(self):
        if len({self.inside, self.outside, self.indexer}) != 3:
            raise ValueError('Pair members must be distinct')
        return self


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    timeout_s: float = Field(gt=0)
    page_size: int = Field(gt=0, le=1000, strict=True)
    poll_interval_s: float = Field(gt=0)
    max_wait_s: float = Field(gt=0)
    pairs: dict[str, Pair]

    @model_validator(mode='after')
    def unique(self):
        for field in ('room', 'inside', 'outside'):
            values = [getattr(pair, field) for pair in self.pairs.values()]
            if len(values) != len(set(values)):
                raise ValueError('Each pair needs its own ' + field)
        return self


class Send(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    transaction_id: str = Field(pattern=r'^[A-Za-z0-9._:-]{1,200}$')
    body: str = Field(min_length=1)


class Receipt(BaseModel):
    event_id: str


class Events(BaseModel):
    events: list[dict]
    next_event_id: str | None


class Dialogue:
    def __init__(self, http, homeserver, token, settings, registry, pool=None):
        if not token:
            raise ValueError('Matrix application-service token required')
        self.registry = registry
        self.pool = pool
        self.http, self.homeserver, self.token, self.settings = http, homeserver.rstrip('/'), token, settings

    async def matrix(self, pair, method, path, *, params=None, body=None):
        try:
            result = await self.http.request(method, self.homeserver + '/_matrix/client/v3' + path,
                headers={'Authorization': 'Bearer ' + self.token},
                params={'user_id': pair.outside, **(params or {})}, json=body,
                timeout=self.settings.timeout_s)
        except httpx.HTTPError:
            raise Failure(503, 'dialogue-matrix-unavailable', 'Pair Matrix request failed') from None
        if result.status_code != 200:
            raise Failure(502, 'dialogue-matrix', f'Pair Matrix request returned HTTP {result.status_code}')
        try:
            value = result.json()
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except ValueError:
            raise Failure(502, 'dialogue-matrix-response', 'Pair Matrix response is not an object') from None

    async def check(self, pair):
        rooms = await self.matrix(pair, 'GET', '/joined_rooms')
        members = await self.matrix(pair, 'GET', '/rooms/' + quote(pair.room, safe='') + '/joined_members')
        if set(rooms['joined_rooms']) != {pair.room} or set(members['joined']) != {pair.inside, pair.outside, pair.indexer}:
            raise Failure(409, 'dialogue-membership', 'Pair membership differs from its registration')

    async def _require_awake(self, being):
        if self.pool is None:
            return
        async with self.pool.acquire() as conn:
            state = await conn.fetchval("SELECT state FROM api.outside_state WHERE being=$1", being)
        if state == 'asleep':
            raise Failure(403, 'outside-asleep', f'Outside {being} is asleep; dialogue refused', cause='no_grant')

    async def send(self, being, body, *, msgtype="m.text"):
        import hashlib, json
        await self._require_awake(being)
        pair = await self.registry.pair(being)
        await self.check(pair)
        path = '/rooms/' + quote(pair.room, safe='')
        # Message types are selected by the API, never by an outside's Send body.
        content = {'msgtype': msgtype, 'body': body.body}
        body_sha = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        if self.pool is not None:
            async with self.pool.acquire() as conn:
                row = await conn.fetchrow("SELECT body_sha256, event_id FROM api.dialogue_idempotency WHERE being=$1 AND txn_id=$2",
                                          being, body.transaction_id)
            if row is not None:
                if row['body_sha256'] != body_sha:
                    raise Failure(409, 'dialogue-transaction', 'Transaction id already names different content')
                return {'event_id': row['event_id']}
        # Matrix owns durable transaction deduplication, including concurrent sends.
        receipt = await self.matrix(pair, 'PUT', path + '/send/m.room.message/' + quote(body.transaction_id, safe=''), body=content)
        saved = await self.matrix(pair, 'GET', path + '/event/' + quote(receipt['event_id'], safe=''))
        if saved['sender'] != pair.outside or saved['type'] != 'm.room.message' or saved['content'] != content:
            raise Failure(409, 'dialogue-transaction', 'Transaction id already names different content')
        if self.pool is not None:
            async with self.pool.acquire() as conn:
                await conn.execute(
                    "INSERT INTO api.dialogue_idempotency (being, txn_id, body_sha256, event_id) VALUES ($1,$2,$3,$4) "
                    "ON CONFLICT (being, txn_id) DO NOTHING",
                    being, body.transaction_id, body_sha, receipt['event_id'],
                )
        return {'event_id': receipt['event_id']}

    async def page(self, pair, after):
        path = '/rooms/' + quote(pair.room, safe='')
        params = {'dir': 'f', 'limit': self.settings.page_size}
        if after is not None:
            anchor = await self.matrix(pair, 'GET', path + '/context/' + quote(after, safe=''), params={'limit': 0})
            item = anchor['event']
            if item['event_id'] != after or item['sender'] not in (pair.inside, pair.outside) or item['type'] != 'm.room.message':
                raise Failure(422, 'dialogue-cursor', 'Cursor must name a member message in this pair room')
            params['from'] = anchor['end']
        # Filtering at the homeserver avoids gaps caused by pages of membership or own events.
        import json
        params['filter'] = json.dumps({'types': ['m.room.message'], 'senders': [pair.inside, pair.outside]})
        page = await self.matrix(pair, 'GET', path + '/messages', params=params)
        events = page['chunk']
        if any(e['sender'] not in (pair.inside, pair.outside) or e['type'] != 'm.room.message' or e['room_id'] != pair.room
               or e['event_id'] == after for e in events):
            raise Failure(502, 'dialogue-events', 'Matrix returned events outside the requested pair stream')
        return {'events': events, 'next_event_id': events[-1]['event_id'] if events else after}

    async def events(self, being, after, wait_s, refresh):
        if wait_s > self.settings.max_wait_s:
            raise Failure(422, 'dialogue-wait', 'wait_s exceeds the configured dialogue maximum')
        await self._require_awake(being)
        pair = await self.registry.pair(being)
        deadline = time.monotonic() + wait_s
        await self.check(pair)
        while True:
            result = await self.page(pair, after)
            # A long poll never returns content under an expired or revoked registration.
            if result['events']:
                await refresh()
                return result
            if time.monotonic() >= deadline:
                return result
            await asyncio.sleep(min(self.settings.poll_interval_s, max(0, deadline - time.monotonic())))


def configuration(pair):
    return {'transport': 'matrix', 'room_id': pair.room, 'inside_id': pair.inside,
            'outside_id': pair.outside, 'allowed_members': [pair.inside, pair.outside, pair.indexer]}


class Configuration(BaseModel):
    transport: Literal["matrix"]
    room_id: str
    inside_id: str
    outside_id: str
    allowed_members: list[str]
