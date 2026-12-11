"""Assemble existing inside context at the API, from the caller's own durable work."""
import importlib

import dialogue_store
from dialogue import MatrixDialogue
import runtime_config
from client.zaum_model import ZaumModelClient
from history.layers import Layers
from inside.context import ContextSources
from inside.matrix import Matrix
from .context_store import ContextStore
from .memory import ContextMemory
from .problems import Failure, event


async def assemble(request, person, cfg, pool, memory, work_id, sources, previous, session_id, *, tenant=None, settings=None):
    if cfg['being'] != person.being or cfg['matrix_id'] != person.subject:
        raise Failure(500, 'context-identity', 'Inside configuration differs from the registered identity')
    token = request.headers['authorization'].split(' ', 1)[1]
    matrix = Matrix(request.app.state.auth.homeserver, token, person.subject)
    model = ZaumModelClient(request.app.state.origin, matrix_token=token,
        timeout_s=runtime_config.installation()['model_api']['client_timeout_s'])
    store = ContextStore(pool,tenant)
    source = ContextSources()
    source.cfg, source.being, source.model = cfg, store, model
    source.settings = runtime_config.being(person.being) if settings is None else settings
    source.about = importlib.import_module(cfg['outside_about'])
    source.output_limits = cfg['max_output_tokens']
    source.state = {'previous_engagement': previous, 'session_id': session_id}
    source.layers = Layers(person.being, 'inside', store, model, max_output_tokens=source.output_limits['summary'],
        block=source.settings['history_block'],budget=source.settings['context_budget_tokens']['inside'])
    if cfg['dialogue']['transport'] == 'store':
        room = dialogue_store.StoreRoom(store, person.being, inside_id=person.subject,
                                       outside_id=cfg['dialogue']['outside_id'], side='inside')
        source.matrix = dialogue_store.RoutedMatrix(matrix, room)
        source.dialogue = dialogue_store.BeingDialogue(room)
    elif cfg['dialogue']['transport'] == 'matrix':
        source.matrix = matrix
        source.dialogue = MatrixDialogue(matrix, **{k: v for k, v in cfg['dialogue'].items() if k != 'transport'})
    else:
        raise Failure(503, 'context-transport', 'Unknown dialogue transport')
    source.memory = ContextMemory(memory, person, f'work:{work_id}')
    try:
        queued = await store.work(work_id, sources)
        inputs = [source.dialogue.accept(e) for e in queued] if cfg['dialogue']['transport'] == 'store' else queued
        facts = await source._context()
        facts.update(await source._input(inputs, work_id))
        # Existing local recall reports errors in context. This API must instead stop visibly.
        if facts['associative_memory']['status'] == 'error':
            raise Failure(503, 'context-memory', 'Context memory retrieval failed; no context returned')
        event('context-completed', status=200, actor=person.subject, work_ref=f'work:{work_id}')
        return {'as': person.subject, 'work_id': work_id, 'situation': facts}
    finally:
        await matrix.http.aclose()
        model.close()
