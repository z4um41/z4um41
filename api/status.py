"""Owner status from inside stores and the funding ledger."""
import asyncio
from datetime import datetime, timezone
from html import escape
from typing import Generic, TypeVar

from pydantic import BaseModel, Field, ConfigDict

from apis.model import envelope
from .problems import Failure, event


T = TypeVar("T")


class ReadResult(BaseModel, Generic[T]):
    value: T | None
    error: dict[str, str] | None


class Turn(BaseModel):
    id: int
    work_id: int | None
    started_at: datetime
    ended_at: datetime
    outcome: str
    error: str | None


class TurnRecords(BaseModel):
    last_turn: Turn | None
    recent_failures: list[dict]
    recent_stops: list[dict]


class InsideStatus(BaseModel):
    turns: ReadResult[TurnRecords]


class Status(BaseModel):
    observed_at: datetime
    recent_limit: int
    beings: dict[str, InsideStatus]
    funding: ReadResult[dict]


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    recent_limit: int = Field(gt=0, le=100, strict=True)
    timeout_s: float = Field(gt=0, le=60)


async def section(name, read):
    try:
        return {'value': await read(), 'error': None}
    except Exception as error:
        code = error.code if isinstance(error, Failure) else type(error).__name__
        event('status-unreadable:' + name + ':' + code, status=503)
        detail = error.detail if isinstance(error, Failure) else name + ' is unreadable'
        return {'value': None, 'error': {'type': code, 'detail': detail}}


async def turns(reads, being, limit):
    from .context_store import ContextStore
    pool, tenant = await reads.store_resources(being)
    async with ContextStore(pool, tenant).connection(readonly=True) as conn:
        last = await conn.fetchrow("SELECT id, work_id, started_at, ended_at, outcome, error "
            "FROM being.loop_turns WHERE side='inside' ORDER BY ended_at DESC,id DESC LIMIT 1")
        failures = await conn.fetch("SELECT id,work_id,ended_at,outcome,error FROM being.loop_turns "
            "WHERE side='inside' AND (error IS NOT NULL OR outcome<>'ended') "
            "ORDER BY ended_at DESC,id DESC LIMIT $1", limit)
        stops = await conn.fetch("SELECT id AS work_id,state,created_at,finished_at,error FROM being.work "
            "WHERE side='inside' AND (state='failed' OR EXISTS "
            "(SELECT 1 FROM jsonb_array_elements(steps) s WHERE s ?| "
            "ARRAY['allowance_refused','context_unfit','model_api_stopped'])) "
            "ORDER BY id DESC LIMIT $1", limit)
    return {'last_turn': dict(last) if last is not None else None,
            'recent_failures': [dict(row) for row in failures], 'recent_stops': [dict(row) for row in stops]}


async def read(reads, ledger_pool, beings, settings):
    """Shared by owner HTTP routes and the privileged deployment acceptance test."""
    observed = datetime.now(timezone.utc)
    async def record(being):
        return await asyncio.wait_for(turns(reads, being, settings.recent_limit), settings.timeout_s)
    async def funding():
        async with ledger_pool.acquire() as conn:
            view = await envelope.inspect(conn)
        current = view['envelope']
        # inspect returns the most recent envelope even when closed. The page
        # explicitly distinguishes that receipt from an open funding envelope.
        if current is None:
            return {'open_envelope': None, 'latest_envelope': None}
        return {'open_envelope': current if current['state'] == 'open' and not current['ended'] else None,
                'latest_envelope': current}
    result = {}
    for being in sorted(set(beings)):
        result[being] = {'turns': await section(being + ':turns', lambda: record(being))}
    money = await section('funding', lambda: asyncio.wait_for(funding(), settings.timeout_s))
    return Status(observed_at=observed, recent_limit=settings.recent_limit, beings=result, funding=money)


def page(document):
    """Plain server-rendered page. Records and errors are always escaped."""
    def text(value):
        if isinstance(value, datetime):
            return value.astimezone(timezone.utc).isoformat()
        return escape(str(value))
    def table(rows):
        if not rows:
            return '<p>No records.</p>'
        columns = list(rows[0])
        return '<table><thead><tr>' + ''.join('<th>' + text(k.replace('_', ' ')) + '</th>' for k in columns) + (
            '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>' +
                (text(row[k]) if row[k] is not None else '—') + '</td>' for k in columns) + '</tr>' for row in rows)
            + '</tbody></table>')
    def unreadable(section):
        return '<p>Unreadable: ' + text(section.error['detail']) + ' (' + text(section.error['type']) + ')</p>'
    body = '<h1>ZAUM status</h1><p>Observed ' + text(document.observed_at) + (
        '. Times are UTC. <a href="/status">Refresh</a></p>')
    for being, inside in document.beings.items():
        body += '<section><h2>' + text(being) + ' inside</h2>'
        if inside.turns.error:
            body += unreadable(inside.turns)
        else:
            records = inside.turns.value
            body += '<h3>Last turn</h3>' + (table([records.last_turn.model_dump()]) if records.last_turn else '<p>No turn recorded.</p>')
            body += '<h3>Recent failures</h3>' + table(records.recent_failures)
            body += '<h3>Recent work stops</h3>' + table(records.recent_stops)
        body += '</section>'
    body += '<section><h2>Installation funding</h2>'
    if document.funding.error:
        body += unreadable(document.funding)
    else:
        funding = document.funding.value
        if funding['open_envelope'] is None:
            body += '<p>No envelope is open.</p>'
        current = funding['latest_envelope']
        if current is not None:
            body += table([{'envelope': current['id'], 'state': current['state'], 'ended': current['ended'],
                'limit_usd': current['max_usd'], 'settled_usd': current['settled_usd'],
                'reserved_usd': current['reserved_usd'], 'unknown_usd': current['unknown_usd'],
                'left_usd': current['left_usd'], 'ends_at': current['ends_at'],
                'attempts': current['attempts'], 'tool_executions': current['tool_executions']}])
    body += '</section><p>Recent-record limit: ' + str(document.recent_limit) + ' per list (API status configuration).</p>'
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width, initial-scale=1"><title>ZAUM status</title></head><body>' + body + '</body></html>')
