"""Snapshot explicit parent settings and bounded grants for a new standard Inside."""
import json
import math
from datetime import datetime, timezone

import runtime_config
from api.auth import Principal
from api.context_store import ContextStore
from api.problems import Failure
from inside import registered_outside
from inside.runtime import tools_for
from inside.extensions import definition_sha256
from lifecycle.tool_grants import ACTIVE_SQL


async def inherited(request, conn, parent):
    row = await conn.fetchrow('SELECT settings FROM api.child_processes WHERE being=$1', parent)
    if row is None:
        pair = await request.app.state.beings.pair(parent)
        cfg = request.app.state.reads.configuration(Principal('inside', pair.inside, parent))
        runtime = runtime_config.being(parent)
        store = ContextStore(await request.app.state.reads.pool(parent))
    else:
        settings = json.loads(row['settings'])
        cfg, runtime = settings['inside_config'], settings['runtime']
        store = ContextStore(request.app.state.pool, parent)
    grants = await store.rows(ACTIVE_SQL, runtime_config.installation()['name'], parent)
    routes = await conn.fetch("SELECT kind,route FROM models.current_pointers WHERE being=$1 AND side='inside' AND kind IN ('chat','summary')", parent)
    if {r['kind'] for r in routes} != {'chat', 'summary'}:
        raise Failure(409, 'birth-models', 'Parent must have explicit chat and summary routes')
    allowance = await conn.fetchrow("SELECT * FROM models.allowances WHERE being=$1 AND side='inside' AND scope='standing'", parent)
    if allowance is None or allowance['state'] != 'open':
        raise Failure(409, 'birth-funding', 'Parent must have an open standing ledger')
    limits = {k: allowance[k] for k in ('owned_calls_per_hour','owned_seconds_per_hour')}
    if any(type(v) is not int or v < 0 for v in limits.values()):
        raise Failure(409, 'birth-settings', 'Parent must have explicit owned-route limits')
    # Memory search is funded under tool limits; without the parent's, the child's first search is refused.
    limits['tool_limits'] = allowance['tool_limits']
    return cfg, runtime, grants, routes, limits


async def initialize(request, conn, body, origin, actor):
    parent_cfg, runtime, grants, routes, limits = await inherited(request, conn, body.parent)
    inside = origin['inside']
    indexer = runtime_config.installation()['memory']['matrix_id']
    server = inside.split(':', 1)[1]
    parent_pair = await request.app.state.beings.pair(body.parent)
    cfg = {'being': body.being, 'matrix_id': inside, 'homeserver': request.app.state.auth.homeserver,
        'zaum_api': request.app.state.origin,
        'dialogue': {'transport': 'matrix', 'room_id': origin['room'], 'inside_id': inside,
                     'outside_id': origin['outside'], 'allowed_members': [inside,origin['outside'],indexer]},
        'outside': origin['outside'], 'outside_about': 'inside.registered_outside',
        'outside_facts': {'source': 'recorded birth', 'registration': origin['outside_identity']},
        'store_about': 'Shared inside records in the Zaum API.',
        'max_output_tokens': parent_cfg['max_output_tokens'], 'context_conversations': [],
        'self_room': {'room_id': origin['parent_room'], 'allowed_members': [inside,parent_pair.inside,indexer]},
        'notebook': {'room': '#zaum-notebook-'+body.being+':'+server, 'indexer': indexer,
                     'join_timeout_s': parent_cfg['notebook']['join_timeout_s']},
        'origin': {'source': 'conversation birth', 'text': json.dumps(origin)},
        'settings_source': 'birth snapshot from '+body.parent}
    # Search authority is an inside-only grant, independent of whether a search tool is enabled.
    cfg['passive_memory'] = {**parent_cfg['passive_memory'], 'scopes': [{'room_id': origin['parent_room']}]}
    definitions = [t for t in tools_for(cfg, registered_outside) if t['function']['name'] in ('send_matrix', 'update_gate')]
    allowed = {(g['tool'], g['definition_sha256']) for g in grants}
    if len(definitions) != 2 or any((t['function']['name'], definition_sha256(t)) not in allowed for t in definitions):
        raise Failure(409, 'birth-basic-grants', 'Parent must hold current send_matrix and update_gate grants')
    await conn.execute("SELECT set_config('zaum.being',$1,true)", body.being)
    await conn.execute("INSERT INTO being.runtime_state(being,state,self_text) VALUES ($1,'{}','')", body.being)
    for definition in definitions:
        name, digest = definition['function']['name'], definition_sha256(definition)
        expiries = [g['expires_at'] for g in grants if g['tool'] == name and g['definition_sha256'] == digest]
        expiry = None if None in expiries else max(expiries)
        ttl = None if expiry is None else math.ceil((expiry-datetime.now(timezone.utc)).total_seconds())
        if ttl is not None and ttl <= 0:
            raise Failure(409, 'birth-grant-expired', 'Parent basic grant expired during birth')
        proposal = await conn.fetchval("SELECT being.proposal_id($1,$2,'inside',$3,$4,'birth: inherited basic tool',$5,$6)",
            runtime_config.installation()['name'],body.being,name,digest,ttl,expiry is None)
        await conn.execute("INSERT INTO being.tool_proposals(id,installation,being,side,tool,definition_sha256,purpose,expires_in_s,no_expiry,proposed_by) "
            "VALUES ($1,$2,$3,'inside',$4,$5,'birth: inherited basic tool',$7,$8,$6)",proposal,runtime_config.installation()['name'],body.being,name,digest,actor,ttl,expiry is None)
        await conn.execute("INSERT INTO being.tool_grants(proposal_id,tool,definition_sha256,operation,granted_by,surface,reason,expires_at) "
            "VALUES ($1,$2,$3,$4,$5,'birth','Inherited current parent permission at birth',$6)",proposal,name,digest,'birth:'+body.being+':'+name,actor,expiry)
    await conn.execute("INSERT INTO models.allowances(being,side,scope,budget_usd,set_by,reason,owned_calls_per_hour,owned_seconds_per_hour,tool_limits) "
        "VALUES ($1,'inside','standing',0,$2,$3,$4,$5,$6::jsonb)",body.being,actor,'Birth inherited from '+body.parent,
        limits['owned_calls_per_hour'],limits['owned_seconds_per_hour'],limits['tool_limits'])
    for route in routes:
        await conn.execute("INSERT INTO models.pointers(being,side,kind,route,fallbacks,set_by,reason) "
            "VALUES ($1,'inside',$2,$3,ARRAY[]::text[],$4,$5)",body.being,route['kind'],route['route'],actor,'Birth inherited from '+body.parent)
    settings = {'runtime': runtime, 'inside_config': cfg,
        'memory_grant': {'matrix_id': inside, 'rooms': [origin['room'],origin['parent_room'],cfg['notebook']['room']]}}
    await conn.execute('INSERT INTO api.child_processes(being,run_mode,settings,origin) VALUES ($1,$2,$3::jsonb,$4::jsonb)',
        body.being,body.run_mode,json.dumps(settings),json.dumps(origin))
