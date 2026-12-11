"""Later-turn notebook context/search, plus a second being's real grant boundary."""
import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from tools.e2e.common import BEING, REPO, sql, check_calls
from tools.e2e.pair_dialogue import call
from inside import notebook


async def acceptance(side, being, matrix, saved, api, nonce):
    target = await notebook.room(side.cfg, matrix)
    note = next(step['notebook'] for step in reversed(saved['steps']) if 'notebook' in step)
    original = await matrix.event(target, note['event_id'])
    if nonce not in original['body'] or original['notebook']['work_id'] != saved['id']:
        raise ValueError('Closing note lacks exact original work provenance')
    literal = lambda s: "'" + s.replace("'", "''") + "'"
    deadline = time.monotonic()+60
    while sql('zaum_memory', 'SELECT count(*) FROM memory.chunks WHERE room_id='+literal(target)+
             ' AND event_id='+literal(note['event_id'])) == '0':
        if time.monotonic()>deadline: raise TimeoutError('Notebook was not indexed')
        await asyncio.sleep(.5)
    baseline = (await matrix.sync(None))['next_batch']
    response = await asyncio.to_thread(call, REPO, api['origin'], {'method':'POST','path':'/v1/dialogue',
        'body':{'transaction_id':nonce+'-notebook','body':json.dumps({'notebook_probe':nonce})}})
    deadline = time.monotonic()+60
    while True:
        batch = await matrix.sync(baseline, 1000)
        await side.queue_matrix(batch, baseline)
        work = await asyncio.to_thread(being.claim, side.owner, 0)
        if work is not None: break
        if time.monotonic()>deadline: raise TimeoutError('Notebook probe did not wake the inside')
        baseline=batch['next_batch']
    if len(work['events'])!=1 or work['events'][0]['event_id']!=response['event_id']:
        raise ValueError('Notebook itself queued work')
    outcome, record=await side.turn(work)
    await asyncio.to_thread(being.finish_work,work['id'],side.owner,outcome,record['note'],record['error'],0)
    if outcome!='ended': raise ValueError('Notebook probe failed: '+str(record['error']))
    result=await asyncio.to_thread(being.read_work,work['id'])
    context=next(s['model']['context'] for s in result['steps'] if 'model' in s)
    window=next(w for w in context['situation']['conversations'] if w['room_id']==target)
    if not any(m['event_id']==note['event_id'] for m in window['recent']):
        raise ValueError('The later context lacks the new notebook note')
    search=next(s['tool'] for s in result['steps'] if s.get('tool',{}).get('name')=='search_memory')
    found=json.loads(search['result'])['found']
    if note['event_id'] not in {m['event_id'] for m in found}:
        raise ValueError('Semantic notebook search did not retrieve the free text')
    # Root acceptance already reads stores. Check the real search authorization
    # in-process using the indexer's view, as the API does, to avoid emitting an
    # owner refusal alert. No other being's token is read or used.
    from api.memory import SearchMemory
    from apis.memory.app import execute_search
    import runtime_config
    other=SearchMemory(cfg=runtime_config.installation()['memory'],beings=REPO/'beings',
        pool=None,ledger_pool=None,matrix_token=Path('/etc/zaum/memory-api/matrix-token').read_text().strip(),pairs={})
    try:
        request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(memory=other)))
        denied=await execute_search(request,'prime','inside',{'operation':'notebook-isolation-'+nonce,
            'query':original['body'],'count':1,'scope':{'room_id':target}},matrix_id='@prime:zaum.ai')
        if denied.status_code!=403: raise ValueError('Another being can search the private notebook')
    finally:
        await other.close()
    calls = json.loads(sql('zaum_models', f"SELECT coalesce(json_agg(c),'[]') FROM "
        f"(SELECT id,being,side,route,ok,cost_usd,work_ref FROM models.calls "
        f"WHERE being='{BEING}' AND work_ref='work:{int(work['id'])}' ORDER BY id) c"))
    check_calls(calls)
    print('STEP notebook later context, semantic recall and second-being isolation PASS',flush=True)
    return {'room':target,'note_event':note['event_id'],'later_work':work['id'],'other_being':'prime','other_status':403,'calls':calls}
