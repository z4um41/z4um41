"""The standard being-store handlers, bound to one authenticated shared inside."""
import json
from types import SimpleNamespace

import asyncpg
from fastapi import Request
from pydantic import BaseModel, ConfigDict

from apis.being import app as standard
from .problems import Failure


async def scope(request,person):
    async with request.app.state.pool.acquire() as conn:
        row = await conn.fetchrow('SELECT a.settings,b.inside FROM api.child_processes a '
            'JOIN api.beings b USING (being) WHERE a.being=$1',person.being)
    if row is None or row['inside'] != person.subject:
        raise Failure(403,'inside-store','Inside has no provisioned store',cause='no_grant')
    settings=json.loads(row['settings'])
    # Explicit inherited runtime settings are provisioned before a shared inside starts.
    if 'runtime' not in settings:
        raise Failure(409,'inside-store-settings','Birth has no standard Inside runtime settings')
    return settings


class StateUpdate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    revision: int
    state: dict
    self_text: str
    dialogue_stop: dict | None


async def bound(request):
    from .app import require
    person=require(request,'inside')
    settings=await scope(request,person)
    config=SimpleNamespace(being=person.being,store_being=person.being,
        roles={'inside':'zaum_inside_store'},runtime=settings['runtime'])
    state=SimpleNamespace(pool=request.app.state.pool,config=config,dialogue=request.app.state.store_changes)
    proxy=SimpleNamespace(app=SimpleNamespace(state=state),path_params=request.path_params,
        query_params=request.query_params,is_disconnected=request.is_disconnected)
    return proxy


async def invoke(request,handler,payload):
    proxy=await bound(request)
    if not isinstance(payload,dict):
        raise Failure(422,'inside-store-request','Request must be an object')
    try:
        response=await handler.__wrapped__(proxy,'inside',payload)
    except (ValueError,TypeError,KeyError):
        raise Failure(422,'inside-store-request','Invalid store request') from None
    except asyncpg.IntegrityConstraintViolationError:
        raise Failure(409,'inside-store-conflict','Store constraint refused the operation') from None
    except asyncpg.RaiseError:
        raise Failure(409,'inside-store-conflict','Store mutation refused') from None
    if response.status_code >= 400:
        raise Failure(response.status_code,'inside-store-request',json.loads(response.body)['error'])
    if request.method != 'GET':
        await request.app.state.store_changes._bump()
    return response


ROUTES=[
    ('POST','/queue',standard.enqueue),
    ('POST','/work/claim',standard.claim_work),
    ('GET','/work/{wid}',standard.read_work),
    ('POST','/work/{wid}/append',standard.append_work),
    ('POST','/work/{wid}/finish',standard.finish_work),
    ('POST','/loop_turns',standard.record_loop_turn),
    ('GET','/tool-grants',standard.tool_grants),
    ('GET','/sessions/{sid}',standard.read_session),
    ('GET','/summaries',standard.list_summaries),
    ('POST','/summaries',standard.add_summary),
    ('GET','/schedule',standard.list_schedule),
    ('POST','/schedule',standard.add_schedule),
    ('POST','/schedule/{sid}/sent',standard.schedule_sent),
    ('POST','/schedule/{sid}/cancel',standard.cancel_schedule),
]


def install(app):
    app.state.store_changes=standard.Dialogue()
    for method,path,handler in ROUTES:
        def endpoint(h,path):
            async def call(request: Request):
                try:
                    body=await request.json() if request.method != 'GET' else {}
                except ValueError:
                    raise Failure(422,'inside-store-request','Request must be JSON') from None
                return await invoke(request,h,body)
            if '{wid}' in path:
                async def with_work(request: Request,wid: int):
                    return await call(request)
                return with_work
            if '{sid}' in path:
                async def with_schedule(request: Request,sid: int):
                    return await call(request)
                return with_schedule
            return call
        app.add_api_route('/v1/inside-store'+path,endpoint(handler,path),methods=[method],
                          openapi_extra=({'requestBody':{'required':True,'content':{'application/json':{'schema':{'type':'object'}}}}} if method!='GET' else {}),
                          name='inside_store_'+handler.__name__)

    @app.get('/v1/inside-store/configuration',response_model=dict)
    async def configuration(request: Request):
        from .app import require
        settings=await scope(request,require(request,'inside'))
        if 'inside_config' not in settings:
            raise Failure(409,'inside-configuration','Standard Inside configuration is not initialized')
        import runtime_config
        return {'config':settings['inside_config'],'runtime':settings['runtime'],
                'model_timeout_s':runtime_config.installation()['model_api']['client_timeout_s'],
                'installation': {**{k: runtime_config.installation()[k] for k in ('name','center')},
                                 'memory': {'matrix_id': runtime_config.installation()['memory']['matrix_id']}}}

    @app.post('/v1/inside-store/birth-room',response_model=dict)
    async def birth_room(request: Request):
        from .app import require
        from . import birth
        return await birth.claim(request,require(request,'inside'))

    @app.get('/v1/inside-store/state',response_model=dict)
    async def get_state(request: Request):
        proxy=await bound(request)
        row=await standard._run(proxy,'inside',lambda c:c.fetchrow('SELECT * FROM being.runtime_state'))
        if row is None:
            raise Failure(409,'inside-store-state','Birth has not initialized the Inside state')
        return {'revision':row['revision'],'state':json.loads(row['state']),
                'self_text':row['self_text'],'dialogue_stop':json.loads(row['dialogue_stop']) if row['dialogue_stop'] else None}

    @app.put('/v1/inside-store/state',response_model=dict)
    async def put_state(body: StateUpdate,request: Request):
        proxy=await bound(request)
        row=await standard._run(proxy,'inside',lambda c:c.fetchrow(
            'UPDATE being.runtime_state SET state=$2::jsonb,self_text=$3,dialogue_stop=$4::jsonb,revision=revision+1,updated_at=clock_timestamp() '
            'WHERE revision=$1 RETURNING revision',body.revision,json.dumps(body.state),body.self_text,
            json.dumps(body.dialogue_stop) if body.dialogue_stop is not None else None))
        if row is None:
            raise Failure(409,'inside-store-state','Inside state changed; reload before writing')
        return dict(row)
