"""Parent observes its independent child. Never opens the child's credential."""
import asyncio
import json
import subprocess
import time
from tools.e2e.common import sql


def literal(value):
    return "'" + value.replace("'", "''") + "'"


async def until(read, predicate, description):
    deadline = time.monotonic() + 90
    while True:
        value = await read()
        if predicate(value):
            return value
        if time.monotonic() >= deadline:
            raise TimeoutError('Child acceptance: '+description)
        await asyncio.sleep(.5)


async def acceptance(matrix, birth, nonce):
    container = json.loads(await asyncio.to_thread(subprocess.check_output,
        ['docker','inspect','zaum-inside-e2e_child'], text=True))[0]
    if (not container['State']['Running'] or container['State']['Pid'] <= 0
            or container['Config']['Entrypoint'] != ['python','-m','inside.child']
            or container['Config']['User'] in ('', '0', '0:0')):
        raise ValueError('Child is not an independent unprivileged standard Inside process')
    room = birth['parent_room']
    if room not in await matrix.joined_rooms():
        raise ValueError('Parent birth tool did not join its child room with its own identity')
    async def ready():
        return await asyncio.to_thread(sql,'zaum_models',
            "SELECT state->>'since' FROM being.runtime_state WHERE being='e2e_child'")
    await until(ready, bool, 'inside did not initialize its own sync cursor')
    evidence = []
    for command in ('REPLY', 'SILENCE'):
        event = await matrix.send(room, command+' '+nonce, 'child-'+command.lower()+'-'+nonce)
        async def work():
            value = await asyncio.to_thread(sql,'zaum_models',
                "SELECT row_to_json(w) FROM (SELECT w.id,w.state,w.steps,w.error FROM being.work w "
                "JOIN being.queue q ON q.being=w.being AND q.work_id=w.id "
                "WHERE w.being='e2e_child' AND q.source_key="+literal('matrix:'+event)+") w")
            return json.loads(value) if value else None
        result = await until(work, lambda w: w is not None and w['state'] in ('ended','failed'), 'turn did not end')
        if result['state'] != 'ended':
            raise ValueError('Child failed its turn: '+str(result['error']))
        names = [s['tool']['name'] for s in result['steps'] if 'tool' in s]
        expected = ['send_matrix'] if command == 'REPLY' else []
        if names != expected or any('delivery' in s for s in result['steps']):
            raise ValueError('Child did not use explicit send or silence')
        history = await matrix.history(room)
        replies = [e for e in history if e['sender'] == birth['inside'] and e.get('reply_to') == event]
        if len(replies) != (1 if command == 'REPLY' else 0):
            raise ValueError('Child room differs from explicit send/silence record')
        calls = json.loads(await asyncio.to_thread(sql,'zaum_models',
            "SELECT coalesce(json_agg(c),'[]') FROM (SELECT id,being,side,work_ref,cost_usd,route,ok FROM models.calls "
            "WHERE being='e2e_child' AND work_ref="+literal('work:'+str(result['id']))+" ORDER BY id) c"))
        if not calls or any(c['side'] != 'inside' or not c['ok'] or c['cost_usd'] != 0 for c in calls):
            raise ValueError('Child calls are not successful zero-cost attributed calls')
        evidence.append({'work':result['id'],'event':event,'tools':names,'calls':calls})
    print('STEP independent e2e_child: explicit send_matrix and silence PASS', flush=True)
    return {'container':container['Id'],'pid':container['State']['Pid'],'turns':evidence}
