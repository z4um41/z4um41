"""An explicit private Matrix room in runtime fixtures, with persisted messages."""
import copy
import json
from pathlib import Path


def provision(cfg, matrix):
    cfg = copy.deepcopy(cfg)
    cfg["matrix_id"] = matrix.user_id
    target = '!notebook:' + cfg['being'] + '.test'
    indexer = json.loads(Path(cfg['installation_file']).read_text())['memory']['matrix_id']
    cfg['notebook'] = {'room': target, 'indexer': indexer, 'join_timeout_s': 60}
    if cfg.get('passive_memory') is None:
        cfg['passive_memory'] = {'query_chars': 2000, 'count': 4, 'scopes': [{'room_id': target}]}
    if hasattr(matrix, 'notebook_messages'):
        return cfg
    matrix.notebook_messages = []
    from inside.gate import TYPE, INITIAL
    from inside.matrix import MatrixError
    from urllib.parse import quote, unquote
    state = {(TYPE, matrix.user_id): {'revision': 'birth', 'settings': copy.deepcopy(INITIAL)}}
    prior_req = getattr(matrix, '_req', None)
    async def req(method, path, **kwargs):
        prefix = '/rooms/' + quote(target, safe='') + '/state'
        if path == prefix:
            return [{'type': t, 'state_key': k, 'sender': matrix.user_id, 'content': copy.deepcopy(v)}
                    for (t,k),v in state.items()]
        if path.startswith(prefix + '/'):
            parts = path[len(prefix)+1:].split('/', 1)
            key = (parts[0], unquote(parts[1]) if len(parts)>1 else '')
            if method == 'PUT':
                state[key] = copy.deepcopy(kwargs['json'])
                return {'event_id': '$state'}
            if key not in state: raise MatrixError('absent fixture state', 404)
            return copy.deepcopy(state[key])
        if prior_req is None: raise AssertionError(path)
        return await prior_req(method, path, **kwargs)
    matrix._req = req
    original_rooms, original_history = matrix.joined_rooms, matrix.history
    original_members, original_send = matrix.joined_members, matrix.send
    async def rooms():
        return {**await original_rooms(), target: {'label': 'Notebook', 'members': [matrix.user_id, indexer]}}
    async def history(room):
        return copy.deepcopy(matrix.notebook_messages) if room == target else await original_history(room)
    async def members(room):
        return [matrix.user_id,indexer] if room == target else await original_members(room)
    async def active(room): return {m:'join' for m in await members(room)}
    async def send(room,text,txn,*args,**kwargs):
        if room != target:
            return await original_send(room,text,txn,*args,**kwargs)
        existing = next((m for m in matrix.notebook_messages if m['txn']==txn),None)
        if existing: return existing['event_id']
        event = {'room_id':target,'event_id':'$notebook'+str(len(matrix.notebook_messages)),
                 'sender':matrix.user_id,'body':text,'ts':1796212800000,'thread':None,'reply_to':None,
                 'txn':txn,'notebook':kwargs['extra']['zaum.notebook']}
        matrix.notebook_messages.append(event)
        return event['event_id']
    matrix.joined_rooms, matrix.history, matrix.joined_members = rooms, history, members
    matrix.active_members, matrix.send = active, send
    return cfg
